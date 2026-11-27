"""把 Python 依赖升到最新稳定版（docs/development/dependencies.md#升级）。

用法（经 `mise run upgrade` 调用；联网、改环境，须先问）：

    python scripts/upgrade.py [--check]

- CUDA 12 锚点（`ANCHORS`）保持原钉版；其余直接依赖取 uv 解析出的最新稳定版并重新钉版；
  传递依赖一起升，但跳过主版本升级（日历版本号除外），跳过项列入报告。
- ffmpeg 是系统包，由 apt 升级，不归本脚本（ADR-0034）。
- `--check` 在临时项目中解析依赖，只在终端报告可升级项。

只用标准库与仓库内同样只依赖标准库的模块。实际升级模式将报告写到
`.local/upgrade/<UTC>/report.json`。成功升级后列出文档同步与 smoke 待办。
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import traceback
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from kototoki.artifacts import atomic_write_text, utc_now  # noqa: E402

PYPROJECT = REPO / "pyproject.toml"
LOCK = REPO / "uv.lock"
REPORT_ROOT = REPO / ".local" / "upgrade"
# CUDA 12 锚点：torch 系取 cu128 索引、CTranslate2 只有 CUDA 12 wheel；升级须人工决定（docs/development/technology-stack.md 选版规则）。
ANCHORS = frozenset({"torch", "torchaudio", "torchcodec", "ctranslate2"})


class UpgradeError(RuntimeError):
    """无法完成依赖升级。"""


# --- 通用 -------------------------------------------------------------------------------------

def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _release(version: str) -> list[int]:
    return [int(part) for part in re.findall(r"\d+", version.split("+")[0])[:2]]


def is_major_bump(old: str, new: str) -> bool:
    """首个数字段变化即主版本升级；0.x 看次版本；首段 ≥1900 视为日历版本号，不算。"""
    a, b = _release(old), _release(new)
    if not a or not b or a[0] >= 1900:
        return False
    if a[0] == 0 and b[0] == 0:
        return a[:2] != b[:2]
    return a[0] != b[0]


def run_uv(*args: str, cwd: Path = REPO) -> str:
    result = subprocess.run([shutil.which("uv") or "uv", *args], cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode != 0:
        output = "\n".join(part for part in (result.stderr.strip(), result.stdout.strip()) if part) or "(no output)"
        raise UpgradeError(f"uv {' '.join(args)} failed ({result.returncode}): {output[-2000:]}")
    return result.stderr + result.stdout


def pinned_dependencies(pyproject_text: str) -> dict[str, tuple[str, str]]:
    """{规范名: (原依赖串, 钉住的版本)}：`[project].dependencies` 里用 `==` 钉住的非锚点依赖。"""
    pins = {}
    for spec in tomllib.loads(pyproject_text)["project"]["dependencies"]:
        if match := re.fullmatch(r"([A-Za-z0-9_.\-]+)==([^\s;,]+)", spec.strip()):
            name = normalize(match.group(1))
            if name not in ANCHORS:
                pins[name] = (spec, match.group(2))
    return pins


def replace_dependencies(pyproject_text: str, replacements: Mapping[str, str]) -> str:
    """只编辑 [project] 中的字符串数组，保留注释与其他配置。"""
    if not replacements:
        return pyproject_text
    project = re.search(r"(?m)^[ \t]*\[project\][ \t]*(?:#[^\n]*)?\n", pyproject_text)
    if project is None:
        raise UpgradeError("Cannot locate [project] in pyproject.toml")
    rest = pyproject_text[project.end():]
    table = re.search(r"(?m)^[ \t]*\[", rest)
    body = rest if table is None else rest[:table.start()]
    assignment = re.search(r"(?m)^[ \t]*dependencies[ \t]*=[ \t]*\[", body)
    if assignment is None:
        raise UpgradeError("Cannot locate [project].dependencies in pyproject.toml")
    token = r'''"(?:[^"\\\n]|\\.)*"|'[^'\n]*'|#[^\n]*'''
    array = re.match(rf"(?:{token}|[,\s])*(?=\])", body[assignment.end():])
    if array is None:
        raise UpgradeError("Cannot locate the end of [project].dependencies in pyproject.toml")

    def replacement(match: re.Match[str]) -> str:
        value = match[0]
        if value.startswith("#"):
            return value
        spec = tomllib.loads(f"spec = {value}")["spec"]
        return json.dumps(replacements[spec], ensure_ascii=False) if spec in replacements else value

    start = project.end() + assignment.end()
    end = start + array.end()
    edited = pyproject_text[:start] + re.sub(token, replacement, array[0]) + pyproject_text[end:]
    # 用 TOML 解析结果核对定位和替换，避免把多行值中的相似文本当成依赖数组。
    expected = tomllib.loads(pyproject_text)
    expected["project"]["dependencies"] = [replacements.get(spec, spec)
                                            for spec in expected["project"]["dependencies"]]
    if tomllib.loads(edited) != expected:
        raise UpgradeError("Cannot safely edit [project].dependencies in pyproject.toml")
    return edited


def direct_names(pyproject_text: str) -> set[str]:
    return {normalize(re.match(r"[A-Za-z0-9_.\-]+", spec.strip()).group(0))
            for spec in tomllib.loads(pyproject_text)["project"]["dependencies"]}


def parse_updates(uv_output: str) -> dict[str, tuple[str, str]]:
    """`uv lock` 输出里的 `Update(d) <name> v<old> -> v<new>` 行。"""
    return {normalize(m.group(1)): (m.group(2), m.group(3))
            for m in re.finditer(r"^Updated? (\S+) v(\S+) -> v(\S+)$", uv_output, re.MULTILINE)}


def locked_versions(lock_text: str) -> dict[str, str]:
    return {normalize(p["name"]): p["version"] for p in tomllib.loads(lock_text)["package"] if "version" in p}


def plan_python(updates: Mapping[str, tuple[str, str]], direct: set[str]) -> tuple[list[str], dict[str, tuple[str, str]]]:
    """(允许升级的包, 跳过的传递依赖主版本升级)。"""
    allowed, skipped = [], {}
    for name, (old, new) in sorted(updates.items()):
        if name in ANCHORS:
            continue
        if name not in direct and is_major_bump(old, new):
            skipped[name] = (old, new)
        else:
            allowed.append(name)
    return allowed, skipped


def upgrade_python(check: bool) -> dict[str, Any]:
    original_pyproject, original_lock = PYPROJECT.read_text(encoding="utf-8"), LOCK.read_text(encoding="utf-8")
    pins = pinned_dependencies(original_pyproject)
    unpinned = replace_dependencies(original_pyproject, {spec: spec.split("==")[0] for spec, _ in pins.values()})
    with TemporaryDirectory(prefix="kototoki-upgrade-") as directory:
        project = Path(directory)
        (project / PYPROJECT.name).write_text(unpinned, encoding="utf-8")
        (project / LOCK.name).write_text(original_lock, encoding="utf-8")
        shutil.copyfile(REPO / ".python-version", project / ".python-version")
        preview = run_uv("lock", "--dry-run", "--upgrade", cwd=project)
    allowed, skipped = plan_python(parse_updates(preview), direct_names(original_pyproject))
    if check or not allowed:
        return {"status": "available" if allowed else "up to date", "upgrades": allowed, "skipped_major": skipped}
    try:
        atomic_write_text(PYPROJECT, unpinned)
        changes = parse_updates(run_uv("lock", *[arg for name in allowed for arg in ("-P", name)]))
        versions = locked_versions(LOCK.read_text(encoding="utf-8"))
        repinned = replace_dependencies(original_pyproject,
                                        {spec: f"{spec.split('==')[0]}=={versions[name]}"
                                         for name, (spec, _) in pins.items()})
        atomic_write_text(PYPROJECT, repinned)
        run_uv("lock")
        run_uv("sync", "--locked")
    except BaseException as error:
        for path, original in ((PYPROJECT, original_pyproject), (LOCK, original_lock)):
            try:
                atomic_write_text(path, original)
            except BaseException as restore_error:
                error.add_note(f"Failed to restore {path}: {type(restore_error).__name__}: {restore_error}")
        raise
    return {"status": "upgraded", "changes": changes, "skipped_major": skipped,
            "pending": "mise run smoke ct2_after_torch 与小批量 mise run subtitles（占 GPU，须用户批准）"}


# --- 入口 -------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="在临时项目中解析依赖，只在终端报告")
    args = parser.parse_args(argv)
    out = REPORT_ROOT / utc_now().replace(":", "").replace("-", "")
    report: dict[str, Any] = {"created_at": utc_now(), "check": args.check}
    failed = False
    try:
        report["python"] = upgrade_python(args.check)
    except (UpgradeError, OSError) as error:
        if isinstance(error, OSError):
            traceback.print_exc(file=sys.stderr)
        report["python"] = {"status": "failed", "error_type": type(error).__name__, "error": str(error)}
        if notes := getattr(error, "__notes__", ()):
            report["python"]["rollback_errors"] = notes
        failed = True
    print(f"python: {json.dumps(report['python'], ensure_ascii=False)}", flush=True)
    if not args.check:
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if report["python"].get("status") == "upgraded":
            print(f"report: {out / 'report.json'}\n待办：同步 docs/development/technology-stack.md 与 dependencies.md；"
                  "按报告的 pending 申请真实模型验证（smoke）。", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
