---
name: video-subtitle
description: 通用视频字幕提取、转写与核实，覆盖 YouTube、B站、抖音、小红书及其他 yt-dlp 支持的网站。先探测并优先获取人工或自动字幕，明确无字幕时仅提取音轨并用 AudioTranscribe 或 Whisper 兜底；保留原始稿，修订留痕，导出 TXT、SRT、MD、segments.json，并验收 SRT 可读性与核实覆盖率。用户给视频链接并要求字幕、文字稿、逐字稿、转录、核实字幕或总结视频内容时使用。只读公开内容，不下载完整视频，不绕过登录、付费或地区限制。
agent_created: true
---

# 通用视频字幕提取

规范入口是 `scripts/video_subtitle.py`；B站旧脚本已迁移到 `scripts/bilibili-legacy.sh`（已弃用），`scripts/bili.sh` 只作为转发兼容入口。脚本只依赖 Python 标准库与 yt-dlp，YouTube 直连使用 Innertube，不要求安装 Node.js 包。

核心原则：**机器输出是待核实的数据，不是待润色的草稿。先保真，再核实；原始稿不覆写，修订必须有证据、有记录。**

## 标准流程

1. **先定验收标准**：确认用户只要转写，还是还要求画面/原音核实；同时确认输出格式、SRT 可读性、核实范围和访问边界。不能把“文件已导出”当成“字幕可用”。
2. **先盘点工具**：优先使用现有 Python、yt-dlp、ffmpeg、抽帧和读图能力。OCR 不是核实的前置条件；额外安装或绕行设置 10 分钟时间盒，超时回退到已可用方案并报告限制。
3. **探测路由**：用 `probe` 获取标题、作者、时长、人工字幕和自动字幕，先确认抓到正确视频。保留探测结论；解析失败、登录限制与明确无字幕必须分开报告。
4. **获取内容**：有字幕轨用 `fetch`；只有明确无字幕轨才用 `audio` 仅提取音轨并转写。把结果归一化为相同 segment 模型。
5. **保存原始版本**：首次归一化结果是原始证据，只读保留。不得凭语感、上下文或“听起来更合理”直接替换人名、专名、数字或其他原文。
6. **生成可读 SRT**：导出时按标点和语义边界重切超长、超长字数片段，目标每条约 2–5 秒、最多约 40 个字符；原始 JSON/TXT/MD 片段不变。检查最长时长、最大字数、文本完整性和时间重叠。段内重切时间属于估算，不得冒充词级对齐。
7. **需要核实时先建清单**：从原始稿提取全部人名、机构名、专名、数字及语义异常项，逐项记录证据和状态，再开始核对；普通连接词可抽样，但必须说明抽样方法与实际覆盖率。
8. **分开交付原始稿与修订稿**：修订只写入新文件，同时交付修订记录和未决项。报告必须准确说明“哪些已核对、哪些未核对”，不得把专名数字核对夸大为全文校对。

## 路由与回退

- YouTube：先试 Innertube 字幕轨；失败或受限时自动回退 yt-dlp，并保留 warning。
- B站：沿用 yt-dlp 元信息与字幕逻辑；排除 `danmaku`，弹幕不是字幕。
- 抖音、小红书及其他平台：使用 yt-dlp 的人工/自动字幕轨；多数短视频没有独立字幕轨，应预期走 ASR。
- `fetch` 返回 `error_code: no_subtitles` 时才进入 ASR；`language_mismatch` 表示已有其他语言字幕，不提供 `next: audio`；`tool_error` 不能转述成“无字幕”。
- `audio` 也会先探测字幕轨；存在字幕轨时返回 `subtitles_available` 并指向 `fetch`，探测或解析失败时不下载音轨。
- 无字幕与访问失败分开处理；两者都失败时如实报告，不换账号或绕过限制重试。

统一模型：

```json
{
  "version": 1,
  "video": {"id": "", "title": "", "uploader": "", "duration_s": 0, "url": "", "platform": ""},
  "source": "innertube-manual | innertube-automatic | yt-dlp-manual | yt-dlp-automatic | asr",
  "review_status": "unreviewed",
  "language": "",
  "segments": [{"start": 0.0, "end": 2.5, "text": "..."}]
}
```

## 命令

在 skill 目录运行，或将脚本路径替换为绝对路径：

```bash
# 1. 探测；可选 --browser chrome/edge/firefox 使用浏览器现有登录态
python scripts/video_subtitle.py probe "https://www.youtube.com/watch?v=VIDEO_ID"
python scripts/video_subtitle.py probe "BV1KwNvzqECx"

# 2. 提取字幕，输出 .segments.json、.txt、.srt、.md
python scripts/video_subtitle.py fetch "视频URL" "输出目录"
python scripts/video_subtitle.py fetch "视频URL" "输出目录" --lang zh-CN

# 3. 明确无字幕时仅下载音轨，返回可供转写工具使用的绝对路径
python scripts/video_subtitle.py audio "视频URL" "输出目录"

# 4. 将 AudioTranscribe 文本、Whisper JSON、SRT、VTT、JSON3、TTML 统一导出
python scripts/video_subtitle.py normalize "转写结果.txt" "输出目录" --source asr --platform bilibili --lang zh --url "原始视频URL" --video-id "BV号" --uploader "UP主"
python scripts/video_subtitle.py normalize "whisper.json" "输出目录" --source asr --platform youtube --lang en --url "原始视频URL"

# 从统一 JSON 重新生成三种交付格式；原始 segments 不会被重切结果覆盖
python scripts/video_subtitle.py export "文稿.segments.json" "输出目录"
```

