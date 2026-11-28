# ADR-0043：翻译提示的 cue key 改为 `ja.srt` 解析序号

状态：已接受，2026-11-29（用户裁定），已实现；新配方尚未跑整片产品批量。
替代关系：
- 取代 [ADR-0029](0029-translate-per-cue-resolution.md)「请求规则」第 2 点中"请求体与研究侧 Q3 逐字节相同"的说法：现在只有 cue ID 的写法不同，其余字节仍相同；
- 取代 [ADR-0029](0029-translate-per-cue-resolution.md) 中的配方名与 `RECIPE_HASH`（`q3-translate-v1` → `q3-translate-v2`）。

范围：`kototoki/srt.py` 给 cue 编的文档内 ID，以及翻译提示里让模型照抄的 key。

不改：Q3 基线身份与翻译规则（切包、邻文、提示文字、专名注入、采样、两次尝试）、按条收下与失败路径（ADR-0029）、names 建表（它的 evidence 本来就用 1 起的 cue 序号）。

## 决定

1. **cue 的文档内 ID 就是解析序号的字符串形式**（`"1"`、`"2"`…，即 `SourceCue.ordinal`）。完整身份是 `(source_sha256, id)`；源文件 hash 只放在文档层，不再进每条 cue 的 ID。用解析序号而不用 SRT 原编号 `index`，因为序号由解析过程保证唯一、连续。
2. **提示里的 key 直接用这个 ID**，只读上下文与待译 JSON 里都一样。不在每个请求内重新编号成 1..N，因此追问与对半拆分时 key 不变、运行日志可以对照，也不需要映射表。
3. **校验不做近似匹配**：回复里的 key 仍须与待译 ID 完全相同（ADR-0029「按条收下」不变）。

## 身份

- 产品翻译配方 `q3-translate-v2`，`RECIPE_HASH` `e51911c4997dcc5df77f6ef730ec1d1afa467a46ce711c0f64b0a95744281162`；与 v1 相比只多一个字段 `cue_keys: "srt-ordinal-v1"`，并改了 `rule` 文字（`tests/core/test_translate_recipes.py` 钉住）。
- run 目录名随配方名变成 `q3-translate-v2__s<seed>__n<names_sha12>/`，旧的 `q3-translate-v1__…` 目录不再复用，重跑即重译。

## 依据

- 旧 ID `<sha8>-cue-<n>` 里的 8 位十六进制前缀对模型没有信息量。前缀有重复片段时，模型会稳定地少抄或多抄一段：`9bcebe02` 被写成 `9bce02`、`9bcece02` 或 `9bcecebe02`，校验判 `missing`，换 seed 与对半拆分都复现（`kototoki-si6`；跑次见 [2026-11-28 retry-failed](../research/runs/2026-11-28-retry-failed.md)）。
- 2026-11-29 在 Strata（0.2.13.1，engine build 0.1.60，`strata launch --no-tui --model iq3_s`）上重放该文件全部 18 个抄错 key 的请求：原请求重放时 18 个里 12 个仍抄错（Strata 同 seed 输出不可复现）；只把 `9bcebe02-cue-` 前缀删掉、其余字节不变后，18 个回复的 key 全部正确。

## 未验证

- 没有按新配方跑整片产品批量，也没有做翻译质量对比。理由：提示文字与翻译规则没变，只换了 key 的写法；新配方以后的产品批量即验收。
- 用 JSON schema 约束解码（Strata 的 `response_format`）来强制 key，另立 `kototoki-75q` 评估（探针结果记在该票），不在本决定内。
