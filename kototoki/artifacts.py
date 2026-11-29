"""产物契约：工作目录、产物文件名、身份、匹配跳过、原子写、`failure.json` 与 `published.json`。

布局（规格 §4、ADR-0007「工作目录」）::

    <input_dir>/<rel_dir>/<stem>.ja-zh.srt     最终双语字幕，写在源文件旁（已存在即跳过该文件）
    <work_dir>/cache/                          HF_HOME／TORCH_HOME 与 model-verification.json，各目标目录共用
    <work_dir>/<目标目录键>/                    目标目录键 = `<input_dir 末段名>-<绝对路径 sha12>`（`work_root`）
        lock                                   编排器独占该目标目录
        input.json                             目标目录绝对路径
        index.json                             <id> ↔ 相对路径
        <id>/                                  单个输入文件的工作目录，文件名见下方常量

坐标约定（逐产物）：

- `probe.json`：ffprobe 快照，时间字段保持 ffprobe 原值；音轨 `start_time` 只作诊断。
- `vad.json`／`asr.json`／`align.json`：窗口、段、对齐记录一律是 WAV 本地秒与整数样本
  （16 kHz，sample 0 即视频 0 秒），顶层必须带 `offset_s`（产品恒为 0）；
  `align.json` 的 `units[].start/end` 同样是 WAV 本地秒，`offset_s` 只由日文 cue 加一次。
- `ja-cues.json` 及三份 SRT：cue 时间是最终 SRT 时间（视频时间轴）。

JSON 产物的顶层固定为 `{"identity": {...}, ...payload}`。身份只由内容摘要、配方 hash 与
影响输出的配置键组成，绝对路径不参与；身份匹配即跳过，不匹配时原地原子替换
（翻译 run 目录由翻译子系统按 `ja.srt` 的 SHA 分键另建，不替换）。

模块页：docs/architecture/modules/artifact-contract/layout-and-identity.md。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import os
from pathlib import Path, PurePosixPath
import re
import threading
import time
from typing import Any

from kototoki.logs import format_error, path_label

INDEX = "index.json"
INPUT_RECORD = "input.json"
LOCK = "lock"
CACHE_DIR = "cache"
MODEL_VERIFICATION = "model-verification.json"

PROBE = "probe.json"
AUDIO_16K = "audio-16k.wav"
EXTRACT_LOG = "extract.log"
VAD = "vad.json"
ASR = "asr.json"
ALIGN = "align.json"
JA_CUES = "ja-cues.json"
JA_EMBEDDED = "ja-embedded.json"  # 内嵌日文字幕轨的抽取记录（ADR-0024）：采用字幕轨的文件以它代替 vad／asr／align／ja-cues
NAME_TABLE = "name-table.json"  # names 阶段产物（阶段产物，参与 is_current）
PUBLISHED = "published.json"
FAILURE = "failure.json"
# cross 引擎的审计产物（两路原始结果与裁决记录）：不在 STAGE_ARTIFACTS，不参与 `is_current` 与阶段计划，
# 也不进 LOCAL_TIME_ARTIFACTS（该集合只约束经 `write_artifact` 写出、且被编排读偏移的阶段产物）。
ASR_W0 = "asr-w0.json"
ASR_X0 = "asr-x0.json"
ASR_JUDGE = "asr-judge.json"

# failure.json 记录"已完成产物"时按此顺序检查是否存在。
STAGE_ARTIFACTS = (PROBE, AUDIO_16K, VAD, ASR, ALIGN, JA_CUES, JA_EMBEDDED, NAME_TABLE, PUBLISHED)
# 顶层必须带 offset_s 的本地坐标产物。
LOCAL_TIME_ARTIFACTS = frozenset({VAD, ASR, ALIGN})

FINAL_SUFFIX = ".ja-zh.srt"  # 唯一的最终产物：源文件旁的双语字幕

WORK_ID_LENGTH = 12
_SHA256 = re.compile(r"[0-9a-f]{64}")
# 视频身份里的 ffprobe 指纹只取这些字段；filename 与 tags 会随改名或重新封装变化，不参与。
PROBE_STREAM_KEYS = ("index", "codec_name", "channels", "channel_layout", "sample_rate", "start_time", "duration")

logger = logging.getLogger(__name__)


# --- 哈希与原子写 -------------------------------------------------------------------------

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def object_hash(value: Any) -> str:
    return sha256_bytes(canonical(value).encode("utf-8"))


def atomic_write_text(path: Path, text: str) -> None:
    """写同目录临时文件并 fsync，再原子替换目标；UTF-8 无 BOM、LF；失败时删除临时文件。

    临时名只用 pid 与线程 id、不含目标名：目标名接近 255 字节上限时（日文文件名每字 3 字节）
    加后缀会超限。同一线程同一时刻只写一个文件，名字不会冲突。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


