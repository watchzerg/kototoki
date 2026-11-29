"""`python -m kototoki [kototoki.toml]`：读配置、检查工作目录位置、跑一批（规格 §1、§10）。

退出码见 `kototoki.job`：0 全部成功；1 有文件失败；2 配置、输入／工作目录或外部前置不可用；3 同一目标目录已有编排器在运行；4 GPU 锁冲突；128＋信号编号：运行期间被 SIGTERM（143）或 SIGHUP（129）终止（运行日志以 ABORTED 与 summary 收尾，锁已释放）。

模块页：docs/architecture/modules/batch-orchestration.md。
"""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import shutil
import sys

from kototoki import job
from kototoki.config import REPO_ROOT, Config, ConfigError, load


def check_input_dir(config: Config) -> None:
    """输入目录必须存在：否则扫描到 0 个文件也会以退出码 0 结束，无人值守时像成功。双语字幕写在源文件旁，
    因此输入目录也不得位于仓库内（`.local/` 除外），转写不进 Git。"""
    input_dir = config.paths.input_dir
    if not input_dir.is_dir():
        raise ConfigError(f"[paths] input_dir is not a directory: {input_dir}")
    if input_dir.is_relative_to(REPO_ROOT) and not input_dir.is_relative_to(REPO_ROOT / ".local"):
        raise ConfigError(f"[paths] input_dir must not be inside the repository (except .local/): {input_dir}")


def check_work_dir(config: Config) -> None:
    """拒绝工作目录位于仓库内（`.local/` 除外）或位于输入目录内（含二者相同）：中间产物不进 Git、不污染目标目录。"""
    work, input_dir = config.paths.work_dir, config.paths.input_dir
    if work.is_relative_to(REPO_ROOT) and not work.is_relative_to(REPO_ROOT / ".local"):
        raise ConfigError(f"[paths] work_dir must not be inside the repository (except .local/): {work}")
    if work.is_relative_to(input_dir):
        raise ConfigError(f"[paths] work_dir must not be inside input_dir: {work}")


def check_prerequisites(environ: Mapping[str, str] = os.environ) -> None:
    """外部前置在占锁、占 GPU 之前核对（ADR-0034「外部前置」）：ffmpeg／ffprobe 已在 `config.load` 解析时查过，
    这里查 Strata CLI。names 是第一个用到它的阶段，排在 asr／align／cues 之后，缺了要白跑十几小时才暴露（kototoki-pym）。"""
    if shutil.which("strata", path=environ.get("PATH")) is None:
        raise ConfigError("strata not found on PATH; install Strata (puts it in ~/.local/bin) and make sure that "
                          "directory is on PATH, including for systemd user units (~/.config/environment.d)")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) > 1:
        print("usage: python -m kototoki [kototoki.toml]", file=sys.stderr)
        return job.EXIT_CONFIG
    try:
        config = load(Path(args[0] if args else "kototoki.toml"))
        check_input_dir(config)
        check_work_dir(config)
        check_prerequisites()
    except ConfigError as error:
        print(f"config error: {error}", file=sys.stderr)
        return job.EXIT_CONFIG
    try:
        summary = job.run(config)
    except job.WorkLocked as error:
        print(f"work directory locked: {error}", file=sys.stderr)
        return job.EXIT_WORK_LOCKED
    except job.GpuLocked as error:
        print(f"GPU locked: {error}", file=sys.stderr)
        return job.EXIT_GPU_LOCKED
    except job.TerminatedBySignal as error:  # 运行日志已记 ABORTED，这里只换算退出码，不再打印
        return 128 + error.signum
    return summary.exit_code


if __name__ == "__main__":
    # 文件名可能含非 UTF-8 字节（surrogateescape 解码），UTF-8 输出时会抛错；转义显示，不崩溃。
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
