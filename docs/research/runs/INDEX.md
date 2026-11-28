# 跑次索引

产品批量运行一次一篇，规则见[批量运行与跑次记录](../../agents/production-runs.md)，骨架见 [TEMPLATE.md](TEMPLATE.md)。新记录加在表尾。

| 记录 | 输入集 | 版本 | 结果 | 问题去向 |
| --- | --- | --- | --- | --- |
| [2026-11-12](2026-11-12-first-full-batch.md) | `15fff3e12253`（232） | `836266f`／`5e5201a`，w0 | 228 出字幕、4 抽取失败、发布 0（跨盘） | batch-run-fixes 01–09 全部修复；2 项待观察 |
| [2026-11-28](2026-11-28-retry-failed.md) | `07514a701a0a`（20） | `da2d968`，cross | 11 出字幕并发布、8 extract 失败、1 vad 失败；fixes 02–05、07、09 验证通过 | `kototoki-w1k` `kototoki-pym` `kototoki-29z` `kototoki-si6`；1 项待观察 |