# --- 路径与工作目录 -----------------------------------------------------------------------

def _relative(relative: str | PurePosixPath) -> PurePosixPath:
    """输入目录内的相对路径（POSIX 形式；`:`、`\\` 是合法文件名字符，原样保留）。"""
    path = PurePosixPath(str(relative))
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ValueError(f"Expected a path relative to the input directory: {relative!r}")
    return path


def work_id(relative: str | PurePosixPath) -> str:
    """相对路径（含扩展名）UTF-8 的 SHA256 前 12 位。"""
    return sha256_bytes(_relative(relative).as_posix().encode("utf-8"))[:WORK_ID_LENGTH]


def input_key(input_dir: Path) -> str:
    """目标目录键：`<末段名>-<绝对路径 sha12>`；根目录 `/` 的末段名记为 `root`。"""
    resolved = Path(input_dir).resolve()
    digest = sha256_bytes(str(resolved).encode("utf-8"))[:WORK_ID_LENGTH]
    return f"{resolved.name or 'root'}-{digest}"


def work_root(work_dir: Path, input_dir: Path) -> Path:
    """一个目标目录的工作根：`<work_dir>/<目标目录键>/`。"""
    return Path(work_dir) / input_key(input_dir)


def cache_dir(work_dir: Path) -> Path:
    return Path(work_dir) / CACHE_DIR


def model_cache_path(work_dir: Path) -> Path:
    return cache_dir(work_dir) / MODEL_VERIFICATION


def record_input(root: Path, input_dir: Path) -> None:
    """在工作根写 `input.json`（目标目录绝对路径），只供人查；已有则不动。"""
    path = Path(root) / INPUT_RECORD
    if not path.is_file():
        atomic_write_json(path, {"input_dir": str(Path(input_dir).resolve())})


def register_work_dir(root: Path, relative: str | PurePosixPath) -> Path:
    """返回并创建 `<root>/<id>/`，在 `<root>/index.json` 登记 id ↔ 相对路径；短 id 碰撞时报错。

    `root` 即 `work_root(...)`。读改写 `index.json`，须由编排器在扫描阶段串行调用。
    """
    rel = _relative(relative).as_posix()
    identifier = work_id(rel)
    index_path = Path(root) / INDEX
    index = read_json(index_path) if index_path.is_file() else {}
    registered = index.get(identifier)
    if registered is not None and registered != rel:
        raise ValueError(f"Work id {identifier} collides: {registered!r} and {rel!r}")
    if registered is None:
        index[identifier] = rel
        atomic_write_json(index_path, dict(sorted(index.items())))
    directory = Path(root) / identifier
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def final_srt_path(input_dir: Path, relative: str | PurePosixPath) -> Path:
    """源文件旁的双语字幕：`S1/ep01.mkv` → `<input_dir>/S1/ep01.ja-zh.srt`。"""
    rel = _relative(relative)
    return Path(input_dir).joinpath(*rel.parent.parts) / f"{rel.stem}{FINAL_SUFFIX}"


# --- 身份 ---------------------------------------------------------------------------------

