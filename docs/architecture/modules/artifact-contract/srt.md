---
covers:
  - kototoki/srt.py
---
# 产物契约子页：SRT 解析与渲染

`产物契约` 的子页：SRT 的严格解析、渲染、毫秒取整与字幕文字规则。改 `kototoki/srt.py` 或核对 SRT 读写口径时读本页。上级：[产物契约](../artifact-contract.md)。

## 行为规格


- 解析与渲染源自 `archive/2026-11-18-pre-research-restructure:experiments/translation_flow/srt.py`。重复编号、坏时间行、非正时长或空字幕报错。解析忽略文件末尾的空白行，行内可含空格和制表符，字幕正文中的空格原样保留。空白输入解析为零条目，零条目渲染为空串。读取容忍 UTF-8 BOM。
- `format_srt_ms([(start_ms, end_ms, text), ...])` 从 1 编号写出整数毫秒条目；时长非正即报错。日文 cue 与内嵌字幕清洗都用它。
- 秒到毫秒由调用方先用 `milliseconds` 取整：`floor(x*1000+0.5)`，不用 `round`。
- 每条 cue 的 `id` 是文档内解析序号的字符串（`"1"` 起，不用 SRT 原编号），完整身份是 `(source_sha256, id)`；翻译提示直接拿它当 key（ADR-0043）。
- 字幕文字规则唯一出处 `subtitle_text_problem`，含翻译回复解析在内共用。
- 时间行四段到整数毫秒是 `time_parts_ms`，解析与内嵌字幕清洗共用；毫秒格式化只有 `srt` 一处实现。
- `write_srt(text, path, *, reason=None)` 原子写出；替换既有字幕文件时经标准库 `logging` 记 `INFO`（对象与原因，不记字幕正文），首次新建不记；是否允许覆盖现有文件由调用方按发布规则判定。

## 代码与验证入口

- 代码：`kototoki/srt.py`。
- `tests/core/test_srt.py` 覆盖毫秒取整、编号与时间行格式、畸形输入、带末尾空白行的 CRLF 字幕、保留编号与多行文字的渲染、译文不完整时的错误报告，以及覆盖既有文件时的 `INFO` 审计。
- 测试精简（2026-11-22）后不再有测试覆盖：
  - SRT：空 SRT、`srt_time` 拒绝负数、非正取整时长、SHA 校验与 BOM 容忍。
