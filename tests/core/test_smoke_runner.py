"""使用临时目录验证真实模型验证入口的 GPU 锁行为。"""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from kototoki.procs import ProcessLock
from scripts.smoke import run_all


class SmokeRunnerLockTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.lock_path = self.repo / ".local/gpu.lock"
        self.output_path = self.repo / ".local/smoke"

    def test_existing_lock_prevents_output_creation(self) -> None:
        lock = ProcessLock(self.lock_path, "GPU lock")
        lock.acquire()
        self.addCleanup(lock.release)
        with (
            mock.patch.object(run_all, "REPO", self.repo),
            mock.patch.object(run_all, "GPU_LOCK", self.lock_path),
            mock.patch.object(sys, "argv", ["run_all.py"]),
            mock.patch.object(run_all, "run_one") as run_one,
        ):
            with self.assertRaisesRegex(SystemExit, f"held by live pid {os.getpid()}"):
                run_all.main()
        run_one.assert_not_called()
        self.assertFalse(self.output_path.exists())

    def test_interrupt_during_acquire_releases_published_lock(self) -> None:
        replace = os.replace

        def replace_then_interrupt(src: Path, dst: Path) -> None:
            replace(src, dst)
            raise KeyboardInterrupt

        with (
            mock.patch.object(run_all, "REPO", self.repo),
            mock.patch.object(run_all, "GPU_LOCK", self.lock_path),
            mock.patch.object(sys, "argv", ["run_all.py"]),
            mock.patch.object(os, "replace", side_effect=replace_then_interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            run_all.main()
        self.assertFalse(self.lock_path.exists())
        self.assertFalse(self.output_path.exists())

    def test_cleanup_preserves_replaced_lock(self) -> None:
        replacement = json.dumps({"pid": 424242, "job": "another job"})

        def replace_lock(*_args) -> tuple[int, float]:
            self.lock_path.write_text(replacement, encoding="utf-8")
            return 0, 0.1

        with (
            mock.patch.object(run_all, "REPO", self.repo),
            mock.patch.object(run_all, "GPU_LOCK", self.lock_path),
            mock.patch.object(sys, "argv", ["run_all.py", run_all.SMOKES[0]]),
            mock.patch.object(run_all, "run_one", side_effect=replace_lock),
            self.assertLogs("kototoki.procs", "WARNING"),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(run_all.main(), 0)
        self.assertEqual(self.lock_path.read_text(encoding="utf-8"), replacement)
