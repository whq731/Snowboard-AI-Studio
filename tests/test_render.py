"""渲染层单元测试（dry-run 与路径解析，不实际调用 ffmpeg）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import heygo_archive as ha  # noqa: E402
from snowboard_studio import manifest as mf  # noqa: E402
from snowboard_studio import render  # noqa: E402
from snowboard_studio import selector  # noqa: E402
from snowboard_studio.models import ManifestError, RenderError  # noqa: E402

ARCHIVE = ROOT / "data" / "heygo"
DATE = "2026-12-15"
SOURCE_NAME = "CAM_20261215121850_0001_D.panorama.4K.mp4"
CST = timezone(timedelta(hours=8))


def _manifest(max_clips: int = 4) -> dict:
    day = ha.load_day(ARCHIVE, DATE)
    run = ha.run_at_index(day, 7)
    detail = ha.load_run_detail(ARCHIVE, DATE, run["run_id"])
    return mf.build_manifest(
        date=DATE, run=run, run_index=7, detail=detail,
        source_path=SOURCE_NAME,
        recording_start=datetime(2026, 12, 15, 12, 18, 50, tzinfo=CST),
        criteria=selector.SelectionCriteria(max_clips=max_clips),
        source_duration_s=170.0,
    )


class ResolveSourceTests(unittest.TestCase):
    def test_absolute_path_returned_as_is(self):
        p = Path(Path.cwd().anchor) / "some" / "abs" / "video.mp4"
        self.assertEqual(render.resolve_source(str(p)), p)

    def test_source_root_wins(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "media"
            root.mkdir()
            (root / SOURCE_NAME).write_bytes(b"x")
            mdir = Path(td) / "manifests"
            mdir.mkdir()
            (mdir / SOURCE_NAME).write_bytes(b"y")
            got = render.resolve_source(
                SOURCE_NAME, manifest_path=mdir / "m.json", source_root=str(root)
            )
            self.assertEqual(got, root / SOURCE_NAME)

    def test_manifest_dir_then_fallback_dir(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td) / "manifests"
            mdir.mkdir()
            (mdir / SOURCE_NAME).write_bytes(b"y")
            got = render.resolve_source(SOURCE_NAME, manifest_path=mdir / "m.json")
            self.assertEqual(got.resolve(), (mdir / SOURCE_NAME).resolve())

            fdir = Path(td) / "footage"
            fdir.mkdir()
            (fdir / SOURCE_NAME).write_bytes(b"z")
            got = render.resolve_source(
                SOURCE_NAME, manifest_path=Path(td) / "elsewhere" / "m.json",
                fallback_path=str(fdir / SOURCE_NAME),
            )
            self.assertEqual(got.resolve(), (fdir / SOURCE_NAME).resolve())

    def test_missing_returns_first_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            got = render.resolve_source(SOURCE_NAME, source_root=td)
            self.assertEqual(got, Path(td) / SOURCE_NAME)


class RenderDryRunTests(unittest.TestCase):
    def test_dry_run_commands(self):
        m = _manifest(max_clips=2)
        res = render.render_manifest(m, "/tmp/out_never_written.mp4", dry_run=True)
        self.assertTrue(res.dry_run)
        self.assertEqual(res.clips, 2)
        self.assertEqual(len(res.commands), 3)  # 2 段裁剪 + 1 次 concat
        self.assertAlmostEqual(res.duration_s, 34.0 + 35.0, places=2)
        cut0 = res.commands[0]
        self.assertIn("subtitles=hud_00.ass", cut0)
        self.assertIn("-ss", cut0)
        concat = res.commands[-1]
        self.assertIn("concat", concat)
        self.assertEqual(concat[-1], str(Path("/tmp/out_never_written.mp4").resolve()))
        self.assertFalse(Path("/tmp/out_never_written.mp4").exists())

    def test_dry_run_without_hud(self):
        m = _manifest(max_clips=1)
        res = render.render_manifest(m, "/tmp/x.mp4", dry_run=True, hud_enabled=False)
        self.assertNotIn("-vf", res.commands[0])
        self.assertTrue(any("HUD 已禁用" in w for w in res.warnings))
        self.assertIn("+faststart", res.commands[0])

    def test_invalid_manifest_raises(self):
        with self.assertRaises(ManifestError):
            render.render_manifest({"manifest_version": 1, "clips": []}, "/tmp/x.mp4", dry_run=True)

    def test_missing_ffmpeg_raises_without_dry_run(self):
        m = _manifest(max_clips=1)
        with self.assertRaises(RenderError):
            render.render_manifest(m, "/tmp/x.mp4", ffmpeg="definitely-not-ffmpeg-xyz")

    def test_missing_source_raises_without_dry_run(self):
        m = _manifest(max_clips=1)
        import shutil

        ff = shutil.which("ffmpeg")
        if not ff:
            self.skipTest("ffmpeg 不在 PATH")
        with self.assertRaises(RenderError):
            render.render_manifest(m, "/tmp/x.mp4", ffmpeg=ff, source_root="/no/such/dir")


if __name__ == "__main__":
    unittest.main()
