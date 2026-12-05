from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

SCRIPT = Path(__file__).parents[1] / "scripts" / "video_subtitle.py"
SPEC = importlib.util.spec_from_file_location("video_subtitle", SCRIPT)
vs = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(vs)


def document(platform="generic"):
    return vs.make_document(
        {"id": "abc", "title": "测试视频", "uploader": "作者", "duration_s": 4, "url": "https://example.com/v", "platform": platform},
        "asr",
        "zh",
        [{"start": 0, "end": 2.25, "text": "第一句"}, {"start": 2.25, "end": 4, "text": "第二句"}],
    )


class PlatformTests(unittest.TestCase):
    def test_platform_detection(self):
        cases = {
            "https://youtu.be/abcdefghijk": "youtube",
            "https://www.youtube.com/shorts/abcdefghijk": "youtube",
            "https://www.bilibili.com/video/BV1KwNvzqECx": "bilibili",
            "https://b23.tv/abc": "bilibili",
            "https://www.douyin.com/video/123": "douyin",
            "https://www.xiaohongshu.com/explore/123": "xiaohongshu",
            "https://xhslink.com/a/123": "xiaohongshu",
            "https://vimeo.com/123": "generic",
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(vs.detect_platform(url), expected)

    def test_bilibili_and_youtube_shorthands(self):
        self.assertEqual(vs.normalize_url("BV1KwNvzqECx"), "https://www.bilibili.com/video/BV1KwNvzqECx")
        self.assertEqual(vs.normalize_url("av123"), "https://www.bilibili.com/video/av123")
        self.assertEqual(vs.youtube_video_id(vs.normalize_url("abcdefghijk")), "abcdefghijk")

    def test_youtube_url_variants(self):
        for url in (
            "https://www.youtube.com/watch?v=abcdefghijk",
            "https://youtu.be/abcdefghijk?t=2",
            "https://www.youtube.com/shorts/abcdefghijk",
            "https://www.youtube.com/embed/abcdefghijk",
        ):
            with self.subTest(url=url):
                self.assertEqual(vs.youtube_video_id(url), "abcdefghijk")


class ParserTests(unittest.TestCase):
    def test_srt(self):
        segments = vs.parse_timestamp_blocks("1\n00:00:01,000 --> 00:00:02,500\nHello <b>world</b>\n\n")
        self.assertEqual(segments, [{"start": 1.0, "end": 2.5, "text": "Hello world"}])

    def test_vtt_with_cue_settings(self):
        text = "WEBVTT\n\n00:00:03.000 --> 00:00:05.000 line:90%\n第二句\n"
        self.assertEqual(vs.parse_timestamp_blocks(text)[0]["start"], 3.0)

    def test_asr_with_speaker_and_continuation(self):
        text = "[0:01.000,0:02.500,0] 你好\n继续说一句\n[0:03.000,0:04.000,1] 世界\n"
        segments = vs.parse_asr_text(text)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0]["text"], "你好 继续说一句")

    def test_json3(self):
        data = {"events": [{"tStartMs": 1000, "dDurationMs": 1500, "segs": [{"utf8": "hello\n"}, {"utf8": "world"}]}]}
        self.assertEqual(vs.parse_json3(data), [{"start": 1.0, "end": 2.5, "text": "hello world"}])

    def test_ttml_and_youtube_srv3(self):
        ttml = '<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="00:00:01.000" end="00:00:02.000">字幕</p></body></tt>'
        srv3 = '<timedtext><body><p t="2000" d="1500"><s>下一句</s></p></body></timedtext>'
        self.assertEqual(vs.parse_xml_subtitles(ttml)[0]["text"], "字幕")
        self.assertEqual(vs.parse_xml_subtitles(srv3)[0]["start"], 2.0)

    def test_danmaku_excluded_and_manual_preferred(self):
        info = {"subtitles": {"danmaku": [], "zh-CN": []}, "automatic_captions": {"en": []}}
        self.assertEqual(vs.choose_languages(info, None), (["zh-CN"], []))
        self.assertEqual(vs.choose_languages(info, "en"), ([], ["en"]))

    def test_timestamp_rounding(self):
        self.assertEqual(vs.format_clock(59.9996, True), "00:01:00,000")

    def test_invalid_timeline_is_rejected_with_segment_and_reason(self):
        cases = [
            (5, 4, "end 必须大于 start"),
            (-1, 2, "start 不能小于 0"),
            (float("nan"), 2, "start 必须是有限数字"),
            (1, float("nan"), "end 必须是有限数字"),
            (float("inf"), 2, "start 必须是有限数字"),
            (1, float("inf"), "end 必须是有限数字"),
            (float("-inf"), 2, "start 必须是有限数字"),
            (1, float("-inf"), "end 必须是有限数字"),
        ]
        for start, end, reason in cases:
            with self.subTest(start=start, end=end):
                with self.assertRaises(vs.InvalidTimeline) as caught:
                    vs.normalize_segments([{"start": 0, "end": 1, "text": "正常"}, {"start": start, "end": end, "text": "异常"}])
                self.assertEqual(caught.exception.code, "invalid_timeline")
                self.assertIn("第 2 个字幕片段", str(caught.exception))
                self.assertIn(reason, str(caught.exception))

    def test_format_clock_rejects_non_finite_values(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "有限数字"):
                vs.format_clock(value, True)


