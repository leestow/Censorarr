import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
import video_censor as video
from video_preview import create_preview
from video_repack import repack


class Detector:
    def __init__(self): self.i=-1
    def detect(self,frame):
        self.i+=1
        return [{"class":"FEMALE_BREAST_EXPOSED","score":.99,"box":[0,0,96,64]}] if self.i in (8,20) else []


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class PreviewTests(unittest.TestCase):
    def make(self,root,audio=False):
        src=root/"source.mp4"
        cmd=["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=96x64:rate=24000/1001:duration=2"]
        if audio:
            cmd+=["-f","lavfi","-i","sine=f=440:duration=2","-c:a","aac"]
        cmd+=["-c:v","libx264","-pix_fmt","yuv420p",str(src)]
        subprocess.run(cmd,check=True)
        original=src.read_bytes()
        m=video.process_video(src,root/"cache",video.Options(style="black",hold_frames=0),
                              detector=Detector())
        return src,m,original

    def test_replacements_and_audio(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src,m,original=self.make(root,audio=True)
            output=create_preview(src,m,root/"preview.mp4")
            source_info,_=video.probe(src)
            preview_info,_=video.probe(output)
            self.assertEqual(preview_info["frame_count"],source_info["frame_count"])
            self.assertEqual(preview_info["fps"],source_info["fps"])
            with video.decoded(output,96,64) as frames:
                decoded=list(frames)
            self.assertLess(decoded[8].mean(),4)
            self.assertLess(decoded[20].mean(),4)
            self.assertGreater(decoded[7].mean(),30)
            self.assertGreater(decoded[9].mean(),30)
            self.assertGreater(decoded[19].mean(),30)
            self.assertGreater(decoded[21].mean(),30)
            audio=json.loads(video._run(["ffprobe","-v","error","-select_streams","a:0",
                    "-show_entries","stream=codec_name","-of","json",str(output)]))
            self.assertEqual(audio["streams"][0]["codec_name"],"aac")
            self.assertEqual(src.read_bytes(),original)
            with self.assertRaisesRegex(ValueError,"existing files"):
                create_preview(src,m,output)

    def test_repack_merges_without_blurring_clean_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src,m,original=self.make(root)
            old=json.loads(m.read_text())
            self.assertEqual(len(old["clips"]),2)
            new_manifest=repack(src,m,root/"repack",gap_seconds=1)
            new=json.loads(new_manifest.read_text())
            self.assertEqual(new["masks"],old["masks"])
            self.assertEqual(len(new["clips"]),1)
            self.assertEqual(new["scan_profile"]["inference_calls"],0)
            output=create_preview(src,new_manifest,root/"repacked-preview.mp4")
            with video.decoded(output,96,64) as frames:
                result=list(frames)
            self.assertLess(result[8].mean(),4)
            self.assertGreater(result[14].mean(),30)
            self.assertLess(result[20].mean(),4)
            self.assertEqual(src.read_bytes(),original)

    def test_scan_merges_without_adding_masks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src,m,_=self.make(root)
            merged=video.process_video(src,root/"cache",video.Options(style="black",hold_frames=0,
                clip_gap_seconds=1,render_mode="seek"),detector=Detector())
            old=json.loads(m.read_text())
            new=json.loads(merged.read_text())
            self.assertEqual(old["masks"],new["masks"])
            self.assertEqual(len(new["clips"]),1)
            create_preview(src,merged,root/"merged-preview.mp4")

    def test_corrupt_clip_and_source_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src,m,_=self.make(root)
            data=json.loads(m.read_text())
            clip=m.parent/data["clips"][0]["file"]
            clip.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError,"checksum"):
                create_preview(src,m,root/"preview.mp4")
            self.assertFalse((root/"preview.mp4").exists())

    def test_silent_preview_and_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src,m,_=self.make(root)
            with self.assertRaises(InterruptedError):
                create_preview(src,m,root/"cancelled.mp4",cancelled=lambda:True)
            self.assertFalse((root/"cancelled.mp4").exists())
            output=create_preview(src,m,root/"preview.mp4")
            audio=json.loads(video._run(["ffprobe","-v","error","-select_streams","a:0",
                    "-show_entries","stream=codec_name","-of","json",str(output)]))
            self.assertEqual(audio["streams"],[])


if __name__=="__main__":
    unittest.main()
