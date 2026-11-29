"""STT／cue／媒体／内嵌字幕的配方常量与 `recipe_hash`（规格 §1.1、§10.2）；翻译配方只在 `kototoki/translate/recipes.py`。

这里的值改变模型输入或输出，因此不进配置文件：改动任何一项即得到新的 `recipe_hash`，
已有产物按产物契约失效重算。各值取自已验证的 demo 实现（来源写在每节注释里）。

模块页：docs/architecture/modules/config-and-media.md。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from kototoki.artifacts import object_hash

SAMPLE_RATE = 16000
MAX_WINDOW_SAMPLES = 30 * SAMPLE_RATE

# --- 媒体：派生 16 kHz 单声道 PCM16 WAV（下混取自 experiments/corpus/prepare_round2.py，规格 §2.2） --------

# 按声道布局写死的下混表达式。系数为 ffmpeg 标准下混权重（前左右 1、中置 0.707、环绕 0.707、丢 LFE）
# 除以权重和后向下截到 6 位小数，系数和 ≤ 1，满幅输入不削波。按声道序号引用，
# 布局未标注（ffprobe 无 channel_layout）时按声道数取对应布局。不用 `-ac 1` 的隐式矩阵。
PAN: dict[str, str] = {
    "mono": "anull",  # 单声道直通
    "stereo": "pan=mono|c0=0.5*c0+0.5*c1",  # 与基线证据 hf-ii-full.wav 相同
    # FL FR FC LFE BL BR；5.1(side) 为 FL FR FC LFE SL SR，序号相同
    "5.1": "pan=mono|c0=0.242659*c0+0.242659*c1+0.171560*c2+0.171560*c4+0.171560*c5",
    "5.1(side)": "pan=mono|c0=0.242659*c0+0.242659*c1+0.171560*c2+0.171560*c4+0.171560*c5",
    # FL FR FC LFE BC SL SR
    "6.1": "pan=mono|c0=0.207125*c0+0.207125*c1+0.146437*c2+0.146437*c4+0.146437*c5+0.146437*c6",
    # FL FR FC LFE BL BR SL SR
    "7.1": "pan=mono|c0=0.180668*c0+0.180668*c1+0.127732*c2+0.127732*c4+0.127732*c5+0.127732*c6+0.127732*c7",
}
# ffprobe 没给 channel_layout 时按声道数选布局（嵌在 MEDIA 里，进 hash）。
LAYOUT_BY_CHANNELS = {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}
# 视为同一语言的标签（ffprobe `tags.language`，大小写不敏感，其余标签只转小写）；音轨与内嵌字幕选轨共用，进 MEDIA。
LANGUAGE_ALIASES = {"ja": "jpn", "jp": "jpn", "jpn": "jpn"}

MEDIA: dict[str, Any] = {
    "id": "media-pcm16k-v3",
    "decode": "from the video container by absolute stream index",
    # AAC 先转封装再解码（v3，kototoki-29z）：MP4 等容器里的 AAC 只在开头声明一次声道配置，中途一个坏包
    # （错误的 program config element）会把解码器卡在错的配置上、此后整段输出全零；MPEG-TS 里每帧带 ADTS 头，
    # 解码器逐帧按头重置。TS 输入的时间零点另行对回原容器：itsoffset = 所选音轨首包 pts − 容器 start_time。
    "remux": {
        "codecs": ["aac"],
        "command": "-map 0:<index> -c:a copy -f mpegts pipe:1",
        "input": "-itsoffset <first audio packet pts - format start_time> -f mpegts -i pipe:0",
    },
    # 采样率标错纠正（v2，batch-run-fixes 02）：AAC 头声明的采样率与容器时间戳不符时，按真实值解码。
    # 只在探测阶段看元数据（nb_frames × 1024 ÷ 流时长），只认这两对；纠正滤镜放在 timeline_filter 前，
    # asetrate 会按比例改写时间戳，asetpts 把它拉回容器时间，async 对齐因而照常工作。
    "sample_rate_correction": {
        "codec": "aac", "profile": "LC", "frame_samples": 1024,
        "pairs": [[48000, 44100], [44100, 48000]],  # [声明值, 真实值]
        "relative_tolerance": 0.01,                  # |实测 ÷ 真实值 − 1| 不超过此值即命中
        "filter": "asetrate={true},asetpts=PTS*{true}/{declared}",
    },
    # 起始静音补齐、间隙补零，sample 0 即视频 0 秒；offset_s 恒为 0。min_hard_comp 默认 0.1 s：单个坏包
    # 丢掉的 21 ms 不补，最多积到 0.1 s 才补；v3 降到 10 ms，坏包处逐个补齐（kototoki-29z）。
    "timeline_filter": "aresample=async=1:min_hard_comp=0.01:first_pts=0",
    "pan": PAN,
    "layout_by_channels": LAYOUT_BY_CHANNELS,
    # 音轨选择（media.select_audio）：所选音轨决定派生 WAV，规则因而进 hash
    "audio_selection": {
        "rule": "language tag normalized equals [input] audio_language normalized and not disposition.comment; "
                "disposition.default first, else the first such stream; no match: the first audio stream",
        "language_aliases": LANGUAGE_ALIASES,
    },
    # 降采样用 ffmpeg 默认 swr，与基线证据（hf-ii-full.wav）逐字节一致。2026-10-14 曾改 soxr 28 bit，
    # 最终验收发现 soxr 使 Pyannote 少保留约 10% 语音、CER 高于基线，2026-10-15 用户裁定改回（票据 10）。
    "resample_filter": f"aresample={SAMPLE_RATE}",
    "codec": "pcm_s16le",
    "output_flags": ["-fflags", "+bitexact", "-flags:a", "+bitexact"],
    "sample_rate": SAMPLE_RATE,
    "channels": 1,
    "offset_s": 0,
    # 解码时长短于视频流超过此值判截断失败；长于视频超过此值只告警
    "duration_tolerance_s": 1.0,
}

# --- VAD（来源 experiments/w0_demo/vad_candidates.py `CurrentPyannoteVad`、`chunk_intervals`；ADR-0003） ----

VAD: dict[str, Any] = {
    "id": "pyannote-current-source-span-merge-v1",
    "package": ["pyannote.audio", "4.0.7"],
    "model_id": "pyannote/segmentation-3.0",
    "model_revision": "e66f3d3b9eb0873085418a7b813d3b369bf160bb",
    "requires_powerset": True,
    "pipeline": "pyannote.audio.pipelines.VoiceActivityDetection",
    "instantiate": {"min_duration_on": 0.0, "min_duration_off": 0.0},
    "native_options": {"onset": 0.5, "offset": 0.5, "powerset_conversion": True,
                       "speaker_reduction": "max before overlap-add"},
    "precision": "float32",
    "device": "cuda:0",  # 第一版固定，不设配置键
    "sample_rate": SAMPLE_RATE,
    "chunk_policy": {
        "id": "source-span-merge-v1",
        "max_chunk_samples": MAX_WINDOW_SAMPLES,
        "interval_conversion": "floor start, ceil end, clip to source, sorted union",
        "merge": "greedy whole intervals while source span fits",
        "long_interval_split": f"hard split every {MAX_WINDOW_SAMPLES} source samples",
        "additional_padding_samples": 0,
        "internal_silence": "retained",
        "concatenation": False,
        "seconds": "sample / 16000, nextafter toward +inf when truncation would undershoot",
    },
}

# --- ASR w0（来源 experiments/w0_demo/asr.py；W0 契约 w0-pyannote-current-mms-v1） -------------------------
# 解码同 W0 基线；特征改用 faster-whisper 自带的 FeatureExtractor（ADR-0035「W0 特征」，与基线的移植特征链不同）；
# `guard` 是产品在解码之后加的整窗守卫，实现在 kototoki/guard.py：
# 复读（ADR-0030「复读 repeat-strict」，来源 experiments/asr_robustness_v15/repeat.py 的 `repeat-strict`）、语速与已知幻听句（ADR-0030）。

W0: dict[str, Any] = {
    "id": "w0-faster-whisper-large-v3-fwmel-guard-v3",
    "baseline": "w0-pyannote-current-mms-v1",
    "model": "faster-whisper large-v3 (CTranslate2)",
    "device": "cuda:0",
    "compute_type": "float16",
    "language": "ja",
    "task": "transcribe",
    "batch_size": 1,
    "condition_on_previous_text": False,
    "features": {
        "n_mels": 128, "crop_samples": MAX_WINDOW_SAMPLES, "frames": 3000,
        "extractor": "faster_whisper.FeatureExtractor from the model's preprocessor_config (padding=160)",
        "per_window": "extractor(window)[..., :-1], then zero-pad / trim the Mel to frames "
                      "(as faster_whisper BatchedInferencePipeline + pad_or_trim)",
    },
    "decode_options": {
        "beam_size": 5, "patience": 1, "length_penalty": 1, "suppress_blank": True,
        "suppress_tokens": [-1], "no_repeat_ngram_size": 0, "repetition_penalty": 1,
        "initial_prompt": None, "without_timestamps": True, "prefix": None, "hotwords": None,
        "max_length": "model.max_length",
    },
    # 整窗守卫（ADR-0030）：先复读，再在（折叠后的）文字上看语速与已知幻听句；第一个置空的规则生效。
    "guard": {
        "normalize": "kototoki.judge.normalize",
        "order": "repeat-strict, then speech-rate, then hallucination-phrase on the possibly collapsed text; "
                 "the first blank wins",
        "repeat": {
            "rule": "repeat-strict", "min_period": 2, "min_copies": 10, "min_count": 10, "min_length": 3,
            "min_coverage": 0.5,
            "action": "collapse tandem run to its first unit; blank via failed_windows if still flagged",
        },
        # 人说不出的语速：Whisper 在极短窗口上编出的整句；也保证 MMS（每帧 20 ms）放得下全部字符
        "speech_rate": {
            "rule": "speech-rate", "max_chars_per_s": 20,
            "measure": "normalized character count / (window end - start seconds); blank when greater",
            "action": "blank via failed_windows",
        },
        # Whisper large-v3 在无可辨语音时编出的视频结尾字幕（随模型，不随内容）；整窗规范化文字等于其一才置空
        "hallucination_phrases": {
            "rule": "hallucination-phrase",
            "phrases": ["ご視聴ありがとうございました", "チャンネル登録よろしくお願いします", "byH"],
            "match": "whole-window normalized text equals one phrase",
            "action": "blank via failed_windows",
        },
    },
}

# --- ASR x0（来源 experiments/x0_demo/asr.py、experiments/qwen/run_qwen.py；X0 契约） ------------------------

X0: dict[str, Any] = {
    "id": "x0-qwen3-asr-1.7b-duration-cap-v2",
    "baseline": "x0-qwen3-asr-1.7b-v1",
    "model_id": "Qwen/Qwen3-ASR-1.7B-hf",
    "model_revision": "bcd2b5b7f32b480ab5790554cfa8347f246a14f3",
    "device": "cuda:0",
    "dtype": "bfloat16",
    "attn_implementation": "sdpa",
    "language": "ja",
    "processor": "native AutoProcessor.apply_transcription_request, sampling_rate 16000, no padding to 30 s",
    # 生成上限随窗口时长（ADR-0042）：复读窗口提早截断；正常窗口实测最多约 5.8 token/s、170 token
    "generate": {"max_new_tokens": {"base": 32, "per_second": 10,
                                    "rule": "base + ceil(per_second * window samples / 16000)"},
                 "do_sample": False},
    "batch_size": 1,
    "previous_text_conditioning": False,
    "token_limit": "window reaching max_new_tokens is emptied and recorded in failed_windows",
}

# --- ASR cross（w0 与 x0 的整窗输出逐区间由 w0 的 Whisper 打分裁决；依据 docs/research/2026-10-19-asr-pair-cross-score.md） ---

CROSS: dict[str, Any] = {
    "id": "cross-w0-x0-whisper-judge-v1",
    # 嵌套两路子配方：任一子配方改动都会改变 cross 的 hash。
    "w0": W0,
    "x0": X0,
    "judge": {
        "scorer": "w0 ctranslate2 Whisper.align teacher-forced, score = sum log text_token_probs, EOT excluded, "
                  "empty text = 0",
        "start_sequence": "tokenizer.sot_sequence (<|startoftranscript|><|ja|><|transcribe|>), CT2 appends "
                          "<|notimestamps|> itself; equals the product prompt without timestamps and "
                          "without initial prompt",
        "text_form": "raw window text; interval characters replaced via normalize offsets; "
                     "whole window falls back to normalized text when any mapping fails",
        "normalize": "NFKC, drop Unicode punctuation and whitespace (kototoki.judge.normalize, "
                     "copied from kototoki_eval)",
        "intervals": "char-level Levenshtein (tie: diagonal, delete, insert); maximal non-match runs",
        "decision": "take x0 iff score_x - score_w > margin; independent per interval, "
                    "all accepted flips applied together",
        "margin": -1.0,
        "length_weight": 0.0,
        "max_batch": 16,
        "identical_windows": "keep w0, not scored",
        "empty_result": "keep w0",
        "x0_failed_window": "keep w0",
        "w0_failed_window": "stays failed",
        "score_error": "keep w0, warn, count",  # 打分抛 RuntimeError：该窗口取 w0，不作窗口级失败
        "x0_text_cleaning": "drop whitespace adjacent to a non-ASCII character in x0 text only; w0 text untouched",  # judge.clean_x0
    },
}

# --- 强制对齐（来源 experiments/w0_demo/alignment.py；MMS 对齐模块页） --------------------------------------

MMS: dict[str, Any] = {
    "id": "mms-1b-all-jpn-ctc-v1",
    "model_id": "facebook/mms-1b-all",
    "adapter": "jpn",
    "device": "cuda:0",
    "dtype": "float32",
    "sample_rate": SAMPLE_RATE,
    "normalization": {"do_normalize": True, "padding": "max_length", "max_length": "max(400, n_samples)",
                      "attention_mask_in_forward": False},
    "numeric_policy": {"matmul_allow_tf32": False, "cudnn_allow_tf32": True, "cudnn_benchmark": False},
    "dictionary": "char.lower() -> id for vocab ids < model.config.vocab_size",
    "char_targets": "per original char, lowercased; skip edge whitespace and '|'; OOV -> wildcard column",
    "wildcard": "appended column = max over non-blank log-probs per frame",
    "time_semantics": "ctc_nonblank_token_span",
    "seconds_decimals": 3,
}

# --- 日文 cue（规格 §5.2；显示规则数值在配置文件 [cues]，作为身份的配置键另行记录） --------------------------

CUES: dict[str, Any] = {
    "id": "ja-cues-v1",
    "split_order": "sentence endings and gaps, then soft breaks, then hard character split",
    # 票据 12：词内拖长音在 CTC 发射点之间留下假间隙，间隔只在跨 VAD 子段时断句
    "gap_break": "a gap over max_gap_s breaks only when it is not inside one VAD segment",
    "untimed_fill": {"inner": "linear interpolation between timed neighbours (time_source=interpolated)",
                     "edge": "extrapolate at the neighbour per-character duration, clipped to the window",
                     "failed_window": "distribute over the window's VAD segments (time_source=fallback)"},
    # 整窗回退每字符时长上限（秒）；cues 直接读这个值（票据 04）
    "fallback_max_char_s": 0.25,
    "lead_out": "extend end by lead_out_s without crossing the next cue start",
    "millisecond_rounding": "floor(x * 1000 + 0.5)",
}

# --- 内嵌日文字幕（ADR-0024；有可用文本字幕轨的文件跳过 STT，`ja.srt` 直接取自字幕轨） ------------------------

EMBEDDED: dict[str, Any] = {
    "id": "embedded-ja-subtitle-v2",
    # 文本字幕编码白名单（ffprobe `codec_name`）；位图字幕（PGS、VobSub、DVB）不在其中，视为没有字幕轨
    "codecs": ["ass", "mov_text", "ssa", "subrip", "webvtt"],
    # v2（2026-11-12）：forced 也认标题里的 "forced"（v1 只看 disposition）
    "select": "language matches, codec listed, not forced (forced disposition, or 'forced' in the title, "
              "case-insensitive); default disposition first, then lowest stream index",
    "convert": "ffmpeg -map 0:<index> -c:s srt -f srt",
    # 实现在 kototoki/embedded.py；规则按 ffmpeg n9.0.2 对 ASS／SubRip／mov_text 的实际输出定
    "clean": ["strip <i>/<b>/<u>/<s>/<font> tags and {\\...} override blocks", "literal \\h and \\N become spaces",
              "join the lines of a cue with one space and collapse whitespace",
              "drop cues that are empty, are ASS drawing commands, or have a non-positive duration",
              "drop repeats of the same (start, end, text)", "stable sort by (start, end)", "renumber from 1"],
}


def recipe_hash(recipe: Mapping[str, Any]) -> str:
    """配方常量的规范 JSON 的 SHA256；产物身份的 `recipe_hash` 字段。"""
    return object_hash(recipe)
