"""Authenticated manual video jobs; isolated from the existing audio worker."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import threading
import uuid

from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from pydantic import BaseModel, Field

import video_censor as video
from video_preview import create_preview


class JobRequest(BaseModel):
    path: str
    style: str = "blur"
    threshold: float = Field(default=.30, gt=0, le=1)
    stride: int = Field(default=1, ge=1, le=6)
    classes: list[str] = Field(default_factory=lambda: list(video.CLASSES))
    resolution: int = 320
    tiles: bool = False
    tracking: str = "hold"
    device: str = "cpu"
    encoder: str = "cpu"


def install(app, core, safe_media_path):
    lock = threading.Lock()
    cancel = threading.Event()
    state = {"status": "idle"}
    cache = core.CONFIG.parent / "video-cache"
    current_source = None

    def dependencies():
        return {"nudenet": importlib.util.find_spec("nudenet") is not None,
                "ffmpeg": bool(shutil.which("ffmpeg")), "ffprobe": bool(shutil.which("ffprobe"))}

    @app.get("/video-censorship", response_class=HTMLResponse, include_in_schema=False)
    def page(_: bool = Depends(core.auth)):
        return HTMLResponse((core.STATIC / "video-censorship.html").read_text(encoding="utf-8"))

    @app.get("/api/video-censorship/status")
    def status(_: bool = Depends(core.auth)):
        with lock:
            return {**state, "dependencies": dependencies()}

    @app.post("/api/video-censorship/jobs")
    def start(body: JobRequest, _: bool = Depends(core.auth)):
        nonlocal current_source
        src = safe_media_path(body.path)
        if not src.is_file() or src.suffix.lower() not in (".mkv", ".mp4", ".mov", ".avi", ".webm", ".m4v"):
            raise HTTPException(400, "Select a video in a configured media library")
        if not all(dependencies().values()):
            raise HTTPException(503, "Install optional requirements-video.txt and FFmpeg/FFprobe first")
        try:
            model = core.CONFIG.parent / "models" / "640m.onnx"
            if body.resolution == 640 and not model.is_file():
                raise ValueError(f"Install the 640m model at {model} first")
            options = video.Options(style=body.style, threshold=body.threshold, stride=body.stride,
                                    classes=tuple(body.classes), resolution=body.resolution,
                                    model_path=str(model) if body.resolution==640 else "",
                                    tiles=body.tiles, tracking=body.tracking,
                                    device=body.device, encoder=body.encoder)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        with lock:
            if state["status"] in ("running", "previewing", "cancelling"):
                raise HTTPException(409, "A video job is already running")
            cancel.clear()
            current_source = src
            state.clear()
            state.update(status="running", job_id=uuid.uuid4().hex, source=src.name,
                         phase="starting", done=0, total=0)

        def progress(phase, done, total):
            with lock:
                state.update(phase=phase, done=done, total=total)

        def work():
            try:
                manifest = video.process_video(src, cache, options, progress=progress,
                                               cancelled=cancel.is_set)
                report = json.loads(manifest.read_text(encoding="utf-8"))
                with lock:
                    state.update(status="complete", phase="complete",
                                 cache_key=manifest.parent.name, clips=report["clips"],
                                 detected_frames=report["detected_frames"],
                                 masked_frames=report.get("masked_frames",len(report["masks"])),
                                 execution_providers=report.get("execution_providers",[]),
                                 reviewed=False, splice_ready=False)
            except InterruptedError:
                with lock:
                    state.update(status="cancelled", phase="cancelled")
            except Exception as exc:
                with lock:
                    state.update(status="error", phase="error", error=str(exc))
        threading.Thread(target=work, daemon=True, name="video-censor-job").start()
        return {"job_id": state["job_id"]}

    @app.post("/api/video-censorship/cancel")
    def stop(_: bool = Depends(core.auth)):
        with lock:
            if state["status"] in ("running","previewing"):
                state.update(status="cancelling")
                cancel.set()
            return {"status": state["status"]}

    @app.post("/api/video-censorship/preview")
    def start_preview(_: bool = Depends(core.auth)):
        with lock:
            if state["status"] != "complete" or not state.get("clips") or current_source is None:
                raise HTTPException(409, "A completed scan with replacement clips is required")
            if state.get("preview_file"):
                return {"status":"ready"}
            source=safe_media_path(str(current_source))
            key=state["cache_key"]
            if not re.fullmatch(r"[a-f0-9]{64}",key):
                raise HTTPException(404,"Invalid preview source")
            directory=cache/key
            manifest=directory/"manifest.json"
            if directory.resolve().parent!=cache.resolve() or manifest.resolve().parent!=directory.resolve():
                raise HTTPException(404,"Invalid preview source")
            filename=f'preview-{state["job_id"]}.mp4'
            cancel.clear()
            state.update(status="previewing",phase="starting_preview",done=0,total=0,preview_error=None)

        def progress(phase,done,total):
            with lock:
                state.update(phase=phase,done=done,total=total)

        def work():
            try:
                create_preview(source,manifest,directory/filename,progress=progress,cancelled=cancel.is_set)
                with lock:
                    state.update(status="complete",phase="preview_complete",preview_file=filename)
            except InterruptedError:
                with lock:
                    state.update(status="complete",phase="complete",preview_error="Preview cancelled")
            except Exception as exc:
                with lock:
                    state.update(status="complete",phase="complete",preview_error=str(exc))
        threading.Thread(target=work,daemon=True,name="video-preview-job").start()
        return {"status":"previewing"}

    @app.get("/api/video-censorship/preview/{key}/{filename}")
    def get_preview(key: str, filename: str, _: bool = Depends(core.auth)):
        if not re.fullmatch(r"[a-f0-9]{64}",key) or not re.fullmatch(r"preview-[a-f0-9]{32}\.mp4",filename):
            raise HTTPException(404,"Preview not found")
        with lock:
            if state.get("cache_key")!=key or state.get("preview_file")!=filename:
                raise HTTPException(404,"Preview not found")
            path=cache/key/filename
        if not path.is_file() or path.resolve().parent!=(cache/key).resolve() or (cache/key).resolve().parent!=cache.resolve():
            raise HTTPException(404,"Preview not found")
        return FileResponse(path,media_type="video/mp4",headers={"Cache-Control":"no-store"})

    @app.get("/api/video-censorship/clips/{key}/{filename}")
    def clip(key: str, filename: str, _: bool = Depends(core.auth)):
        if not re.fullmatch(r"[a-f0-9]{64}", key) or not re.fullmatch(r"clip-\d{9,}\.mp4", filename):
            raise HTTPException(404, "Clip not found")
        directory = cache / key
        try:
            data = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(404, "Clip not found")
        path = directory / filename
        if not data.get("complete") or not any(x["file"] == filename for x in data["clips"]) or not path.is_file():
            raise HTTPException(404, "Clip not found")
        if path.resolve().parent != directory.resolve() or directory.resolve().parent != cache.resolve():
            raise HTTPException(404, "Clip not found")
        return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "no-store"})