def _sha256(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ValueError(f"{what}: expected a lowercase SHA256 hex digest")
    return value


def probe_fingerprint(probe: Mapping[str, Any]) -> dict[str, Any]:
    """ffprobe `-show_streams -show_format` JSON 中参与身份的字段。"""
    streams = [{key: stream[key] for key in PROBE_STREAM_KEYS if key in stream} for stream in probe.get("streams", [])]
    return {"streams": streams, "format_duration": probe.get("format", {}).get("duration")}


def video_identity(input_dir: Path, relative: str | PurePosixPath, probe: Mapping[str, Any]) -> dict[str, Any]:
    """视频身份 = 相对路径＋大小＋修改时间＋ffprobe 指纹；不对整个视频算哈希。"""
    rel = _relative(relative)
    stat = Path(input_dir).joinpath(*rel.parts).stat()
    return {"relative_path": rel.as_posix(), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "ffprobe": probe_fingerprint(probe)}


def derived_identity(*, upstream: Mapping[str, str], recipe_hash: str, models: Mapping[str, str] | None = None,
                     config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """派生产物身份 = 上游产物 SHA256＋配方 hash＋模型文件 SHA256＋影响输出的配置键（cue 规则、seed）。"""
    if not upstream:
        raise ValueError("A derived artifact needs at least one upstream SHA256")
    return {
        "upstream": {name: _sha256(value, f"upstream {name}") for name, value in sorted(upstream.items())},
        "recipe_hash": _sha256(recipe_hash, "recipe_hash"),
        "models": {name: _sha256(value, f"model {name}") for name, value in sorted((models or {}).items())},
        "config": dict(config or {}),
    }


class ModelVerificationCacheError(OSError):
    """验证缓存的读取或写入失败。"""


def verify_model(path: Path, expected: str, cache_path: Path, *,
                 hasher: Callable[[Path], str] = sha256_file) -> dict[str, Any]:
    """加载前核对模型文件完整 SHA256；size+mtime 未变时复用缓存记录，不重算（取自 v3 `verify_model`）。"""
    path = Path(path)
    stat = path.stat()
    key = {"path": str(path.resolve()), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    try:
        cache = read_json(cache_path)
    except (FileNotFoundError, ValueError):
        cache = {}
    except OSError as error:
        raise ModelVerificationCacheError(f"Cannot read model verification cache {cache_path}: {error}") from error
    if not isinstance(cache, dict):
        cache = {}
    entry = cache.get(key["path"])
    if (isinstance(entry, dict) and entry.get("size") == key["size"] and entry.get("mtime_ns") == key["mtime_ns"]
            and entry.get("sha256") == expected and isinstance(entry.get("verified_at_utc"), str)):
        return {**key, "sha256": expected, "method": "cached-size-mtime", "verified_at_utc": entry["verified_at_utc"]}
    started = time.perf_counter()
    digest = hasher(path)
    if digest != expected:
        raise ValueError(f"Model SHA256 mismatch for {path.name}: {digest} != {expected}")
    record = {**key, "sha256": digest, "verified_at_utc": utc_now(), "seconds": time.perf_counter() - started}
    cache[key["path"]] = record
    try:
        atomic_write_json(cache_path, cache)
    except OSError as error:
        raise ModelVerificationCacheError(f"Cannot write model verification cache {cache_path}: {error}") from error
    return {**record, "method": "computed"}


# --- JSON 产物 ----------------------------------------------------------------------------

def write_artifact(path: Path, identity: Mapping[str, Any], payload: Mapping[str, Any],
                   *, reason: str | None = None) -> None:
    """原子写出 `{"identity": ..., **payload}`；覆盖既有产物时记 `INFO` 审计日志，首次新建不记。"""
    path = Path(path)
    if "identity" in payload:
        raise ValueError("Payload must not carry its own identity key")
    if path.name in LOCAL_TIME_ARTIFACTS:
        offset = payload.get("offset_s")
        if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(offset):
            raise ValueError(f"{path.name} must record a finite top-level offset_s")
    existed = path.exists()
    atomic_write_json(path, {"identity": dict(identity), **payload})
    if existed:
        logger.info("[artifacts] overwrote %s (%s)", path_label(path), reason or "replacing existing artifact")


def is_current(path: Path, expected_identity: Mapping[str, Any]) -> bool:
    """产物存在、可解析且身份与期望完全相同时返回 True；既有产物读取或解析失败时记 `WARNING` 再返回 False。"""
    path = Path(path)
    try:
        artifact = read_json(path)
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as error:
        logger.warning("[artifacts] failed to read %s (%s); treating as not current",
                       path_label(path), format_error(error))
        return False
    return isinstance(artifact, dict) and artifact.get("identity") == json.loads(canonical(expected_identity))


def write_failure(work_dir: Path, stage: str, error: BaseException) -> None:
    """写 `failure.json`：失败阶段、异常类型与消息、已存在的阶段产物；不含音频与转写内容。"""
    work_dir = Path(work_dir)
    atomic_write_json(work_dir / FAILURE, {
        "stage": stage, "error_type": type(error).__name__, "message": str(error),
        "completed": [name for name in STAGE_ARTIFACTS if (work_dir / name).exists()],
        "failed_at_utc": utc_now(),
    })


# --- 发布记录 ---------------------------------------------------------------------------

def record_published(work_dir: Path, final_path: Path, sha256: str, sources: Mapping[str, Any],
                     translate_dir: str) -> None:
    """双语字幕写到源文件旁之后写 `published.json`（审计记录：字幕路径与 SHA256、来源身份、翻译 run 目录）。

    是否需要发布只看源文件旁的字幕是否存在（ADR-0007「发布」），本记录不参与判定。
    """
    atomic_write_json(Path(work_dir) / PUBLISHED, {
        "final": str(final_path), "sha256": _sha256(sha256, "ja-zh"), "sources": dict(sources),
        "translate_dir": translate_dir, "published_at_utc": utc_now(),
    })
