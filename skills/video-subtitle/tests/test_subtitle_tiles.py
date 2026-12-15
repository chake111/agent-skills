from __future__ import annotations

import argparse
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

SCRIPT = Path(__file__).parents[1] / "scripts" / "subtitle_tiles.py"
SPEC = importlib.util.spec_from_file_location("subtitle_tiles", SCRIPT)
st = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(st)


def completed(args, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(list(args), returncode, stdout, stderr)


class FakeRunner:
    """Stands in for yt-dlp / ffprobe / ffmpeg without touching the network."""

    def __init__(self, width=852, height=480, fail=None, no_output=False, probe_stdout=None):
        self.width = width
        self.height = height
        self.fail = fail or {}
        self.no_output = no_output
        self.probe_stdout = probe_stdout
        self.calls: list[list[str]] = []

    def __call__(self, command):
        command = list(command)
        self.calls.append(command)
        tool = Path(command[0]).name
        if tool in self.fail:
            return completed(command, returncode=1, stderr=self.fail[tool])
        if tool == "yt-dlp":
            template = command[command.index("-o") + 1]
            clip = Path(template.replace("%(ext)s", "mp4"))
            clip.parent.mkdir(parents=True, exist_ok=True)
            clip.write_bytes(b"\x00" * 2048)
            return completed(command, stdout="")
        if tool == "ffprobe":
            payload = self.probe_stdout
            if payload is None:
                payload = json.dumps({"streams": [{"width": self.width, "height": self.height}]})
            return completed(command, stdout=payload)
        if tool == "ffmpeg":
            output = Path(command[-1])
            if not self.no_output:
                output.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 512)
            return completed(command)
        raise AssertionError(f"unexpected command: {command}")


class WindowTests(unittest.TestCase):
    def test_minute_second_window(self):
        window = st.parse_window("0:00-0:48")
        self.assertEqual(window["start_s"], 0.0)
        self.assertEqual(window["end_s"], 48.0)
        self.assertEqual(window["duration_s"], 48.0)
        self.assertEqual(window["label"], "0:00-0:48")

    def test_hour_window(self):
        window = st.parse_window("1:02:03-1:02:59")
        self.assertEqual(window["start_s"], 3723.0)
        self.assertEqual(window["end_s"], 3779.0)
        self.assertEqual(window["duration_s"], 56.0)

    def test_seconds_are_accepted(self):
        self.assertEqual(st.parse_window("10-20")["duration_s"], 10.0)

    def test_fractional_seconds(self):
        self.assertEqual(st.parse_window("0:00.5-0:01.5")["end_s"], 1.5)

    def test_invalid_windows(self):
        for raw in ("", "0:00", "0:48-0:00", "0:10-0:10", "a:b-c:d", "0:00-", "-0:10", "0:0:0:1-0:0:2"):
            with self.subTest(raw=raw):
                with self.assertRaises(st.InvalidArgument):
                    st.parse_window(raw)

    def test_window_too_long(self):
        with self.assertRaises(st.InvalidArgument):
            st.parse_window("0:00-40:00")


class BandTests(unittest.TestCase):
    def test_default_band(self):
        band = st.parse_band("0.81:0.13")
        self.assertEqual((band["y"], band["h"]), (0.81, 0.13))

    def test_crop_expression(self):
        self.assertEqual(st.crop_expression(st.parse_band("0.81:0.13")), "crop=iw:ih*0.13:0:ih*0.81")

    def test_full_height_band(self):
        self.assertEqual(st.parse_band("0:1")["h"], 1.0)

    def test_invalid_bands(self):
        for raw in ("", "0.81", "0.81:", "a:b", "1.2:0.1", "-0.1:0.2", "0.9:0.5", "0.5:0", "0.5:1.5"):
            with self.subTest(raw=raw):
                with self.assertRaises(st.InvalidArgument):
                    st.parse_band(raw)


