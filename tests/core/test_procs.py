"""进程原语（`kototoki.procs`）离线测试：`ProcessLock` 的存活持有者拒绝、残留锁默认不破、只删自己的锁，以及进程身份。

持有者是否存活经 `alive=` 注入，不启动真实进程。子进程随编排器退出的真实路径在 `tests/full/test_procs_children.py`。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

from unittest import mock

from kototoki import procs
from kototoki.procs import LockError, ProcessLock

OTHER_PID = 424242


def never_alive(pid, created) -> bool:
    return False


class ProcessLockTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sub" / "gpu.lock"

    def lock(self, alive=never_alive) -> ProcessLock:
        return ProcessLock(self.path, "GPU lock", None, alive=alive)

    def write(self, content: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(content, encoding="utf-8")

    def read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_live_owner_is_never_preempted(self) -> None:
        text = json.dumps({"pid": OTHER_PID, "owner": "research"})
        self.write(text)
        for break_stale in (False, True):
            with self.subTest(break_stale=break_stale):
                with self.assertRaisesRegex(LockError, rf"held by live pid {OTHER_PID}; not starting"):
                    self.lock(alive=lambda pid, created: True).acquire(break_stale=break_stale)
                self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_dead_owner_is_refused_unless_break_stale(self) -> None:
        old = {"pid": OTHER_PID, "pid_created": 7, "owner": "kototoki"}
        self.write(json.dumps(old))
        with self.assertRaisesRegex(LockError, rf"Stale GPU lock .* from dead pid {OTHER_PID}"):
            self.lock().acquire()
        self.assertEqual(self.read(), old)
        lock = self.lock()
        lock.acquire(break_stale=True)
        self.assertTrue(lock.held)
        self.assertEqual((self.read()["pid"], self.read()["replaced_stale_lock"]), (os.getpid(), old))

    def test_release_only_deletes_its_own_lock(self) -> None:
        lock = self.lock()
        lock.acquire()
        text = json.dumps({"pid": OTHER_PID, "pid_created": lock.created})
        self.write(text)  # 持有期间锁文件被换成别的进程
        lock.release()
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)
        self.path.unlink()
        lock.acquire()
        lock.release()
        self.assertFalse(self.path.exists())

    def test_read_preserves_error_and_update_release_log_warnings(self) -> None:
        self.write("{not json")
        read = self.lock().read()
        self.assertIsNotNone(read)
        assert read is not None
        self.assertTrue(read.get("unparseable"))
        self.assertIn("JSONDecodeError", read.get("error", ""))
        with self.assertRaisesRegex(LockError, r"JSONDecodeError"):
            self.lock().acquire()

        lock = self.lock()
        self.path.unlink()
        lock.acquire()
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("denied")), \
                self.assertLogs("kototoki.procs", "WARNING") as logs:
            lock.update(worker_pid=99)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("PermissionError: denied", logs.records[0].getMessage())

        self.write(json.dumps({"pid": OTHER_PID, "pid_created": lock.created}))
        with self.assertLogs("kototoki.procs", "WARNING") as logs:
            lock.release()
        self.assertEqual(len(logs.records), 1)
        self.assertIn("owner mismatch", logs.records[0].getMessage())
        self.assertTrue(self.path.exists())

    def test_unreadable_lock_refuses_replacement(self) -> None:
        text = json.dumps({"pid": OTHER_PID})
        self.write(text)
        lock = self.lock()
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(LockError, "PermissionError: denied"):
                lock.acquire(break_stale=True)
        self.assertFalse(lock.held)
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_failed_publication_preserves_stale_lock_and_leaves_no_empty_lock(self) -> None:
        lock = self.lock()
        with mock.patch.object(procs.os, "replace", side_effect=OSError("publication failed")):
            with self.assertRaisesRegex(LockError, "publication failed"):
                lock.acquire()
            self.assertEqual(list(self.path.parent.iterdir()), [])

            old = {"pid": OTHER_PID, "pid_created": 7, "worker_stage": "asr"}
            self.write(json.dumps(old))
            with self.assertRaisesRegex(LockError, "publication failed"):
                lock.acquire(break_stale=True)
            self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertFalse(lock.held)
        self.assertEqual(self.read(), old)


class ProcessIdentityTests(unittest.TestCase):
    def test_start_time_parses_arbitrary_bytes_in_process_name(self) -> None:
        stat = b"123 (\xff process) name) S " + b"0 " * 18 + b"12345 0"
        with mock.patch.object(Path, "read_bytes", return_value=stat):
            self.assertEqual(procs.process_created(123), 12345)

    def test_start_time_permission_failure_preserves_live_owner(self) -> None:
        with (
            mock.patch.object(procs.os, "kill", side_effect=PermissionError("different user")),
            mock.patch.object(Path, "read_bytes", side_effect=PermissionError("hidden by procfs")),
        ):
            self.assertTrue(procs.process_matches(OTHER_PID, 12345))

    def test_start_time_identifies_this_process(self) -> None:
        created = procs.process_created(os.getpid())
        self.assertIsInstance(created, int)
        self.assertTrue(procs.process_matches(os.getpid(), created))
        self.assertFalse(procs.process_matches(os.getpid(), created + 1))  # 同 pid、不同启动时间：pid 被复用


if __name__ == "__main__":
    unittest.main()
