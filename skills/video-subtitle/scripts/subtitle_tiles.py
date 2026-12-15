#!/usr/bin/env python3
"""Download only a short clip, crop the burned-in subtitle band and tile sampled frames into one image."""

from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Callable, Sequence

YTDLP = os.environ.get("YTDLP", "yt-dlp")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE", "ffprobe")
DEFAULT_BAND = "0.81:0.13"
DEFAULT_FPS = "1/2"
DEFAULT_TILE = "2x12"
DEFAULT_NAME = "sub"
DEFAULT_FORMAT = "png"
MAX_WINDOW_S = 1800.0
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".flv", ".mov", ".m4v", ".ts", ".avi"}
FORMATS = ("png", "jpg")
NON_FULL_RANGE_HINT = "Non full-range YUV"

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


class ToolError(Exception):
    code = "tool_error"
    next_step: str | None = None


class InvalidArgument(ToolError):
    code = "invalid_argument"


class DownloadFailed(ToolError):
    code = "download_failed"


class ProbeFailed(ToolError):
    code = "probe_failed"


class TileFailed(ToolError):
    code = "tile_failed"
    next_step = "retry_with_png"


class MissingOutput(ToolError):
    code = "missing_output"


def normalize_url(raw: str) -> str:
    value = raw.strip()
    if re.fullmatch(r"BV[0-9A-Za-z]{10}", value) or re.fullmatch(r"av\d+", value):
        return f"https://www.bilibili.com/video/{value}"
    if re.match(r"^(?:www\.)?(?:b23\.tv|bilibili\.com)/", value):
        return "https://" + value
    return value


