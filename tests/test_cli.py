"""CLI 子命令测试（通过 cli.main 直接调用，捕获 stdout/stderr）。"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import cli  # noqa: E402

ARCHIVE = str(ROOT / "data" / "heygo")
SOURCE_NAME = "CAM_20261215121850_0001_D.panorama.4K.mp4"


def run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    args = list(argv)
    if args and args[0] not in ("validate", "render"):
        args = ["--archive-root", ARCHIVE, *args]
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(args)
    return rc, out.getvalue(), err.getvalue()


class CliReadTests(unittest.TestCase):
    def test_days(self):
        rc, out, err = run_cli("days")
        self.assertEqual(rc, 0, err)
        self.assertIn("共 10 个雪日 / 132 趟", out)
        self.assertIn("2026-12-15", out)

    def test_days_json(self):
        rc, out, _ = run_cli("days", "--json")
        data = json.loads(out)
        self.assertEqual(len(data["days"]), 10)
        self.assertEqual(data["total_runs"], 132)

    def test_day(self):
        rc, out, _ = run_cli("day", "2026-12-15")
        self.assertEqual(rc, 0)
        self.assertIn("17 趟", out)
        self.assertIn("12:18:50", out)

    def test_day_missing_returns_2(self):
        rc, _, err = run_cli("day", "1999-01-01")
        self.assertEqual(rc, 2)
        self.assertIn("错误", err)

    def test_env_check(self):
        rc, out, _ = run_cli("env-check")
        self.assertEqual(rc, 0)
        self.assertIn("环境检查", out)
        self.assertIn("Heygo 归档", out)

    def test_timestamp_json(self):
        rc, out, _ = run_cli(
            "timestamp", "--source", SOURCE_NAME,
            "--anchor-video-s", "32", "--anchor-heygo-time", "2026-12-15T12:18:57+08:00", "--json",
        )
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["recording_start"], "2026-12-15T12:18:50+08:00")
        self.assertEqual(data["computed_clock_offset_s"], 25.0)

    def test_timestamp_anchor_requires_both(self):
        rc, _, err = run_cli("timestamp", "--source", SOURCE_NAME, "--anchor-video-s", "32")
        self.assertEqual(rc, 2)
        self.assertIn("anchor", err)


class CliPlanRenderTests(unittest.TestCase):
    def test_plan_and_validate(self):
        with tempfile.TemporaryDirectory() as td:
            mpath = str(Path(td) / "manifest.json")
            rc, out, err = run_cli(
                "plan", "2026-12-15", "--run-index", "7", "--source", SOURCE_NAME, "--out", mpath
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("2026-12-15-r07-s02", out)
            data = json.loads(Path(mpath).read_text(encoding="utf-8"))
            self.assertEqual(len(data["clips"]), 3)

            rc, out, _ = run_cli("validate", mpath)
            self.assertEqual(rc, 0)
            self.assertIn("校验通过", out)

    def test_plan_whole_run_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            mpath = str(Path(td) / "m.json")
            # 第 8 趟（IQ 111）未归档明细 → 整趟回退
            rc, out, err = run_cli(
                "plan", "2026-12-15", "--run-index", "8", "--source", SOURCE_NAME, "--out", mpath
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(Path(mpath).read_text(encoding="utf-8"))
            self.assertEqual(len(data["clips"]), 1)
            self.assertEqual(data["clips"][0]["clip_id"], "2026-12-15-r08-run")
            self.assertTrue(any("未归档" in w for w in data["warnings"]))

    def test_plan_diagnosis_mode(self):
        with tempfile.TemporaryDirectory() as td:
            mpath = str(Path(td) / "m.json")
            rc, out, err = run_cli(
                "plan", "2026-12-15", "--run-index", "7", "--mode", "diagnosis",
                "--source", SOURCE_NAME, "--out", mpath,
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(Path(mpath).read_text(encoding="utf-8"))
            self.assertEqual([c["segment_index"] for c in data["clips"]], [0, 1])

    def test_plan_with_clock_offset_and_duration(self):
        with tempfile.TemporaryDirectory() as td:
            mpath = str(Path(td) / "m.json")
            rc, _, err = run_cli(
                "plan", "2026-12-15", "--run-index", "7", "--source", SOURCE_NAME,
                "--clock-offset", "10", "--duration", "130", "--max-clips", "1", "--out", mpath,
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(Path(mpath).read_text(encoding="utf-8"))
            c = data["clips"][0]
            self.assertEqual(c["clip_start_s"], 95.0)
            self.assertEqual(c["clip_end_s"], 129.0)

    def test_validate_failure_returns_2(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text(json.dumps({"manifest_version": 1, "clips": []}), encoding="utf-8")
            rc, out, _ = run_cli("validate", str(p))
            self.assertEqual(rc, 2)
            self.assertIn("校验失败", out)

    def test_render_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            mpath = str(Path(td) / "manifest.json")
            rc, _, err = run_cli(
                "plan", "2026-12-15", "--run-index", "7", "--source", SOURCE_NAME,
                "--max-clips", "1", "--out", mpath,
            )
            self.assertEqual(rc, 0, err)
            out_mp4 = str(Path(td) / "out.mp4")
            rc, out, err = run_cli("render", mpath, "--out", out_mp4, "--dry-run")
            self.assertEqual(rc, 0, err)
            self.assertIn("dry-run", out)
            self.assertIn("subtitles=hud_00.ass", out)
            self.assertFalse(Path(out_mp4).exists())


if __name__ == "__main__":
    unittest.main()
