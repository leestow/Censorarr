import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from fastapi import FastAPI, HTTPException, Header
from fastapi.testclient import TestClient
import video_censor_web


class WebReviewTests(unittest.TestCase):
    def test_preview_current_job_and_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"source.mp4"
            source.write_bytes(b"source")
            key="a"*64
            folder=root/"video-cache"/key
            folder.mkdir(parents=True)
            manifest=folder/"manifest.json"
            manifest.write_text(json.dumps({"clips":[{"file":"clip-000000001.mp4"}],
                    "detected_frames":1,"masked_frames":1,"masks":{}}))
            def auth(x_token: str=Header(default="")):
                if x_token!="test":
                    raise HTTPException(401)
                return True
            def safe_path(raw):
                path=Path(raw).resolve()
                if path!=source:
                    raise HTTPException(403)
                return path
            app=FastAPI()
            core=SimpleNamespace(CONFIG=root/"config.json",STATIC=root,auth=auth)
            video_censor_web.install(app,core,safe_path)
            def mock_preview(source_arg,manifest_arg,output,**kw):
                self.assertEqual(source_arg,source)
                self.assertEqual(manifest_arg,manifest)
                output.write_bytes(b"preview")
            with patch.object(video_censor_web.video,"process_video",return_value=manifest), patch(
                 "video_censor_web.create_preview",side_effect=mock_preview), patch(
                 "video_censor_web.shutil.which",return_value="ffmpeg"), patch(
                 "video_censor_web.importlib.util.find_spec",return_value=True):
                with TestClient(app,headers={"x-token":"test"}) as client:
                    self.assertEqual(client.post("/api/video-censorship/preview").status_code,409)
                    self.assertEqual(client.post("/api/video-censorship/jobs",json={"path":str(source)}).status_code,200)
                    def wait_for(predicate):
                        for _ in range(100):
                            state=client.get("/api/video-censorship/status").json()
                            if predicate(state):
                                return state
                            time.sleep(.02)
                        self.fail("job did not complete")
                    wait_for(lambda s:s["status"]=="complete")
                    self.assertEqual(client.post("/api/video-censorship/preview").status_code,200)
                    state=wait_for(lambda s:s.get("preview_file"))
                    url=f'/api/video-censorship/preview/{key}/{state["preview_file"]}'
                    self.assertEqual(client.get(url).content,b"preview")
                    self.assertEqual(client.get(url,headers={"x-token":""}).status_code,401)
                    self.assertEqual(client.get(url.replace(key,"b"*64)).status_code,404)

if __name__=="__main__":
    unittest.main()