class TileFpsFormatTests(unittest.TestCase):
    def test_tile(self):
        tile = st.parse_tile("2x12")
        self.assertEqual((tile["cols"], tile["rows"], tile["label"]), (2, 12, "2x12"))

    def test_tile_uppercase_and_spaces(self):
        self.assertEqual(st.parse_tile(" 3X4 ")["label"], "3x4")

    def test_invalid_tiles(self):
        for raw in ("", "2", "2x", "x12", "0x12", "2x0", "2*12", "2x12x3", "30x30"):
            with self.subTest(raw=raw):
                with self.assertRaises(st.InvalidArgument):
                    st.parse_tile(raw)

    def test_fps(self):
        self.assertEqual(st.parse_fps("1/2")["label"], "1/2")
        self.assertEqual(float(st.parse_fps("1/2")["rate"]), 0.5)
        self.assertEqual(float(st.parse_fps("2")["rate"]), 2.0)

    def test_invalid_fps(self):
        for raw in ("", "abc", "0", "1/0", "-1", "60", "1/"):
            with self.subTest(raw=raw):
                with self.assertRaises(st.InvalidArgument):
                    st.parse_fps(raw)

    def test_format(self):
        self.assertEqual(st.parse_format("PNG"), "png")
        self.assertEqual(st.parse_format(".jpg"), "jpg")
        self.assertEqual(st.parse_format("jpeg"), "jpg")
        for raw in ("", "gif", "webp"):
            with self.subTest(raw=raw):
                with self.assertRaises(st.InvalidArgument):
                    st.parse_format(raw)


class PathTests(unittest.TestCase):
    def test_output_path(self):
        path = st.output_path(Path("out"), "sub01", "png")
        self.assertEqual(path.name, "sub01.png")

    def test_output_path_sanitizes_name(self):
        self.assertEqual(st.output_path(Path("out"), "a/b:c", "png").name, "a_b_c.png")
        self.assertEqual(st.output_path(Path("out"), "  ", "png").name, "sub.png")

    def test_clip_template(self):
        self.assertTrue(st.clip_template(Path("out"), "sub01").endswith("sub01.clip.%(ext)s"))

    def test_normalize_url(self):
        self.assertEqual(st.normalize_url("BV1KwNvzqECx"), "https://www.bilibili.com/video/BV1KwNvzqECx")
        self.assertEqual(st.normalize_url("av123"), "https://www.bilibili.com/video/av123")
        self.assertEqual(st.normalize_url("www.bilibili.com/video/BV1"), "https://www.bilibili.com/video/BV1")
        self.assertEqual(st.normalize_url("https://vimeo.com/1"), "https://vimeo.com/1")

    def test_format_clock(self):
        self.assertEqual(st.format_clock(48), "0:48")
        self.assertEqual(st.format_clock(3723), "1:02:03")


class CommandTests(unittest.TestCase):
    def test_download_command(self):
        command = st.build_download_command("https://x/v", "0:00-0:48", "tpl.%(ext)s")
        self.assertEqual(command[0], st.YTDLP)
        self.assertIn("--download-sections", command)
        self.assertEqual(command[command.index("--download-sections") + 1], "*0:00-0:48")
        self.assertIn("--force-keyframes-at-cuts", command)
        self.assertEqual(command[command.index("-f") + 1], "bv*[height<=1080]")
        self.assertEqual(command[command.index("-o") + 1], "tpl.%(ext)s")
        self.assertEqual(command[-1], "https://x/v")
        self.assertTrue(all(isinstance(part, str) for part in command))

    def test_probe_command(self):
        command = st.build_probe_command(Path("c.mp4"))
        self.assertEqual(command[0], st.FFPROBE)
        self.assertIn("stream=width,height", command)
        self.assertEqual(command[-1], str(Path("c.mp4")))

    def test_tile_command(self):
        command = st.build_tile_command(
            Path("c.mp4"), Path("o.png"), st.parse_band("0.81:0.13"), st.parse_fps("1/2"), st.parse_tile("2x12"), "png"
        )
        self.assertEqual(command[0], st.FFMPEG)
        self.assertIn("-y", command)
        self.assertEqual(command[command.index("-vf") + 1], "crop=iw:ih*0.13:0:ih*0.81,fps=1/2,tile=2x12")
        self.assertEqual(command[command.index("-frames:v") + 1], "1")
        self.assertNotIn("-ss", command)
        self.assertEqual(command[-1], str(Path("o.png")))

    def test_tile_command_jpg_adds_quality(self):
        command = st.build_tile_command(
            Path("c.mp4"), Path("o.jpg"), st.parse_band("0.8:0.1"), st.parse_fps("1"), st.parse_tile("1x1"), "jpg"
        )
        self.assertEqual(command[command.index("-q:v") + 1], "2")

    def test_tile_filter_order(self):
        filt = st.tile_filter(st.parse_band("0.8:0.1"), st.parse_fps("1/2"), st.parse_tile("2x12"))
        self.assertEqual(filt, "crop=iw:ih*0.1:0:ih*0.8,fps=1/2,tile=2x12")


