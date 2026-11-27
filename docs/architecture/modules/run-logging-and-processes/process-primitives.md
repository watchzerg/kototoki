---
covers:
  - kototoki/procs.py
---
# 运行日志与进程原语子页：进程原语

`运行日志、进程原语与 worker 子进程` 的子页：进程存活与身份、子进程随编排器退出、锁文件。上级：[运行日志、进程原语与 worker 子进程](../run-logging-and-processes.md)。

## 进程原语

- **进程身份**：`pid_alive(pid)`（`os.kill(pid, 0)`；`PermissionError` 即别的用户的进程，视为存在；非整数或非正 pid 视为不存在）；`process_created(pid)` 取进程启动时间（`/proc/<pid>/stat` 第 22 个字段，开机以来的 clock tick；不可得时为 `None`）。解析按字节跳过进程名，允许其中出现任意字节；`process_matches(pid, created)` 要求进程存活，并在能读取启动时间时与记录核对，以识别已复用的 pid。进程存活但启动时间不可读时，保留锁。
- **子进程随编排器退出**（[ADR-0034](../../../adr/0034-ubuntu-only-platform.md#子进程与长任务)）：`contained(command)` 在命令前加 `setpriv --pdeathsig KILL --`。创建子进程的线程一退出（含编排器被 SIGKILL），内核就向子进程发 SIGKILL；调用方因此在同一线程里等子进程结束。不用 `preexec_fn`（提取线程池在，多线程下不安全）。GPU worker 与 Strata CLI 另传 `start_new_session=True`，Ctrl+C 只到编排器、由它回收；ffmpeg 留在前台进程组，Ctrl+C 让它立即退出。Strata 服务是 CLI 再 fork 出的，不继承 PDEATHSIG，靠 `--stop` 收尾。
- **锁文件**（`ProcessLock(path, kind, info)`）：
  - `acquire` 写入 `pid`、`pid_created`、调用方的 `info`、`owner: "kototoki"`、`created_at_utc` 与 `replaced_stale_lock`。已有存活持有者时抛 `LockError`。没有 `pid_created` 的锁只按 pid 判断。
  - `read()` 在文件缺失时返回 `None`。字节解码失败、JSON 损坏或 JSON 不是对象时，返回带错误原因的 `unparseable` 记录。读取权限等文件系统错误阻止取锁，即使允许替换残留锁也保留原文件。
  - 残留锁（死 pid，或缺少可用持有者的锁文件）默认拒绝。显式允许替换时，将旧内容记入 `replaced_stale_lock`。先在同目录写完整 JSON，再原子替换目标。写入失败时原锁保留，初次取锁失败时也不会留下空锁。
  - 产品和真实模型验证入口共用 `ProcessLock`。取锁、更新和释放都在父目录的 `flock`（Linux 文件锁）内完成检查与修改，目录锁只在这些操作期间持有。替换 JSON 后仍由同一个目录锁串行化。锁目录所在的文件系统须支持目录上的 `flock`。目录锁无法取得时停止操作。
  - `update(**fields)` 与 `release()` 只操作 pid 和启动时间均与当前持有者匹配的锁。遇到锁文件缺失、读取失败或所有权不符时记 `WARNING`，保留现有文件。释放操作结束时复位 `held`。
  - 编排经 `update` 往 GPU 锁写附加字段：worker 运行期间 `worker_pid`／`worker_stage`（`Popen.pid`，`setpriv` exec 后即 worker 本身）；Strata 运行期间 `server_pid`（由共享 `strata.Session` 的 `on_server_pid` 回调提供：ready 后写入、停止后清空；pid 取自 `strata launch --status`，缺失时不记）。

## 代码与验证入口

- 代码：`kototoki/procs.py`（`pid_alive`、`process_created`、`process_matches`、`contained`、`ProcessLock`、`LockError`）。
- 离线验证：`mise run test` 收录进程原语和真实模型验证入口的锁测试。
- 未验证（Linux）：整批运行中强杀编排器后 GPU worker 释放显存的真实路径（Windows 时期的[最终验收](../../../research/acceptance/bilingual-pipeline-final-acceptance-2026-10-15.md)只作历史）。
