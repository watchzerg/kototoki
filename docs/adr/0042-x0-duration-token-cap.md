# ADR-0042：产品 x0 的生成上限改为随窗口时长

状态：已接受，2026-11-29（用户裁定），已实现；真实模型尚未按新配方运行。
替代关系：
- 取代 [ADR-0035](0035-cross-default-native-whisper-features.md)「身份」中的 X0 与 CROSS `recipe_hash`（W0 不变）。

范围：产品 x0 路径（`[stt] engine = x0`，以及 `cross` 的 x0 一路）每个窗口的 `max_new_tokens`。

不改：X0 研究基线身份（只作历史）、x0 其余生成参数（greedy、batch 1、无前文）、触顶窗口的处理（置空并记入 `failed_windows`，`cross` 取 w0）、W0 配方、`cross` 裁判规则。

## 决定

1. 每个窗口的 `max_new_tokens` = `32 + ceil(10 × 窗口秒数)`，秒数取窗口采样数 / 16000。窗口最长 30 s，上限最大 332；原先是固定 4096。
2. 达到本窗上限的窗口仍按原规则作为失败窗口返回，`reason` 仍是 `token_limit_reached: generated <n> tokens`；trace 新增字段 `max_new_tokens` 记本窗上限。
3. 产品 X0 配方 id 改为 `x0-qwen3-asr-1.7b-duration-cap-v2`，`baseline` 字段记 `x0-qwen3-asr-1.7b-v1`，表示其余参数取自该契约。`cross` 的 id 仍是 `cross-w0-x0-whisper-judge-v1`，hash 随嵌套的 X0 改变。
4. x0 每 25 个窗口记一行 INFO 进度（窗口序号／总数、已失败窗口数、已用时间）；日志不含窗口文字，不进配方身份。

## 身份

- X0：`4936621b248a219c0001c2a646a936be88afe934c4cb72d027f5b45d30b51cc3`（原 `5d1bec25fbb4acae6d82a866620faf75e2c55498aa304c1dadd7dc401bfd057b`）。
- CROSS：`1b89edf57dbbc50086e6ffd43860898676ddcb9048b37aed64d04074913de0b2`（原 `4041dd2496f73aa3e46f17afc2a769c161a94e7d7894a3bc0f48f2d9decb2cf2`）。
- 已有的 x0／`cross` asr 产物身份随之失效，续跑会从 asr 阶段重做。

## 依据

数据来自 [2026-11-28 retry-failed](../research/runs/2026-11-28-retry-failed.md) 的 11 个文件、2749 个 x0 窗口（票 `kototoki-w1k`）：

- 旧上限下 613 窗（22.3%）生成到 4096 才截断，占 x0 推理 14.97 h 中的 13.01 h；这些窗口的产出本来就被丢弃。
- 正常结束的窗口最多 170 token、最高约 5.8 token/s；另有 87 个窗口在 618～4061 token 之间自行结束，内容是复读。两组之间没有窗口。
- 用新规则回放这批 trace：不足 200 token 的正常窗口没有一个触顶，最接近的只用到本窗上限的 52%；会触顶的是那 613 窗加上 87 个长复读窗口，x0 推理预计从 14.97 h 降到约 1.7 h。
- 那 87 个长复读窗口在旧配方下有 59 个经 `cross` 裁判采用了 x0 的局部改写，合计只有 22 个字符；新配方下它们整窗取 w0。
- 模型自带 `generation_config.max_new_tokens` 是 512；研究期取 4096 的理由只是"不截断"，不涉及质量。

## 未验证与已知限制

- 时间节省是用 trace 按生成 token 数比例估算的，没有用新配方实跑。
- 上限系数只基于这一批 11 个文件；语速更快的材料若有正常窗口超过 10 token/s，会被截断并整窗取 w0，看 `failed_windows` 里 `token_limit_reached` 的比例可发现。
- 质量（CER）没有重测；按回放，差别只在上述长复读窗口。

## 沿革

- 2026-11-29：产品 x0 的 `max_new_tokens` 由固定 4096 改为 `32 + ceil(10 × 秒数)`，并加 x0 逐窗进度日志。
