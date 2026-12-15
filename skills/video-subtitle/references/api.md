# 脚本接口参考（按需加载）

**加载时机**：调用 `scripts/video_subtitle.py` 的 `probe` / `fetch` / `audio` / `normalize` / `export` 前读取本文件核对参数与返回字段。不确定参数时优先运行 `python scripts/video_subtitle.py <子命令> --help`，以实现为准。

## 命令

```bash
# 1. 探测；可选 --browser chrome/edge/firefox 使用浏览器现有登录态
python scripts/video_subtitle.py probe "https://www.youtube.com/watch?v=VIDEO_ID"
python scripts/video_subtitle.py probe "BV1KwNvzqECx"

# 2. 提取字幕，输出 .segments.json、.txt、.srt、.md
python scripts/video_subtitle.py fetch "视频URL" "输出目录"
python scripts/video_subtitle.py fetch "视频URL" "输出目录" --lang zh-CN
# --no-innertube：跳过 YouTube Innertube 直连，直接走 yt-dlp（排查 Innertube 异常时用）
python scripts/video_subtitle.py fetch "视频URL" "输出目录" --no-innertube

# 3. 明确无字幕时仅下载音轨，返回可供转写工具使用的绝对路径
python scripts/video_subtitle.py audio "视频URL" "输出目录"

# 4. 将 AudioTranscribe 文本、Whisper JSON、SRT、VTT、JSON3、TTML 统一导出
python scripts/video_subtitle.py normalize "转写结果.txt" "输出目录" --source asr --platform bilibili --lang zh --url "原始视频URL" --video-id "BV号" --uploader "UP主"
python scripts/video_subtitle.py normalize "whisper.json" "输出目录" --source asr --platform youtube --lang en --url "原始视频URL"
# --duration 覆盖视频总时长（秒）；不传时取最后一段的 end 作为 duration_s
# --source 不传时默认 unknown，MD 里会显示为“未知”，务必显式传 asr

# 从统一 JSON 重新生成四种交付文件（.segments.json、.txt、.srt、.md）；原始 segments 不会被重切结果覆盖
python scripts/video_subtitle.py export "文稿.segments.json" "输出目录"
```

## 返回字段（以实现为准）

- `probe`：`ok`、`id`、`title`、`uploader`、`duration_s`、`url`、`platform`、`duration`（格式化时钟串）、`has_subtitles`、`manual_subtitles`、`automatic_captions`、`next`（`fetch` 或 `audio`）。
- `fetch`：`ok`、`platform`、`source`、`language`、`segments`、`paths`、`srt_quality`、`warnings`。
- `audio`：`ok`、`audio`（绝对路径）、`bytes`（文件字节数）、`next: transcribe_then_normalize`。
- `normalize`：`ok`、`source`、`segments`、`paths`、`srt_quality`；支持 `--duration`、`--title`、`--url`、`--video-id`、`--uploader`、`--platform`、`--lang`，`--source` 默认 `unknown`。
- `export`：`ok`、`segments`、`paths`、`srt_quality`，实际写出 `.segments.json`、`.txt`、`.srt`、`.md` **四种**文件（不是三种）。

## 退出码

成功 `0`；`error_code: no_subtitles` 为 `2`；其他 `ToolError`（`language_mismatch`、`subtitles_available`、`invalid_timeline`、`tool_error`）为 `1`。判成败看 `ok` 字段，不要只看退出码是否为 0 以外的任意值。

## `srt_quality` 完整字段

`source_segments`（原始片段数）、`srt_segments`（SRT 条数）、`max_duration_s`、`max_text_chars`、`over_duration`、`over_characters`、`overlaps`（时间重叠条数）、`nonpositive`（时长 ≤ 0 的条数）、`text_preserved`（文本完整性）、`split_applied`（是否发生重切）、`timing`（`original` 或 `estimated_within_source_segments`）、`target`（`max_seconds` / `max_chars`，即 5.0 / 40）、`needs_review`。

- `needs_review: true` 时必须继续重切、重新对齐或说明残留问题，不能静默交付。
- NaN、Infinity、负起点及 `end <= start` 会返回 `invalid_timeline`，不会伪造终点。
- 同名输出通过原子独占占用自动使用 `-2`、`-3` 等后缀，禁止覆盖上一版原始稿。

## `review_status` 恒为 `unreviewed`

`normalize` 固定写入 `unreviewed`，`export` 原样沿用输入 JSON 里的值（缺省也是 `unreviewed`）。导出文件里的 `review_status` / MD 的“校对状态”行**不能用来证明校对程度**，修订稿导出后依然是 `unreviewed`。核实范围只能写在 `verification.md` 与 `changes.md` 里，并在报告中明示；不要因为文件元数据写着别的值就当作已校对。

## 平台路径提示

Windows 上把脚本返回的绝对音频路径直接交给 AudioTranscribe；不要把 Git Bash 的 `/tmp` 路径当成 Windows 真实路径。使用本地 Whisper 时优先输出 JSON，再用 `normalize` 导入；不要把无时间轴的纯文本伪造成 SRT。

## 静默丢弃的片段

`normalize_segments` 对缺少 `start`/`end` 字段、或无法转成 float 的片段**直接跳过不报错**；SRT/VTT 中时间轴解析失败的块、XML 中时间属性异常的 `<p>` 同样静默跳过。交付前用 `srt_quality` 交叉核对：`source_segments` 应与转写工具报告的段数一致，`srt_segments` 只应大于等于 `source_segments`（重切只会变多），`text_preserved` 必须为 `true`；对不上就说明有片段被丢弃或文本缺失，必须回到原始转写结果排查，不要直接交付。
