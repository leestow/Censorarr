import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from video_censor import Options, build_masks, spans, process_video, probe, obscure

class FakeDetector:
    def __init__(self):
        self.i = -1
    def detect(self, frame):
        self.i += 1
        if 8 <= self.i <= 12 and self.i != 10:
            return [{"class": "FEMALE_BREAST_EXPOSED", "score": .9,
                     "box": [10+self.i, 12, 20, 18]}]
        return []

class VideoTests(unittest.TestCase):
    def test_temporal_tracking(self):
        opt = Options(hold_frames=1)
        masks = build_masks({4: [("a", (.1,.1,.4,.4))],
                             6: [("a", (.2,.1,.5,.4))]}, 10, opt)
        self.assertEqual(spans(masks), [(3, 8)])
        self.assertIn((.1,.1,.5,.4), masks[5])

    def test_region_only(self):
        import numpy as np
        f = np.full((20, 20, 3), 200, dtype=np.uint8)
        obscure(f, [(0.25,0.25,0.75,0.75)], "black")
        self.assertTrue((f[5:15, 5:15] == 0).all())
        self.assertTrue((f[:5] == 200).all())
        self.assertTrue((f[:, :5] == 200).all())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
    def test_sparse_render_and_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",
                "testsrc2=size=96x64:rate=10:duration=3","-c:v","libx264",
                "-pix_fmt","yuv420p",str(source)], check=True)
            original = source.read_bytes()
            manifest = process_video(source, tmp / "cache", Options(hold_frames=1, style="black"),
                                     detector=FakeDetector())
            data = json.loads(manifest.read_text())
            self.assertTrue(data["complete"])
            self.assertFalse(data["splice_ready"])
            self.assertEqual(data["detected_frames"], 4)
            self.assertEqual(data["video_decoder"], "cpu")
            self.assertGreaterEqual(data["scan_profile"]["decode_wait_seconds"],0)
            self.assertGreaterEqual(data["scan_profile"]["tracking_seconds"],0)
            self.assertEqual(len(data["clips"]), 1)
            clip = data["clips"][0]
            self.assertEqual((clip["start_frame"], clip["end_frame_exclusive"]), (7,14))
            self.assertEqual(probe(manifest.parent/clip["file"])[0]["frame_count"], 7)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(len(list(manifest.parent.glob("*.mp4"))), 1)
            with self.assertRaises(InterruptedError):
                process_video(source, tmp/"cancelled", detector=FakeDetector(), cancelled=lambda: True)
            self.assertFalse(list((tmp/"cancelled").glob("*/manifest.json")))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
    def test_clean_no_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",
                "testsrc2=size=96x64:rate=10:duration=0.5","-c:v","libx264",
                "-pix_fmt","yuv420p",str(source)], check=True)
            manifest = process_video(source, tmp / "cache", detector=FakeDetector())
            self.assertEqual(json.loads(manifest.read_text())["clips"], [])
            self.assertFalse(list(manifest.parent.glob("*.mp4")))


    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
    def test_cache_reuse_and_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "source.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",
                "testsrc2=size=96x64:rate=10:duration=2","-c:v","libx264",
                "-pix_fmt","yuv420p",str(source)], check=True)
            opts = Options(hold_frames=1, style="black")
            with patch("importlib.metadata.version", return_value="3.4.2"), patch(
                "video_censor._make_detector", side_effect=[FakeDetector(), AssertionError("cache should reuse")]):
                manifest = process_video(source, tmp / "cache", opts)
                self.assertEqual(process_video(source, tmp / "cache", opts), manifest)
                clip = json.loads(manifest.read_text())["clips"][0]
                (manifest.parent/clip["file"]).write_bytes(b"corrupt")
                with self.assertRaisesRegex(RuntimeError, "corrupt"):
                    process_video(source, tmp / "cache", opts)

if __name__ == "__main__":
    unittest.main()