class ProbeTests(unittest.TestCase):
    def test_probe_uses_platform_neutral_fields(self):
        info = {
            "id": "BV1KwNvzqECx",
            "title": "测试视频",
            "uploader": "作者",
            "duration": 4,
            "subtitles": {"zh-CN": []},
            "automatic_captions": {"en": []},
        }
        with patch.object(vs, "run_ytdlp_info", return_value=info):
            result = vs.cmd_probe(argparse.Namespace(url="BV1KwNvzqECx", browser=None))
        self.assertTrue(result["has_subtitles"])
        self.assertEqual(result["manual_subtitles"], ["zh-CN"])
        self.assertEqual(result["automatic_captions"], ["en"])
        self.assertNotIn("has_cc", result)
        self.assertNotIn("cc_langs", result)


class ExportTests(unittest.TestCase):
    def test_all_outputs_and_unified_schema(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = vs.write_outputs(document(), Path(temp))
            self.assertEqual(set(paths), {"json", "txt", "srt", "md"})
            saved = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["segments"][0], {"start": 0.0, "end": 2.25, "text": "第一句"})
            self.assertIn("00:00:00,000 --> 00:00:02,250", Path(paths["srt"]).read_text(encoding="utf-8"))
            self.assertIn("[0:00] 第一句", Path(paths["md"]).read_text(encoding="utf-8"))
            self.assertIn("第一句第二句", Path(paths["txt"]).read_text(encoding="utf-8"))

    def test_srt_resplit_preserves_source_document(self):
        raw = [{"start": 0.0, "end": 12.0, "text": "第一句。第二句！第三句？"}]
        display = vs.resplit_segments(raw)
        self.assertEqual([segment["text"] for segment in display], ["第一句。", "第二句！", "第三句？"])
        self.assertEqual("".join(segment["text"] for segment in display), raw[0]["text"])
        self.assertTrue(all(0 < segment["end"] - segment["start"] <= 5 for segment in display))
        quality = vs.srt_quality(raw, display)
        self.assertFalse(quality["needs_review"])
        self.assertTrue(quality["text_preserved"])
        self.assertEqual(quality["timing"], "estimated_within_source_segments")

        with tempfile.TemporaryDirectory() as temp:
            doc = vs.make_document(
                {"id": "abc", "title": "长段", "uploader": "作者", "duration_s": 12, "url": "", "platform": "bilibili"},
                "asr",
                "zh",
                raw,
            )
            paths = vs.write_outputs(doc, Path(temp))
            saved = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["segments"], raw)
            self.assertEqual(saved["review_status"], "unreviewed")
            self.assertEqual(Path(paths["srt"]).read_text(encoding="utf-8").count("-->"), 3)
            md = Path(paths["md"]).read_text(encoding="utf-8")
            self.assertIn("字幕类型：ASR 机器转写", md)
            self.assertIn("校对状态：未逐句校对", md)
            self.assertIn("段内时间为估算", md)

    def test_srt_quality_handles_long_text_and_flags_impossible_split(self):
        dense = [{"start": 0.0, "end": 60.2, "text": "字" * 445}]
        dense_view = vs.resplit_segments(dense)
        dense_quality = vs.srt_quality(dense, dense_view)
        self.assertTrue(dense_quality["text_preserved"])
        self.assertFalse(dense_quality["needs_review"])
        self.assertLessEqual(dense_quality["max_duration_s"], 5.0)
        self.assertLessEqual(dense_quality["max_text_chars"], 40)

        sparse = [{"start": 0.0, "end": 60.0, "text": "短句"}]
        sparse_view = vs.resplit_segments(sparse)
        sparse_quality = vs.srt_quality(sparse, sparse_view)
        self.assertTrue(sparse_quality["text_preserved"])
        self.assertTrue(sparse_quality["needs_review"])
        self.assertEqual(sparse_quality["over_duration"], 2)

    def test_repeated_export_never_overwrites_previous_raw_files(self):
        with tempfile.TemporaryDirectory() as temp:
            first = vs.write_outputs(document(), Path(temp))
            original = Path(first["json"]).read_bytes()
            second = vs.write_outputs(document(), Path(temp))
            self.assertNotEqual(first["json"], second["json"])
            self.assertTrue(second["json"].endswith("-2.segments.json"))
            self.assertEqual(Path(first["json"]).read_bytes(), original)
            self.assertTrue(all(Path(path).is_file() for path in second.values()))

    def test_concurrent_exports_atomically_claim_unique_file_groups(self):
        workers = 6
        for attempt in range(3):
            with self.subTest(attempt=attempt), tempfile.TemporaryDirectory() as temp:
                output_dir = Path(temp)
                original = vs.write_outputs(document(), output_dir)
                original_bytes = {key: Path(path).read_bytes() for key, path in original.items()}
                barrier = threading.Barrier(workers)
                local = threading.local()
                real_open = vs.os.open

                def synchronized_open(*args, **kwargs):
                    if not getattr(local, "entered", False):
                        local.entered = True
                        barrier.wait(timeout=10)
                    return real_open(*args, **kwargs)

                def export(_):
                    return vs.write_outputs(document(), output_dir)

                with patch.object(vs.os, "open", side_effect=synchronized_open):
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futures = [pool.submit(export, index) for index in range(workers)]
                        results = [future.result(timeout=20) for future in futures]

                stems = {Path(paths["json"]).name.removesuffix(".segments.json") for paths in results}
                self.assertEqual(len(stems), workers)
                all_paths = [path for paths in results for path in paths.values()]
                self.assertEqual(len(set(all_paths)), workers * 4)
                self.assertTrue(all(Path(path).is_file() for path in all_paths))
                for key, path in original.items():
                    self.assertEqual(Path(path).read_bytes(), original_bytes[key])

    def test_failed_export_cleans_only_its_placeholders(self):
        with tempfile.TemporaryDirectory() as temp:
            output_dir = Path(temp)
            original = vs.write_outputs(document(), output_dir)
            original_bytes = {key: Path(path).read_bytes() for key, path in original.items()}
            real_write_text = Path.write_text

            def fail_on_new_srt(path, data, *args, **kwargs):
                if path.parent == output_dir and path.name.endswith("-2.srt"):
                    raise OSError("injected write failure")
                return real_write_text(path, data, *args, **kwargs)

            with patch.object(Path, "write_text", fail_on_new_srt), self.assertRaisesRegex(OSError, "injected"):
                vs.write_outputs(document(), output_dir)
            self.assertEqual(list(output_dir.glob("*-2.*")), [])
            for key, path in original.items():
                self.assertEqual(Path(path).read_bytes(), original_bytes[key])

    def test_invalid_timeline_cli_returns_structured_error(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "invalid.json"
            source.write_text(json.dumps({"segments": [{"start": 5, "end": 4, "text": "错误时间轴"}]}), encoding="utf-8")
            process = subprocess.run(
                [sys.executable, str(SCRIPT), "normalize", str(source), str(Path(temp) / "out")],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(process.returncode, 1)
            result = json.loads(process.stdout)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "invalid_timeline")
            self.assertIn("第 1 个字幕片段", result["error"])
            self.assertNotIn("next", result)
            self.assertNotIn("Traceback", process.stderr)

    def test_whisper_json_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "whisper.json"
            source.write_text(json.dumps({"segments": [{"start": 0, "end": 1.5, "text": "Whisper 文本"}]}), encoding="utf-8")
            out = Path(temp) / "out"
            process = subprocess.run(
                [sys.executable, str(SCRIPT), "normalize", str(source), str(out), "--source", "asr", "--url", "https://example.com/v", "--video-id", "abc", "--uploader", "作者"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            result = json.loads(process.stdout)
            self.assertTrue(all(Path(path).is_file() for path in result["paths"].values()))
            self.assertFalse(result["srt_quality"]["needs_review"])
            self.assertTrue(result["srt_quality"]["text_preserved"])
            saved = json.loads(Path(result["paths"]["json"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["video"]["id"], "abc")
            self.assertEqual(saved["video"]["uploader"], "作者")
            self.assertEqual(saved["video"]["url"], "https://example.com/v")


class RoutingTests(unittest.TestCase):
    def args(self, url):
        return argparse.Namespace(url=url, output_dir=self.temp, lang=None, browser=None, no_innertube=False)

    def test_youtube_prefers_innertube(self):
        with tempfile.TemporaryDirectory() as temp:
            self.temp = temp
            with patch.object(vs, "fetch_youtube_innertube", return_value=document("youtube")) as direct, patch.object(vs, "fetch_ytdlp_subtitles") as fallback:
                result = vs.cmd_fetch(self.args("https://youtu.be/abcdefghijk"))
                self.assertTrue(result["ok"])
                direct.assert_called_once()
                fallback.assert_not_called()

    def test_youtube_falls_back_and_bilibili_uses_existing_route(self):
        for url, platform in (("https://youtu.be/abcdefghijk", "youtube"), ("https://b23.tv/abc", "bilibili")):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as temp:
                self.temp = temp
                with patch.object(vs, "fetch_youtube_innertube", side_effect=vs.NoSubtitles("none")), patch.object(vs, "fetch_ytdlp_subtitles", return_value=document(platform)) as fallback:
                    result = vs.cmd_fetch(self.args(url))
                    self.assertEqual(result["platform"], platform)
                    fallback.assert_called_once()

    def test_ytdlp_language_mismatch_is_not_no_subtitles(self):
        with self.assertRaises(vs.LanguageMismatch) as caught:
            vs.choose_languages({"subtitles": {"en": []}, "automatic_captions": {}}, "zh")
        self.assertEqual(caught.exception.code, "language_mismatch")
        with self.assertRaises(vs.NoSubtitles):
            vs.choose_languages({"subtitles": {}, "automatic_captions": {}}, "zh")

    def test_language_mismatch_cli_has_no_audio_route(self):
        with tempfile.TemporaryDirectory() as temp:
            argv = ["video_subtitle.py", "fetch", "https://example.com/v", temp, "--lang", "zh"]
            stdout = io.StringIO()
            with patch.object(sys, "argv", argv), patch.object(
                vs, "run_ytdlp_info", return_value={"subtitles": {"en": []}, "automatic_captions": {}}
            ), redirect_stdout(stdout):
                returncode = vs.main()
            result = json.loads(stdout.getvalue())
            self.assertEqual(returncode, 1)
            self.assertEqual(result["error_code"], "language_mismatch")
            self.assertNotIn("next", result)

    def test_innertube_language_mismatch_is_distinct(self):
        player = {
            "captions": {
                "playerCaptionsTracklistRenderer": {
                    "captionTracks": [{"languageCode": "en", "baseUrl": "https://example.com/captions"}]
                }
            }
        }
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(player).encode("utf-8")
        page = '"INNERTUBE_API_KEY":"key","INNERTUBE_CLIENT_VERSION":"1.0"'
        with patch.object(vs, "http_text", return_value=page), patch.object(vs, "urlopen", return_value=response):
            with self.assertRaises(vs.LanguageMismatch) as caught:
                vs.fetch_youtube_innertube("https://youtu.be/abcdefghijk", "zh")
        self.assertEqual(caught.exception.code, "language_mismatch")

    def test_innertube_mismatch_is_preserved_if_fallback_has_no_tracks(self):
        with tempfile.TemporaryDirectory() as temp:
            self.temp = temp
            args = self.args("https://youtu.be/abcdefghijk")
            args.lang = "zh"
            with patch.object(vs, "fetch_youtube_innertube", side_effect=vs.LanguageMismatch("wrong language")), patch.object(
                vs, "fetch_ytdlp_subtitles", side_effect=vs.NoSubtitles("none")
            ):
                with self.assertRaises(vs.LanguageMismatch):
                    vs.cmd_fetch(args)


class AudioTests(unittest.TestCase):
    def test_audio_with_subtitle_track_returns_fetch_route_without_download(self):
        with tempfile.TemporaryDirectory() as temp:
            argv = ["video_subtitle.py", "audio", "https://example.com/v", temp]
            stdout = io.StringIO()
            with patch.object(sys, "argv", argv), patch.object(
                vs, "run_ytdlp_info", return_value={"subtitles": {"en": []}, "automatic_captions": {}}
            ), patch.object(vs.subprocess, "run") as download, redirect_stdout(stdout):
                returncode = vs.main()
            result = json.loads(stdout.getvalue())
            self.assertEqual(returncode, 1)
            self.assertEqual(result["error_code"], "subtitles_available")
            self.assertEqual(result["next"], "fetch")
            download.assert_not_called()

    def test_audio_probe_failure_does_not_download(self):
        args = argparse.Namespace(url="https://example.com/v", output_dir="unused", browser=None)
        with patch.object(vs, "run_ytdlp_info", side_effect=vs.ToolError("解析失败")), patch.object(
            vs.subprocess, "run"
        ) as download:
            with self.assertRaisesRegex(vs.ToolError, "解析失败"):
                vs.cmd_audio(args)
            download.assert_not_called()

    def test_audio_without_subtitles_keeps_normal_download_flow(self):
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp) / "audio.m4a"
            audio.write_bytes(b"audio")
            completed = subprocess.CompletedProcess([], 0, stdout=str(audio) + "\n", stderr="")
            args = argparse.Namespace(url="https://example.com/v", output_dir=temp, browser=None)
            with patch.object(vs, "run_ytdlp_info", return_value={"subtitles": {}, "automatic_captions": {}}), patch.object(
                vs.subprocess, "run", return_value=completed
            ) as download:
                result = vs.cmd_audio(args)
            self.assertTrue(result["ok"])
            self.assertEqual(result["audio"], str(audio.resolve()))
            self.assertEqual(result["next"], "transcribe_then_normalize")
            download.assert_called_once()


if __name__ == "__main__":
    unittest.main()
