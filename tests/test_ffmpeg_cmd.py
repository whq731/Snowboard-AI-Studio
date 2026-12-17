"""ffmpeg 命令构建（纯函数）单元测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import ffmpeg_cmd  # noqa: E402


class CutCommandTests(unittest.TestCase):
    def test_cut_command_basic(self):
        cmd = ffmpeg_cmd.cut_command(
            "ffmpeg", r"D:\footage\CAM_20261215121850_0001_D.panorama.4K.mp4", 85.0, 119.0, "clip_00.mp4"
        )
        self.assertEqual(cmd[0], "ffmpeg")
        # -ss / -t 必须在 -i 之前（输入侧精确定位 + 限制读取时长）
        i_pos = cmd.index("-i")
        self.assertLess(cmd.index("-ss"), i_pos)
        self.assertLess(cmd.index("-t"), i_pos)
        self.assertEqual(cmd[cmd.index("-ss") + 1], "85.000")
        self.assertEqual(cmd[cmd.index("-t") + 1], "34.000")
        self.assertEqual(cmd[i_pos + 1], r"D:\footage\CAM_20261215121850_0001_D.panorama.4K.mp4")
        self.assertIn("0:v:0", cmd)
        self.assertIn("0:a?", cmd)
        self.assertNotIn("-vf", cmd)
        self.assertEqual(cmd[-1], "clip_00.mp4")
        self.assertIn("libx264", cmd)
        self.assertIn("+faststart", cmd)

    def test_cut_command_with_ass_uses_filename_only(self):
        cmd = ffmpeg_cmd.cut_command("ffmpeg", "/src/a.mp4", 0.0, 10.0, "c.mp4", ass_name="hud_00.ass")
        vf = cmd[cmd.index("-vf") + 1]
        self.assertEqual(vf, "subtitles=hud_00.ass")
        self.assertNotIn("/", vf)

    def test_cut_command_rejects_bad_range(self):
        with self.assertRaises(ValueError):
            ffmpeg_cmd.cut_command("ffmpeg", "a.mp4", 10.0, 10.0, "c.mp4")
        with self.assertRaises(ValueError):
            ffmpeg_cmd.cut_command("ffmpeg", "a.mp4", 20.0, 10.0, "c.mp4")


class ConcatCommandTests(unittest.TestCase):
    def test_concat_stream_copy(self):
        cmd = ffmpeg_cmd.concat_command("ffmpeg", "concat.txt", "out.mp4")
        self.assertIn("-f", cmd)
        self.assertEqual(cmd[cmd.index("-f") + 1], "concat")
        self.assertEqual(cmd[cmd.index("-safe") + 1], "0")
        self.assertIn("-c", cmd)
        self.assertEqual(cmd[cmd.index("-c") + 1], "copy")

    def test_concat_reencode(self):
        cmd = ffmpeg_cmd.concat_command("ffmpeg", "concat.txt", "out.mp4", reencode=True)
        self.assertIn("libx264", cmd)
        self.assertNotIn("copy", cmd)

    def test_concat_list_quoting(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            spaced = Path(td) / "temp dir" / "clip_00.mp4"
            quoted = Path(td) / "it's here" / "clip_01.mp4"
            text = ffmpeg_cmd.concat_list_content([spaced, quoted])
            lines = text.splitlines()
            self.assertEqual(lines[0], "ffconcat version 1.0")
            self.assertEqual(lines[1], f"file '{spaced.resolve().as_posix()}'")
            self.assertEqual(
                lines[2],
                "file '" + quoted.resolve().as_posix().replace("'", "'\\''") + "'",
            )
            self.assertTrue(text.endswith("\n"))

    def test_write_concat_list(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            p = ffmpeg_cmd.write_concat_list([Path(td) / "a.mp4", Path(td) / "b.mp4"], Path(td) / "concat.txt")
            content = p.read_text(encoding="utf-8")
            self.assertEqual(content.count("file '"), 2)

    def test_parse_duration_from_stderr(self):
        sample = (
            "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.mp4':\n"
            "  Duration: 00:02:50.02, start: 0.000000, bitrate: 6123 kb/s\n"
        )
        self.assertEqual(ffmpeg_cmd.parse_duration_from_ffmpeg_stderr(sample), 170.02)
        self.assertIsNone(ffmpeg_cmd.parse_duration_from_ffmpeg_stderr("no duration here"))
        self.assertEqual(ffmpeg_cmd.parse_duration_from_ffmpeg_stderr("Duration: 01:00:00.00, x"), 3600.0)


class BinaryProbeTests(unittest.TestCase):
    def test_find_binary(self):
        self.assertIsNone(ffmpeg_cmd.find_binary("definitely-not-a-real-binary-xyz"))
        self.assertIsNotNone(ffmpeg_cmd.find_binary("python3") or ffmpeg_cmd.find_binary("python"))

    def test_probe_missing_file_returns_none(self):
        # 对不存在的文件探测应优雅返回 None，而不是抛异常（有 ffmpeg 时）
        if not ffmpeg_cmd.find_binary("ffmpeg"):
            self.skipTest("ffmpeg 不在 PATH")
        self.assertIsNone(ffmpeg_cmd.probe_duration("/no/such/file.mp4"))


if __name__ == "__main__":
    unittest.main()