class SamplingTests(unittest.TestCase):
    def test_estimate_frames(self):
        self.assertEqual(st.estimate_frames(st.parse_window("0:00-0:48"), st.parse_fps("1/2")), 24)

    def test_frame_times_are_absolute_and_bounded(self):
        window = st.parse_window("1:00-1:04")
        times = st.frame_times_s(window, st.parse_fps("1/2"), st.parse_tile("2x12"))
        self.assertEqual(times[0], 60.0)
        self.assertEqual(times[1], 62.0)
        self.assertLessEqual(times[-1], 64.0)

    def test_frame_times_stop_at_window_end(self):
        times = st.frame_times_s(st.parse_window("0:00-0:02"), st.parse_fps("1/2"), st.parse_tile("2x12"))
        self.assertEqual(times, [0.0, 2.0])


class HelperTests(unittest.TestCase):
    def test_parse_dimensions(self):
        self.assertEqual(st.parse_dimensions('{"streams":[{"width":852,"height":480}]}'), (852, 480))

    def test_parse_dimensions_rejects_empty(self):
        for payload in ("{}", '{"streams":[]}', '{"streams":[{"width":0,"height":0}]}'):
            with self.subTest(payload=payload):
                with self.assertRaises(st.ProbeFailed):
                    st.parse_dimensions(payload)

    def test_parse_dimensions_rejects_garbage(self):
        with self.assertRaises(st.ProbeFailed):
            st.parse_dimensions("not json")

    def test_ensure_product_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(st.MissingOutput):
                st.ensure_product(Path(temp) / "nope.png", "拼图文件")

    def test_ensure_product_empty(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "empty.png"
            path.write_bytes(b"")
            with self.assertRaises(st.MissingOutput):
                st.ensure_product(path, "拼图文件")

    def test_ensure_product_ok(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ok.png"
            path.write_bytes(b"12345")
            self.assertEqual(st.ensure_product(path, "拼图文件"), 5)

    def test_stderr_summary(self):
        self.assertEqual(st.stderr_summary(completed([], stderr="a\n\nb\n")), "a | b")
        self.assertEqual(st.stderr_summary(completed([])), "无 stderr 输出")

    def test_find_clip_picks_largest(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "sub.clip.mp4").write_bytes(b"1")
            (Path(temp) / "sub.clip.mkv").write_bytes(b"12345")
            (Path(temp) / "other.mp4").write_bytes(b"123456789")
            self.assertEqual(st.find_clip(Path(temp), "sub").name, "sub.clip.mkv")

    def test_find_clip_none(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(st.find_clip(Path(temp), "sub"))


class MakeTilesTests(unittest.TestCase):
    def run_ok(self, **kwargs):
        runner = kwargs.pop("runner", None) or FakeRunner()
        with tempfile.TemporaryDirectory() as temp:
            result = st.make_tiles(
                "BV1KwNvzqECx",
                temp,
                kwargs.get("window", "0:00-0:48"),
                kwargs.get("band", "0.81:0.13"),
                kwargs.get("fps", "1/2"),
                kwargs.get("tile", "2x12"),
                kwargs.get("name", "sub01"),
                kwargs.get("keep_clip", False),
                kwargs.get("format", "png"),
                runner=runner,
            )
            self.assertTrue(result["ok"])
            self.assertEqual(result["width"], kwargs.get("expect_width", 852))
            self.assertEqual(result["height"], kwargs.get("expect_height", 480))
            self.assertEqual(result["window"], "0:00-0:48")
            self.assertEqual(result["window_seconds"], {"start": 0.0, "end": 48.0, "duration": 48.0})
            self.assertEqual(result["fps"], "1/2")
            self.assertEqual(result["tile"], "2x12")
            self.assertEqual(result["band"]["crop"], "crop=iw:ih*0.13:0:ih*0.81")
            self.assertEqual(Path(result["path"]).name, f"sub01.{kwargs.get('format', 'png')}")
            self.assertTrue(Path(result["path"]).is_file())
            self.assertGreater(result["bytes"], 0)
            self.assertEqual(result["clip"]["kept"], bool(kwargs.get("keep_clip")))
            self.assertEqual(result["clip"]["removed"], not kwargs.get("keep_clip"))
            if kwargs.get("keep_clip"):
                self.assertTrue(Path(result["clip"]["path"]).is_file())
            self.assertFalse(result["sampling"]["per_sentence"])
            self.assertEqual(result["sampling"]["mode"], "frame_sampling")
            self.assertEqual(result["sampling"]["estimated_frames"], 24)
            self.assertEqual(result["sampling"]["cells"], 24)
            return result, runner

    def test_success_png(self):
        self.run_ok()

    def test_band_pixels_use_actual_resolution(self):
        result, _ = self.run_ok()
        self.assertEqual(result["band"]["top_px"], 389)
        self.assertEqual(result["band"]["height_px"], 62)
        result, _ = self.run_ok(runner=FakeRunner(width=1920, height=1080), expect_width=1920, expect_height=1080)
        self.assertEqual(result["band"]["top_px"], 875)
        self.assertEqual(result["band"]["height_px"], 140)

    def test_success_jpg_and_keep_clip(self):
        result, _ = self.run_ok(format="jpg", keep_clip=True)
        self.assertEqual(result["format"], "jpg")
        self.assertTrue(result["clip"]["kept"])
        self.assertFalse(result["clip"]["removed"])

    def test_output_dir_is_created(self):
        runner = FakeRunner()
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "nested" / "dir"
            result = st.make_tiles("https://x/v", target, "0:00-0:10", "0.8:0.1", "1/2", "2x12", "s", False, "png", runner=runner)
            self.assertTrue(result["ok"])
            self.assertTrue(target.is_dir())

    def test_non_1080p_warning(self):
        result, _ = self.run_ok(runner=FakeRunner(width=1920, height=1080), expect_width=1920, expect_height=1080)
        self.assertFalse(any("并非 1080p" in item for item in result["warnings"]))
        result, _ = self.run_ok()
        self.assertTrue(any("并非 1080p" in item for item in result["warnings"]))

    def test_ytdlp_failure_carries_stderr(self):
        runner = FakeRunner(fail={"yt-dlp": "ERROR: video unavailable\nsecond line"})
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(st.DownloadFailed) as ctx:
                st.make_tiles("https://x/v", temp, "0:00-0:10", "0.8:0.1", "1/2", "2x12", "s", False, "png", runner=runner)
        self.assertIn("video unavailable", str(ctx.exception))

    def test_ffprobe_failure(self):
        runner = FakeRunner(fail={"ffprobe": "Invalid data found"})
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(st.ProbeFailed) as ctx:
                st.make_tiles("https://x/v", temp, "0:00-0:10", "0.8:0.1", "1/2", "2x12", "s", False, "png", runner=runner)
        self.assertIn("Invalid data found", str(ctx.exception))

    def test_ffmpeg_failure_mentions_png_hint(self):
        runner = FakeRunner(fail={"ffmpeg": "[mjpeg] Non full-range YUV is non-standard"})
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(st.TileFailed) as ctx:
                st.make_tiles("https://x/v", temp, "0:00-0:10", "0.8:0.1", "1/2", "2x12", "s", False, "jpg", runner=runner)
        message = str(ctx.exception)
        self.assertIn("Non full-range YUV", message)
        self.assertIn("--format png", message)

    def test_ffmpeg_png_failure_has_no_jpeg_hint(self):
        runner = FakeRunner(fail={"ffmpeg": "boom"})
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(st.TileFailed) as ctx:
                st.make_tiles("https://x/v", temp, "0:00-0:10", "0.8:0.1", "1/2", "2x12", "s", False, "png", runner=runner)
        self.assertNotIn("--format png", str(ctx.exception))

    def test_silent_missing_output_is_an_error(self):
        runner = FakeRunner(no_output=True)
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(st.MissingOutput):
                st.make_tiles("https://x/v", temp, "0:00-0:10", "0.8:0.1", "1/2", "2x12", "s", False, "png", runner=runner)

    def test_missing_clip_after_download(self):
        class EmptyRunner(FakeRunner):
            def __call__(self, command):
                command = list(command)
                self.calls.append(command)
                if Path(command[0]).name == "yt-dlp":
                    return completed(command)
                return super().__call__(command)

        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(st.MissingOutput):
                st.make_tiles("https://x/v", temp, "0:00-0:10", "0.8:0.1", "1/2", "2x12", "s", False, "png", runner=EmptyRunner())

    def test_invalid_argument_short_circuits_before_commands(self):
        runner = FakeRunner()
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(st.InvalidArgument):
                st.make_tiles("https://x/v", temp, "0:48-0:00", "0.8:0.1", "1/2", "2x12", "s", False, "png", runner=runner)
        self.assertEqual(runner.calls, [])

    def test_temp_dir_is_cleaned_up(self):
        runner = FakeRunner()
        with tempfile.TemporaryDirectory() as temp:
            st.make_tiles("https://x/v", temp, "0:00-0:10", "0.8:0.1", "1/2", "2x12", "s", False, "png", runner=runner)
            leftovers = [path for path in Path(temp).iterdir() if path.is_dir()]
            self.assertEqual(leftovers, [])


class CliTests(unittest.TestCase):
    def parse(self, argv):
        return st.build_parser().parse_args(argv)

    def test_defaults(self):
        args = self.parse(["BV1KwNvzqECx", "out", "--window", "0:00-0:48"])
        self.assertEqual(args.band, "0.81:0.13")
        self.assertEqual(args.fps, "1/2")
        self.assertEqual(args.tile, "2x12")
        self.assertEqual(args.name, "sub")
        self.assertEqual(args.format, "png")
        self.assertFalse(args.keep_clip)

    def test_full_contract(self):
        args = self.parse(
            ["https://x/v", "out", "--window", "0:00-0:48", "--band", "0.81:0.13", "--fps", "1/2", "--tile", "2x12", "--name", "sub01", "--keep-clip", "--format", "png"]
        )
        self.assertEqual(args.url, "https://x/v")
        self.assertEqual(args.output_dir, "out")
        self.assertTrue(args.keep_clip)

    def test_window_is_required(self):
        with self.assertRaises(SystemExit):
            self.parse(["BV1KwNvzqECx", "out"])

    def test_main_success_prints_json(self):
        runner = FakeRunner()
        with tempfile.TemporaryDirectory() as temp:
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = st.main(["BV1KwNvzqECx", temp, "--window", "0:00-0:48"], runner=runner)
            self.assertEqual(code, 0)
            payload = json.loads(buffer.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["width"], 852)

    def test_main_error_prints_json_and_nonzero(self):
        runner = FakeRunner(fail={"ffmpeg": "boom"})
        with tempfile.TemporaryDirectory() as temp:
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = st.main(["BV1KwNvzqECx", temp, "--window", "0:00-0:48"], runner=runner)
            self.assertEqual(code, 1)
            payload = json.loads(buffer.getvalue())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error_code"], "tile_failed")
            self.assertIn("boom", payload["error"])

    def test_main_invalid_argument_exit_code(self):
        with tempfile.TemporaryDirectory() as temp:
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = st.main(["BV1KwNvzqECx", temp, "--window", "0:48-0:00", "--band", "2:0.5"], runner=FakeRunner())
            self.assertEqual(code, 2)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["error_code"], "invalid_argument")

    def test_main_missing_output_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = st.main(["BV1KwNvzqECx", temp, "--window", "0:00-0:48"], runner=FakeRunner(no_output=True))
            self.assertEqual(code, 1)
            payload = json.loads(buffer.getvalue())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error_code"], "missing_output")


if __name__ == "__main__":
    unittest.main()