def format_clock(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def parse_clock(value: str) -> float:
    text = value.strip().replace(",", ".")
    if not text:
        raise InvalidArgument("时间窗口中存在空的时间段")
    parts = text.split(":")
    if len(parts) not in {1, 2, 3}:
        raise InvalidArgument(f"无法解析时间段 {value!r}；应形如 m:ss 或 h:mm:ss")
    seconds = 0.0
    for part in parts:
        if not re.fullmatch(r"\d+(?:\.\d+)?", part):
            raise InvalidArgument(f"无法解析时间段 {value!r}；应形如 m:ss 或 h:mm:ss")
        seconds = seconds * 60 + float(part)
    return seconds


def parse_window(raw: str) -> dict[str, Any]:
    """Parse ``m:ss-m:ss`` / ``h:mm:ss-h:mm:ss`` into seconds plus a normalized label."""
    text = raw.strip()
    if "-" not in text:
        raise InvalidArgument(f"时间窗口必须写成 起-止（如 0:00-0:48），收到 {raw!r}")
    left, right = text.split("-", 1)
    start = parse_clock(left)
    end = parse_clock(right)
    if not (math.isfinite(start) and math.isfinite(end)):
        raise InvalidArgument(f"时间窗口必须是有限数字，收到 {raw!r}")
    if start < 0:
        raise InvalidArgument(f"时间窗口起点不能为负，收到 {raw!r}")
    if end <= start:
        raise InvalidArgument(f"时间窗口终点必须大于起点，收到 {raw!r}")
    duration = end - start
    if duration > MAX_WINDOW_S:
        raise InvalidArgument(
            f"时间窗口长度 {duration:.1f}s 超过上限 {MAX_WINDOW_S:.0f}s；本脚本只下载局部片段，请缩小窗口"
        )
    return {
        "raw": text,
        "label": f"{format_clock(start)}-{format_clock(end)}",
        "start_s": round(start, 3),
        "end_s": round(end, 3),
        "duration_s": round(duration, 3),
    }


def parse_band(raw: str) -> dict[str, Any]:
    """Parse ``Y:H`` ratios of the subtitle band and validate the 0–1 range."""
    text = raw.strip()
    if ":" not in text:
        raise InvalidArgument(f"字幕带必须写成 Y:H（如 {DEFAULT_BAND}），收到 {raw!r}")
    left, right = text.split(":", 1)
    try:
        y = float(left.strip())
        h = float(right.strip())
    except ValueError as exc:
        raise InvalidArgument(f"字幕带必须是两个浮点数（如 {DEFAULT_BAND}），收到 {raw!r}") from exc
    if not (math.isfinite(y) and math.isfinite(h)):
        raise InvalidArgument(f"字幕带必须是有限数字，收到 {raw!r}")
    if not (0.0 <= y < 1.0):
        raise InvalidArgument(f"字幕带起始比例 Y 必须在 [0, 1) 内，收到 {y}")
    if not (0.0 < h <= 1.0):
        raise InvalidArgument(f"字幕带高度比例 H 必须在 (0, 1] 内，收到 {h}")
    if y + h > 1.0 + 1e-9:
        raise InvalidArgument(f"字幕带超出画面底部：Y+H = {y + h:.3f} > 1")
    return {"y": y, "h": h}


def parse_tile(raw: str) -> dict[str, Any]:
    text = raw.strip().lower()
    match = re.fullmatch(r"(\d+)x(\d+)", text)
    if not match:
        raise InvalidArgument(f"拼图网格必须写成 列x行（如 {DEFAULT_TILE}），收到 {raw!r}")
    cols, rows = int(match.group(1)), int(match.group(2))
    if cols < 1 or rows < 1:
        raise InvalidArgument(f"拼图网格的列数和行数都必须大于 0，收到 {raw!r}")
    if cols * rows > 400:
        raise InvalidArgument(f"拼图网格 {cols}x{rows} 过大（{cols * rows} 格），请拆分窗口")
    return {"cols": cols, "rows": rows, "label": f"{cols}x{rows}"}


def parse_fps(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if not re.fullmatch(r"\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?", text):
        raise InvalidArgument(f"抽帧率必须是数字或分数（如 1/2、2、0.5），收到 {raw!r}")
    try:
        rate = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise InvalidArgument(f"无法解析抽帧率 {raw!r}") from exc
    if rate <= 0:
        raise InvalidArgument(f"抽帧率必须大于 0，收到 {raw!r}")
    if rate > 10:
        raise InvalidArgument(f"抽帧率 {raw!r} 过高（每秒 {float(rate):.2f} 帧），本工具用于稀疏取证采样")
    return {"label": text, "rate": rate}


def parse_format(raw: str) -> str:
    text = raw.strip().lower().lstrip(".")
    if text == "jpeg":
        text = "jpg"
    if text not in FORMATS:
        raise InvalidArgument(f"输出格式只能是 {' 或 '.join(FORMATS)}，收到 {raw!r}")
    return text


def safe_name(raw: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw.strip()).strip(" .")
    return (value or DEFAULT_NAME)[:120]


def crop_expression(band: dict[str, Any]) -> str:
    """ffmpeg crop filter for the subtitle band: ``crop=iw:ih*H:0:ih*Y``."""
    return f"crop=iw:ih*{band['h']:g}:0:ih*{band['y']:g}"


def tile_filter(band: dict[str, Any], fps: dict[str, Any], tile: dict[str, Any]) -> str:
    return f"{crop_expression(band)},fps={fps['label']},tile={tile['label']}"


def output_path(output_dir: Path, name: str, fmt: str) -> Path:
    return output_dir / f"{safe_name(name)}.{fmt}"


def clip_template(output_dir: Path, name: str) -> str:
    return str(output_dir / f"{safe_name(name)}.clip.%(ext)s")


def build_download_command(url: str, window_label: str, template: str) -> list[str]:
    """yt-dlp command that fetches only the requested section as a video-only stream."""
    return [
        YTDLP,
        "--no-warnings",
        "--no-playlist",
        "--download-sections",
        f"*{window_label}",
        "--force-keyframes-at-cuts",
        "-f",
        "bv*[height<=1080]",
        "-o",
        template,
        url,
    ]


def build_probe_command(clip: Path) -> list[str]:
    return [
        FFPROBE,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "json",
        str(clip),
    ]


def build_tile_command(clip: Path, output: Path, band: dict[str, Any], fps: dict[str, Any], tile: dict[str, Any], fmt: str) -> list[str]:
    command = [
        FFMPEG,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(clip),
        "-an",
        "-vf",
        tile_filter(band, fps, tile),
        "-frames:v",
        "1",
    ]
    if fmt == "jpg":
        command.extend(["-q:v", "2"])
    command.append(str(output))
    return command


def run_process(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def stderr_summary(process: subprocess.CompletedProcess[str], limit: int = 3) -> str:
    text = (process.stderr or process.stdout or "").strip()
    if not text:
        return "无 stderr 输出"
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tail = lines[-limit:]
    return " | ".join(tail)


def ensure_product(path: Path, what: str) -> int:
    """Every intermediate product must exist and be non-empty; ffmpeg -ss past the end is silent."""
    if not path.is_file():
        raise MissingOutput(f"{what}未生成：{path}（ffmpeg 超出片段末尾时不会报错也不会产出文件，请检查窗口是否有效）")
    size = path.stat().st_size
    if size <= 0:
        raise MissingOutput(f"{what}为空文件：{path}")
    return size


def find_clip(directory: Path, stem: str) -> Path | None:
    candidates = [
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in VIDEO_EXTS and path.stem.startswith(stem)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_size)


def parse_dimensions(stdout: str) -> tuple[int, int]:
    try:
        data = json.loads(stdout or "{}")
    except json.JSONDecodeError as exc:
        raise ProbeFailed(f"ffprobe 返回了无法解析的宽高信息：{stdout[:200]!r}") from exc
    for stream in data.get("streams") or []:
        try:
            width = int(stream.get("width") or 0)
            height = int(stream.get("height") or 0)
        except (TypeError, ValueError):
            continue
        if width > 0 and height > 0:
            return width, height
    raise ProbeFailed("ffprobe 未读到视频流宽高；片段可能不含视频轨")


def probe_dimensions(clip: Path, runner: Runner) -> tuple[int, int]:
    process = runner(build_probe_command(clip))
    if process.returncode:
        raise ProbeFailed(f"ffprobe 读取宽高失败：{stderr_summary(process)}")
    return parse_dimensions(process.stdout)


def frame_times_s(window: dict[str, Any], fps: dict[str, Any], tile: dict[str, Any]) -> list[float]:
    """Approximate absolute timestamps (in the original video) of each tile cell."""
    rate = fps["rate"]
    times: list[float] = []
    for index in range(tile["cols"] * tile["rows"]):
        moment = window["start_s"] + float(index / rate)
        if moment > window["end_s"]:
            break
        times.append(round(moment, 3))
    return times


def estimate_frames(window: dict[str, Any], fps: dict[str, Any]) -> int:
    return max(1, int(math.floor(window["duration_s"] * float(fps["rate"]) + 1e-6)))


def download_clip(url: str, window_label: str, template: str, directory: Path, stem: str, runner: Runner) -> Path:
    process = runner(build_download_command(url, window_label, template))
    if process.returncode:
        raise DownloadFailed(f"yt-dlp 片段下载失败：{stderr_summary(process)}")
    clip = find_clip(directory, stem)
    if clip is None:
        raise MissingOutput(
            f"yt-dlp 结束后未找到片段文件（模板 {template}）；窗口可能超出视频时长或该格式不可用"
        )
    ensure_product(clip, "下载的视频片段")
    return clip


def make_tiles(
    url: str,
    output_dir: Path,
    window_raw: str,
    band_raw: str,
    fps_raw: str,
    tile_raw: str,
    name_raw: str,
    keep_clip: bool,
    fmt_raw: str,
    runner: Runner | None = None,
) -> dict[str, Any]:
    runner = runner or run_process
    window = parse_window(window_raw)
    band = parse_band(band_raw)
    fps = parse_fps(fps_raw)
    tile = parse_tile(tile_raw)
    fmt = parse_format(fmt_raw)
    stem = safe_name(name_raw)

    target_dir = Path(output_dir).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    output = output_path(target_dir, stem, fmt)
    if output.exists():
        output.unlink()

    warnings: list[str] = []
    clip: Path | None = None
    clip_removed = False
    clip_bytes = 0
    width = height = 0
    size = 0
    with tempfile.TemporaryDirectory(prefix=f"{stem}-clip-", dir=target_dir) as temp:
        temp_dir = Path(temp)
        template = clip_template(temp_dir, stem)
        clip = download_clip(normalize_url(url), window["label"], template, temp_dir, stem, runner)
        clip_bytes = clip.stat().st_size
        width, height = probe_dimensions(clip, runner)
        process = runner(build_tile_command(clip, output, band, fps, tile, fmt))
        if process.returncode:
            detail = stderr_summary(process)
            hint = ""
            if fmt == "jpg" or NON_FULL_RANGE_HINT in (process.stderr or ""):
                hint = f"；{NON_FULL_RANGE_HINT} 等问题会让 jpeg 输出失败，请改用 --format png"
            raise TileFailed(f"ffmpeg 裁剪拼图失败：{detail}{hint}")
        size = ensure_product(output, "拼图文件")
        if keep_clip:
            kept = target_dir / f"{stem}.clip{clip.suffix or '.mp4'}"
            try:
                clip.replace(kept)
                clip = kept
            except OSError as exc:
                warnings.append(f"临时片段保留失败：{exc}")
        else:
            try:
                clip.unlink(missing_ok=True)
                clip_removed = True
            except OSError as exc:
                warnings.append(f"临时片段清理失败：{exc}")

    if width < 1080:
        warnings.append(f"实际分辨率 {width}x{height}，并非 1080p；字幕带比例基于实际画面计算")
    band_top = int(round(height * band["y"]))
    band_height = max(1, int(round(height * band["h"])))
    return {
        "ok": True,
        "video": normalize_url(url),
        "output_dir": str(target_dir),
        "path": str(output),
        "format": fmt,
        "bytes": size,
        "width": width,
        "height": height,
        "window": window["label"],
        "window_seconds": {
            "start": window["start_s"],
            "end": window["end_s"],
            "duration": window["duration_s"],
        },
        "fps": fps["label"],
        "tile": tile["label"],
        "band": {
            "y": band["y"],
            "h": band["h"],
            "crop": crop_expression(band),
            "top_px": band_top,
            "height_px": band_height,
        },
        "sampling": {
            "mode": "frame_sampling",
            "per_sentence": False,
            "note": "这是按 fps 抽帧采样，不是逐句字幕；格子时间仅为估算值，需人工换算真实时间",
            "estimated_frames": estimate_frames(window, fps),
            "cells": tile["cols"] * tile["rows"],
            "cell_times_s": frame_times_s(window, fps, tile),
        },
        "clip": {
            "path": str(clip) if clip is not None else "",
            "bytes": clip_bytes,
            "kept": bool(keep_clip),
            "removed": bool(clip_removed),
        },
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="subtitle_tiles.py",
        description=(
            "烧录字幕取证：只下载可疑时间窗的局部画面，裁出底部字幕带，抽帧拼成一张图后一次读完。"
            "输出为 JSON（stdout）。抽帧是采样而非逐句，时间需人工换算。"
        ),
        epilog=(
            "示例：python scripts/subtitle_tiles.py BV1KwNvzqECx out "
            '--window "0:00-0:48" --band "0.81:0.13" --fps "1/2" --tile "2x12" --name sub01'
        ),
    )
    parser.add_argument("url", help="视频 URL 或 BV 号（BV/av 会自动展开为 B站链接）")
    parser.add_argument("output_dir", help="输出目录，不存在则创建")
    parser.add_argument(
        "--window",
        required=True,
        help='起止时间，形如 "m:ss-m:ss" 或 "h:mm:ss-h:mm:ss"，例如 "0:00-0:48"',
    )
    parser.add_argument(
        "--band",
        default=DEFAULT_BAND,
        help=f'字幕带比例 "Y:H"，Y 为起始纵向比例、H 为高度比例，0–1，默认 {DEFAULT_BAND}',
    )
    parser.add_argument("--fps", default=DEFAULT_FPS, help=f'ffmpeg 抽帧率（数字或分数），默认 {DEFAULT_FPS}')
    parser.add_argument("--tile", default=DEFAULT_TILE, help=f'拼图网格 "列x行"，默认 {DEFAULT_TILE}')
    parser.add_argument("--name", default=DEFAULT_NAME, help=f"输出文件名主干，默认 {DEFAULT_NAME}")
    parser.add_argument("--keep-clip", action="store_true", help="保留下载的临时视频片段（默认删除）")
    parser.add_argument(
        "--format",
        default=DEFAULT_FORMAT,
        help=f"输出图片格式：{' / '.join(FORMATS)}，默认 {DEFAULT_FORMAT}（jpeg 在部分片段会因 {NON_FULL_RANGE_HINT} 失败）",
    )
    return parser


def main(argv: Sequence[str] | None = None, runner: Runner | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = make_tiles(
            args.url,
            args.output_dir,
            args.window,
            args.band,
            args.fps,
            args.tile,
            args.name,
            args.keep_clip,
            args.format,
            runner=runner,
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except ToolError as exc:
        result = {"ok": False, "error_code": exc.code, "error": str(exc)}
        if exc.next_step:
            result["next"] = exc.next_step
        print(json.dumps(result, ensure_ascii=False))
        return 2 if isinstance(exc, InvalidArgument) else 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error_code": "tool_error", "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
