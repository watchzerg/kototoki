# ADR-0044：AAC 音轨经 MPEG-TS 转封装解码，长段数字静音判 extract 失败

状态：已接受，2026-11-29（用户裁定），已实现；新配方尚未跑整片产品批量。
替代关系：
- 补充 [ADR-0007](0007-bilingual-subtitle-pipeline-architecture.md)「时间轴与解码」：AAC 音轨不再由一条 ffmpeg 命令直接从容器解码；`aresample=async=1:first_pts=0` 改为 `aresample=async=1:min_hard_comp=0.01:first_pts=0`。其余（sample 0 即输入 0 秒、`offset_s` 恒为 0、下混与重采样）不变。

范围：产品 extract（`kototoki/media.py`）派生 `audio-16k.wav` 的解码方式与时间轴补偿，以及 extract 的失败判定。

不改：音轨选择、下混、重采样器、采样率标错纠正、时长校验、非 AAC 音轨的解码路径、内嵌字幕抽取。

## 决定

1. **AAC 音轨先转封装再解码**：第一个 ffmpeg 把所选音轨原样流复制成 MPEG-TS（`-map 0:<index> -c:a copy -f mpegts pipe:1`），经管道交给第二个 ffmpeg 解码，滤镜链与输出不变。MP4 等容器里的 AAC 只在开头声明一次声道配置，中途一个坏包（错误的 program config element）会把解码器卡在错的配置上，此后每帧输出全零；TS 里每帧带 ADTS 头，解码器逐帧按头重置，坏包只影响那一帧。
2. **TS 输入的时间零点对回原容器**：解码命令加 `-itsoffset <所选音轨首包 pts − 容器 start_time>`（容器 `start_time` 未知按 0）。首包 pts 用 ffprobe 读，含编码器预滚（priming）的包，因此预滚样本落在原来的时间上、被 `first_pts=0` 裁掉或位于音轨起点前。
3. **补齐门槛降到 10 ms**：`aresample` 的 `min_hard_comp` 默认 0.1 s，偏差不到 0.1 s 不补；坏包丢掉的 21 ms 因此会积起来，最多偏 0.1 s。降到 0.01 s 后坏包处逐个补齐。
4. **数字静音兜底**：派生 WAV 里恰为 0 的样本连续超过 300 s（`media.MAX_DIGITAL_SILENCE_S`，不进 `MEDIA`）判 extract 失败，原因写明静音起点与长度、疑似解码器卡死，不留下 WAV。误伤（真实的长段静音、时间戳断开几分钟被补零）也是整个文件失败，用户裁定可以接受。最长零段、起点与全零合计记入 `probe.json` 的 `extract.diagnostics.digital_silence`。
5. 转封装进程的退出码非 0 判 extract 失败；其 stderr 附在 `extract.log` 末尾，有输出时记一条告警。

## 身份

- `MEDIA` 配方 id `media-pcm16k-v3`（原 `media-pcm16k-v2`），新增 `remux` 条目，`timeline_filter` 改为上文第 3 点。
- 所有已有的 `audio-16k.wav`、`probe.json` 身份随之失效，续跑会重新提取。正常 AAC 文件的 PCM 也会变（见下），VAD 起的下游产物因此全部重做。

## 依据

数据来自 [2026-11-28 retry-failed](../research/runs/2026-11-28-retry-failed.md) 的 `6a3f71d9853f`（约 4 h，约 47 s 处起有坏包，票 `kototoki-29z`）与同批 3 个正常文件，用 CPU 离线比较：

- 旧配方：WAV 237/238 分钟为数字静音。新配方：最长零段 0.8 s；与在 20 s、1800 s、7200 s、14000 s 处用 `-ss` 重新起解码器得到的片段对齐偏差均为 0 ms。
- 只转封装、不降门槛时，坏包之后整体偏 −64 ms（3 帧），三个时间点一致、不再增长；降门槛后为 0。
- 合成 MP4（AAC 从 0 s 开始带预滚、从 0.5 s 开始）上，新路径与旧单进程路径的起音时间一致（`tests/full/test_media_ffmpeg.py`）。
- `ChannelElement missing` 的 verbose 计数不能识别卡死：转封装后声音正常，ffmpeg 仍打出同样多的这类行。所以兜底看输出的 PCM。
- 同批 11 个正常文件旧 WAV 的最长数字静音为 5.7～50.4 s，离 300 s 有约 6 倍余量。

## 未验证与已知限制

- 正常 AAC 文件的 PCM 不再逐字节相同：抽查的 3 个文件起点附近（约 0.14 s 起，预滚处理不同）就有差别，样本数差 −810～+683。它们的时间戳与样本数本来就对不上（`net_padding_s` −9.7～+4.5 s，swr 反复丢弃或补入），新门槛补得更勤，同一时刻新旧 WAV 相差 5～43 ms。没有可信的真值判断哪一边更准。
- 300 s 阈值只基于 11 个正常文件；没有大样本统计。
- 只在 1 个卡死文件上验证；坏法不同、TS 也救不回来的文件靠第 4 点兜底。
- 11-12 首批中 15 个疑似同类文件的已发布字幕尚未核查。
- 新配方没有跑整片产品批量，ASR 与字幕质量没有复测。

## 沿革

- 2026-11-29：AAC 音轨改经 MPEG-TS 转封装解码，`min_hard_comp` 降到 10 ms，长段数字静音判失败（`media-pcm16k-v3`）。