`fetch`、`normalize` 和 `export` 的结果包含 `srt_quality`：原始片段数、SRT 条数、最长时长、最大字数、超限条数、文本完整性与时间轴类型。`needs_review: true` 时必须继续重切、重新对齐或说明残留问题，不能静默交付。NaN、Infinity、负起点及 `end <= start` 会返回 `invalid_timeline`，不会伪造终点。同名输出通过原子独占占用自动使用 `-2`、`-3` 等后缀，禁止覆盖上一版原始稿。

Windows 上把脚本返回的绝对音频路径直接交给 AudioTranscribe；不要把 Git Bash 的 `/tmp` 路径当成 Windows 真实路径。使用本地 Whisper 时优先输出 JSON，再用 `normalize` 导入；不要把无时间轴的纯文本伪造成 SRT。

## ASR 兜底

1. 执行 `audio`，确认返回 `ok: true` 和音频绝对路径。
2. 调用 AudioTranscribe 转写，或在已有 Whisper/faster-whisper 环境中转写；保留每段起止时间，能取得词级时间戳时一并保留。
3. AudioTranscribe 文本格式为 `[起点,终点,说话人] 文本`，保存为 UTF-8 文本后执行 `normalize --source asr`。
4. Whisper JSON 需含 `segments` 数组，每段含 `start/end/text`；直接执行 `normalize --source asr`。
5. 原始 ASR 稿必须标注“ASR 机器转写，未逐句校对”，提醒核对专有名词、人名、数字和口音较重部分。

## 核实、证据与修订

### 核实清单

开始核实前建立 `verification.md`，至少包含：

| ID | 时间码 | 类型 | 原始文本 | 候选修订 | 证据 | 状态 |
|---|---|---|---|---|---|---|
| 1 | 00:12:30 | 人名/数字/专名/语义疑点 | 原始写法 | 无证据时留空 | 原音、画面、独立材料等 | 未核实 |

- 人名、机构名、专名和数字目标是 **N/N 全部核对**；自动提取后还要人工补漏。
- 普通正文若只抽样，报告抽样数量、位置选择方法和未覆盖范围。
- 状态只能使用可解释的结论：`未核实`、`已确认`、`待人工听辨`、`无法确认`；不得用“应该没问题”。

### 证据规则

- 优先级通常为：**原音/人工听辨 ＞ 独立人工材料 ＞ ASR、自动硬字幕等机器来源**。
- 视频自带硬字幕也可能是自动生成的，只能作为旁证；两个自动来源一致不等于正确。
- 画面硬字幕、手写笔记、算术校验和领域词表可帮助定位错误，但结论要写明具体依据。
- 两个来源一致但语义不通时，标为“待人工听辨”，不得默认正确。
- 抽样应优先打在专名、数字、低置信度和语义异常处，不用“每 N 秒一帧”替代风险导向核实。

### 修订规则

- 原始 `.segments.json`、TXT、MD 不覆写；修订稿使用单独文件名，如 `*.reviewed.md`。
- 同步交付 `changes.md`，每处修改记录：`时间码｜原文｜改文｜证据｜状态`。
- 没有证据的候选写法只能行内标注为 `〔疑：原文｜候选：xxx〕`，不得直接落入修订正文。
- 只完成专名数字核对时，标注“专名数字 N/N 已核对，其余未逐句校对”，不能标为“全文已校对”。

## 输出与验收

每次交付前逐项检查：

- [ ] 视频标题、作者、平台、时长、字幕语言、原始片段数与 SRT 条数已报告。
- [ ] 明确区分人工字幕、自动字幕和 ASR，不统称为“官方字幕”。
- [ ] ASR/自动字幕的校对状态与实际核实覆盖范围一致，没有夸大。
- [ ] 原始稿未被修订覆盖，所有实际修改都能在 `changes.md` 中找到。
- [ ] SRT 目标约 2–5 秒/条、约 40 字以内；若有超限，已继续处理或明确列为未决项。
- [ ] SRT 没有文本遗漏、重复或时间重叠；段内估算时间已说明并抽查关键点。
- [ ] 专名数字报告 N/N 核对结果；普通正文只报告实际覆盖范围。
- [ ] 未决项逐项列出时间码、疑点和所需人工动作，不藏在正文里。
- [ ] TXT 是无时间轴正文，SRT 是可读性视图，MD 含元信息和原始逐段时间戳，`.segments.json` 是后续加工的原始数据源。
- [ ] B站分 P 默认处理链接指向的当前 P；需要其他 P 时使用对应 `?p=N` 链接。
- [ ] 长视频先报告时长，再按用户要求处理全集或指定区间；不得因时长擅自改下完整视频。

## 边界与故障

- 平台“支持”指 yt-dlp 能解析公开可访问内容，不保证每个站点、每个视频始终可用；平台接口和反爬策略会变化。
- 优先无登录访问。只有用户明确要求且浏览器已登录时才使用 `--browser`；不要索取密码或手工 Cookie。
- **本 skill 不下载完整视频。** “需要看视频核实”不是默认例外；优先使用公开页面、已有画面、音轨或合法的局部手段。若用户坚持完整下载，先明确说明这已偏离本 skill 边界并单独确认处理方案，不得静默执行。
- 不绕过大会员、付费、私密、地区或 DRM 限制，不换账号重试。
- Innertube 是非公开稳定接口，失败时保留 warning 并回退 yt-dlp；两者都失败时如实报告。
- ASR 稿件默认是未校对文本，不作为逐字准确的原文引用；部分核实后也只能声明实际覆盖范围。
