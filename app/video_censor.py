"""Experimental offline regional censorship. Never modifies an input video.

Produces independently encoded, video-only replacement clips with a frame/PTS
manifest. These are NOT ready for direct compressed-stream splicing into Plex.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

CLASSES = (
    "FEMALE_BREAST_EXPOSED", "FEMALE_GENITALIA_EXPOSED",
    "MALE_GENITALIA_EXPOSED", "BUTTOCKS_EXPOSED", "ANUS_EXPOSED",
)
SCHEMA = 2
ALL_CLASSES = CLASSES + ("MALE_BREAST_EXPOSED",)
CREATE_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class Options:
    resolution: int = 320
    model_path: str = ""
    threshold: float = .30
    stride: int = 1
    hold_frames: int = 3
    margin: float = .20
    style: str = "blur"
    classes: tuple[str, ...] = CLASSES
    tiles: bool = False
    tracking: str = "hold"
    track_frames: int = 18
    device: str = "cpu"
    encoder: str = "cpu"
    batch_size: int = 1
    fast_postprocess: bool = False
    decoder: str = "cpu"
    fast_preprocess: bool = False
    render_mode: str = "sequential"
    low_light: bool = False
    rotated_detection: bool = False
    clip_gap_seconds: float = 0.
    detector_backend: str = "nudenet"

    def __post_init__(self):
        if self.detector_backend not in ("nudenet", "nevermore", "felldude"):
            raise ValueError("Unknown detection backend")
        if self.detector_backend == "felldude":
            if self.resolution not in (320, 640) or not self.model_path or self.batch_size != 1 or self.device == "tensorrt" or self.fast_preprocess or self.fast_postprocess:
                raise ValueError("Felldude requires local weights, resolution 320 or 640, batch 1, CPU/CUDA; omit NudeNet fast flags")
        elif self.detector_backend == "nevermore":
            if self.resolution not in (512,640,1024) or not self.model_path or self.batch_size != 1 or self.device == "tensorrt" or self.fast_preprocess or self.fast_postprocess:
                raise ValueError("Nevermore requires local 512/640/1024 ONNX weights, batch 1, CPU/CUDA; omit NudeNet fast flags")
        elif self.resolution not in (320, 640) or (self.resolution == 640 and not self.model_path):
            raise ValueError("640 requires a local 640m ONNX model; use bundled 320 otherwise")
        if not 0 < self.threshold <= 1 or not 1 <= self.stride <= 6:
            raise ValueError("Invalid confidence or sampling stride (1–6)")
        if not 0 <= self.hold_frames <= 30 or not 0 <= self.margin <= 1:
            raise ValueError("Invalid temporal or spatial padding")
        if self.style not in ("blur", "soft-blur", "pixelate", "black") or not self.classes or not set(self.classes) <= set(ALL_CLASSES):
            raise ValueError("Invalid censor style or selected classes")
        if self.tracking not in ("hold", "flow") or not 1 <= self.track_frames <= 60:
            raise ValueError("Invalid tracking mode or maximum tracking frames")
        if self.device not in ("cpu", "cuda", "tensorrt") or self.encoder not in ("cpu", "nvenc"):
            raise ValueError("Invalid inference device or encoder")
        if self.device == "tensorrt" and not self.model_path:
            raise ValueError("TensorRT requires an explicit ONNX model path")
        if self.fast_preprocess and not self.fast_postprocess:
            raise ValueError("Fast preprocessing requires --fast-postprocess")
        if not 0 <= self.clip_gap_seconds <= 5:
            raise ValueError("Clip merge gap must be between 0 and 5 seconds")
        if self.render_mode not in ("sequential", "seek"):
            raise ValueError("Invalid render mode")
        if self.decoder not in ("cpu", "nvdec"):
            raise ValueError("Invalid video decoder")
        if not 1 <= self.batch_size <= 8 or (self.batch_size > 1 and not self.tiles):
            raise ValueError("Batch size must be 1–8; batching requires tiled detection")


def _run(cmd):
    return subprocess.check_output(cmd, stderr=subprocess.PIPE, creationflags=CREATE_FLAGS)


def probe(source: Path, ffprobe="ffprobe"):
    # Frame timestamps are essential: average FPS alone is not enough for
    # safe substitution on variable-frame-rate video.
    data = json.loads(_run([ffprobe, "-v", "error", "-select_streams", "v:0",
        "-show_streams", "-show_frames", "-show_entries",
        "stream=width,height,avg_frame_rate,time_base,pix_fmt,color_transfer:stream_side_data=rotation:"
        "frame=best_effort_timestamp,key_frame", "-of", "json", str(source)]))
    stream = data["streams"][0]
    width, height = stream["width"], stream["height"]
    if width % 2 or height % 2 or stream.get("pix_fmt") not in ("yuv420p", "yuvj420p"):
        raise ValueError("Initial renderer supports even-sized 8-bit 4:2:0 video only")
    if stream.get("color_transfer") in ("smpte2084", "arib-std-b67") or any(
        s.get("rotation", 0) for s in stream.get("side_data_list", [])
    ):
        raise ValueError("HDR and rotated sources are not supported in this prototype")
    fps = Fraction(stream["avg_frame_rate"])
    time_base = Fraction(stream["time_base"])
    if fps <= 0 or fps > 120:
        raise ValueError("Invalid or unsupported frame rate")
    frames = data["frames"]
    pts = [int(f["best_effort_timestamp"]) for f in frames]
    if not pts:
        raise ValueError("Video has no timestamped frames")
    # Permit rounding to the nearest container tick, not actual VFR.
    tolerance = max(float(time_base) * 1.01, .0001)
    if any(b <= a for a, b in zip(pts, pts[1:])) or any(
        abs(float((p - pts[0]) * time_base - Fraction(i, 1) / fps)) > tolerance
        for i, p in enumerate(pts)
    ):
        raise ValueError("Variable/discontinuous frame timestamps are not supported")
    return {"width": width, "height": height, "fps": str(fps),
            "time_base": str(time_base), "first_pts": pts[0],
            "frame_count": len(pts), "keyframes": [i for i, f in enumerate(frames) if f.get("key_frame") == 1]}, pts


def _stat(source):
    s = source.stat()
    return {"size": s.st_size, "mtime_ns": s.st_mtime_ns, "ctime_ns": s.st_ctime_ns,
            "inode": s.st_ino, "device": s.st_dev}


def digest_file(path, cancelled=lambda: False):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            if cancelled():
                raise InterruptedError("Video processing cancelled")
            h.update(block)
    return h.hexdigest()


def _check(cancelled):
    if cancelled():
        raise InterruptedError("Video processing cancelled")


def _stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@contextmanager
def decoded(source, width, height, ffmpeg="ffmpeg", decoder="cpu"):
    import numpy as np
    decode_args = ["-hwaccel", "cuda"] if decoder == "nvdec" else []
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen([ffmpeg, "-nostdin", "-v", "error", "-noautorotate", *decode_args, "-i", str(source),
            "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", f"scale={width}:{height}",
            "-fps_mode", "passthrough", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
            stdout=subprocess.PIPE, stderr=errors, creationflags=CREATE_FLAGS)
        def read():
            length = width * height * 3
            while True:
                buf = proc.stdout.read(length)
                if not buf:
                    break
                if len(buf) != length:
                    raise RuntimeError("Incomplete decoded frame")
                yield np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 3).copy()
            if proc.wait():
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors="replace")[-2000:])
        try:
            yield read()
        finally:
            _stop(proc)
            proc.stdout.close()


def render_windows(ranges, max_gap):
    """Coalesce nearby clip ranges for decoding, not for censorship."""
    result=[]
    for start,end in ranges:
        if result and start-result[-1][1]<=max_gap:
            result[-1]=(result[-1][0],end)
        else:
            result.append((start,end))
    return result


@contextmanager
def decoded_window(source, info, pts, start, end, ffmpeg="ffmpeg", decoder="cpu"):
    """Seek close to a window and verify every emitted frame's original PTS."""
    import numpy as np
    tb=Fraction(info["time_base"])
    period=1/Fraction(info["fps"])
    # Trim halfway between frames, preventing rounding at an exact PTS
    # from shifting the mask by one frame. Decode enough seek pre-roll.
    first=pts[start]*tb
    trim=(pts[start-1]*tb+first)/2 if start else first-period/2
    seek=first-1
    seek_args=["-seek_timestamp","1","-ss",f"{float(seek):.9f}"] if seek>0 and start else []
    decode_args=["-hwaccel","cuda"] if decoder=="nvdec" else []
    width,height=info["width"],info["height"]
    command=[ffmpeg,"-nostdin","-hide_banner","-nostats","-v","info","-copyts","-noautorotate",
             *decode_args,*seek_args,"-i",str(source),"-map","0:v:0","-an","-sn","-dn",
             "-vf",f"trim=start={float(trim):.9f},showinfo=checksum=0,scale={width}:{height}",
             "-frames:v",str(end-start),"-fps_mode","passthrough","-pix_fmt","bgr24","-f","rawvideo","-"]
    with tempfile.TemporaryFile() as errors:
        proc=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=errors,creationflags=CREATE_FLAGS)
        def read():
            length=width*height*3
            count=0
            while True:
                buf=proc.stdout.read(length)
                if not buf:
                    break
                if len(buf)!=length:
                    raise RuntimeError("Incomplete seek-decoded frame")
                if count>=end-start:
                    raise RuntimeError("Seek decoded too many frames")
                yield np.frombuffer(buf,dtype=np.uint8).reshape(height,width,3).copy()
                count+=1
            code=proc.wait()
            errors.seek(0)
            log=errors.read().decode(errors="replace")
            if code:
                raise RuntimeError(log[-2000:])
            times=re.findall(r"showinfo[^\n]*?config in time_base:\s*(\d+/\d+)",log)
            stamps=[int(p) for p in re.findall(r"showinfo[^\n]*?\bn:\s*\d+\s+pts:\s*(-?\d+)",log)]
            if count!=end-start or len(stamps)!=count or len(set(times))!=1:
                raise RuntimeError(f"Seek timestamp verification failed: window {start}:{end}, frames={count}, timestamps={len(stamps)}")
            actual_tb=Fraction(times[0])
            tolerance=min(period/4,max(tb,actual_tb))
            if any(abs(a*actual_tb-b*tb)>tolerance for a,b in zip(stamps,pts[start:end])):
                raise RuntimeError(f"Seek timestamp mismatch: window {start}:{end}")
        try:
            yield read()
        finally:
            _stop(proc)
            proc.stdout.close()


@contextmanager
def render_frames(source, info, pts, ranges, ffmpeg, options):
    """Yield frame indices and images, with complete seek windows verified."""
    if options.render_mode=="sequential":
        with decoded(source,info["width"],info["height"],ffmpeg,options.decoder) as frames:
            yield enumerate(frames)
    else:
        windows=render_windows(ranges,round(2*float(Fraction(info["fps"]))))
        def read():
            for start,end in windows:
                with decoded_window(source,info,pts,start,end,ffmpeg,options.decoder) as frames:
                    for i,frame in enumerate(frames,start):
                        yield i,frame
        frames=read()
        try:
            yield frames
        finally:
            frames.close()


def normalize(detections, width, height, options):
    result = []
    for d in detections:
        label, score = d["class"], float(d["score"])
        if label not in options.classes or not math.isfinite(score) or score < options.threshold:
            continue
        x, y, w, h = map(float, d["box"])
        if not all(map(math.isfinite, (x, y, w, h))) or w <= 0 or h <= 0:
            continue
        m = options.margin
        box = (max(0., (x-w*m)/width), max(0., (y-h*m)/height),
               min(1., (x+w*(1+m))/width), min(1., (y+h*(1+m))/height))
        if box[2] > box[0] and box[3] > box[1]:
            result.append((label, box))
    return result


def overlap(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def build_masks(hits, total, options):
    """Conservative temporal tracking: hold nearby boxes and bridge matched
    moving regions across short detection gaps. No identity/optical-flow claim."""
    masks = {}
    pad = max(options.hold_frames, options.stride-1)
    previous = {}
    for i, boxes in sorted(hits.items()):
        for label, box in boxes:
            for j in range(max(0, i-pad), min(total, i+pad+1)):
                masks.setdefault(j, set()).add(box)
            for old_i, old_box in previous.get(label, []):
                if 0 < i-old_i <= 2*pad+options.stride and overlap(old_box, box):
                    for j in range(old_i, i+1):
                        masks.setdefault(j, set()).add(union(old_box, box))
        for label in {label for label, _ in boxes}:
            previous[label] = [(i, box) for name, box in boxes if name == label]
    return {i: sorted(boxes) for i, boxes in sorted(masks.items())}


def spans(masks):
    result = []
    for i in sorted(masks):
        if result and result[-1][1] == i:
            result[-1] = (result[-1][0], i+1)
        else:
            result.append((i, i+1))
    return result


def obscure(frame, boxes, style):
    import numpy as np
    height, width = frame.shape[:2]
    for x1, y1, x2, y2 in boxes:
        x1, y1 = math.floor(x1*width), math.floor(y1*height)
        x2, y2 = min(width, math.ceil(x2*width)), min(height, math.ceil(y2*height))
        roi = frame[y1:y2, x1:x2]
        if not roi.size:
            continue
        if style == "soft-blur":
            import cv2
            # Preserve full-strength masking of the detected rectangle.
            # Feather only OUTSIDE it so sensitive edges never fade to clear.
            pad = max(4, round(min(x2-x1,y2-y1)*.18))
            left, top = max(0,x1-pad), max(0,y1-pad)
            right, bottom = min(width,x2+pad), min(height,y2+pad)
            patch = frame[top:bottom,left:right]
            kernel = max(8., max(roi.shape[:2])/3)
            blurred = cv2.GaussianBlur(patch.copy(),(0,0),sigmaX=kernel,sigmaY=kernel)
            yy,xx = np.ogrid[top:bottom,left:right]
            dist = np.sqrt(np.maximum(np.maximum(x1-xx,xx-(x2-1)),0)**2 +
                           np.maximum(np.maximum(y1-yy,yy-(y2-1)),0)**2)
            alpha = np.clip(1-dist/pad,0,1).astype(np.float32)[...,None]
            patch[:] = np.rint(patch*(1-alpha)+blurred*alpha).astype(np.uint8)
        elif style == "black":
            roi[:] = 0
        elif style == "pixelate":
            # At most 5 x 5 color blocks, even at UHD resolution.
            for y in np.array_split(np.arange(roi.shape[0]), min(5, roi.shape[0])):
                for x in np.array_split(np.arange(roi.shape[1]), min(5, roi.shape[1])):
                    block = roi[y[0]:y[-1]+1, x[0]:x[-1]+1]
                    block[:] = block.mean(axis=(0, 1))
        else:
            # Strong regional blur; small regions become opaque average color.
            try:
                import cv2
            except ImportError:
                roi[:] = roi.mean(axis=(0, 1))
            else:
                sigma = max(8., max(roi.shape[:2]) / 3)
                roi[:] = cv2.GaussianBlur(roi.copy(), (0, 0), sigmaX=sigma, sigmaY=sigma)
    return frame


@contextmanager
def encoder(path, info, ffmpeg, mode="cpu"):
    codec = (["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "19", "-b:v", "0"]
             if mode == "nvenc" else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"])
    with tempfile.TemporaryFile() as errors:
        p = subprocess.Popen([ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "rawvideo",
            "-pix_fmt", "bgr24", "-s", f'{info["width"]}x{info["height"]}',
            "-r", info["fps"], "-i", "-", "-an", *codec, "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)],
            stdin=subprocess.PIPE, stderr=errors, creationflags=CREATE_FLAGS)
        try:
            yield p.stdin
            p.stdin.close()
            if p.wait():
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors="replace")[-2000:])
        finally:
            _stop(p)
            if not p.stdin.closed:
                p.stdin.close()


_DLL_DIRECTORY_HANDLES = []


def _windows_nvidia_paths(ort, include_tensorrt=False):
    """Keep vendor DLL search registrations alive for lazy cuDNN/TRT loads."""
    packages = Path(ort.__file__).resolve().parent.parent
    nvidia = packages / "nvidia"
    paths = {str(p.parent) for p in nvidia.rglob("*.dll")} if nvidia.is_dir() else set()
    if include_tensorrt:
        paths.update(str(p.parent) for p in packages.rglob("nvinfer_10.dll"))
    directories = sorted(paths)
    if directories:
        old_path = os.environ.get("PATH", "")
        existing = set(old_path.split(os.pathsep))
        new = [d for d in directories if d not in existing]
        if new:
            os.environ["PATH"] = os.pathsep.join(new + [old_path])
        for directory in directories:
            _DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(directory))
    if hasattr(ort,"preload_dlls"):
        ort.preload_dlls(directory="" if nvidia.is_dir() else None)


def _trt_options(options, input_name, ort):
    from importlib.metadata import version, PackageNotFoundError
    from subprocess import check_output
    shape = f"3x{options.resolution}x{options.resolution}"
    config = {"trt_fp16_enable": True,
              "trt_profile_min_shapes": f"{input_name}:1x{shape}",
              "trt_profile_opt_shapes": f"{input_name}:{options.batch_size}x{shape}",
              "trt_profile_max_shapes": f"{input_name}:{options.batch_size}x{shape}"}
    # Reuse serialized engines on the same model, runtime, GPU and batch
    # only. External TensorRT installations still work without caching.
    try:
        runtime=version("tensorrt-cu12-libs")
        gpu=check_output(["nvidia-smi","--query-gpu=uuid,driver_version",
                          "--format=csv,noheader"],creationflags=CREATE_FLAGS,timeout=5).decode().strip()
        if not gpu:
            return config
    except (PackageNotFoundError, OSError, subprocess.SubprocessError):
        return config
    model=Path(options.model_path).resolve()
    key=hashlib.sha256(json.dumps([digest_file(model),ort.__version__,runtime,gpu,config],
                                   sort_keys=True).encode()).hexdigest()[:24]
    folder=model.parent/".trt-engines"/key
    folder.mkdir(parents=True,exist_ok=True)
    config.update(trt_engine_cache_enable=True,trt_engine_cache_path=str(folder))
    return config


def _make_detector(options):
    if options.detector_backend == "felldude":
        from video_felldude import FelldudeDetector
        return FelldudeDetector(options.model_path, options.device, options.resolution, options.threshold)
    if options.detector_backend == "nevermore":
        if options.device == "cuda" and os.name == "nt":
            import onnxruntime as ort
            _windows_nvidia_paths(ort)
        from video_nevermore import NevermoreDetector
        return NevermoreDetector(options.model_path, options.device, options.resolution, options.threshold)
    import inspect
    import onnxruntime as ort
    from nudenet import NudeDetector
    desired = {"cpu":"CPUExecutionProvider", "cuda":"CUDAExecutionProvider",
               "tensorrt":"TensorrtExecutionProvider"}[options.device]
    gpu = options.device != "cpu"
    providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if gpu else [desired]
    if gpu:
        if os.name == "nt":
            _windows_nvidia_paths(ort, include_tensorrt=options.device=="tensorrt")
        available=ort.get_available_providers()
        if "CUDAExecutionProvider" not in available:
            raise RuntimeError("CUDA provider unavailable. Install onnxruntime-gpu and CUDA 12/cuDNN 9 runtimes.")
        if desired not in available:
            raise RuntimeError("TensorRT provider unavailable in this ONNX Runtime build")
    kwargs = {}
    if options.model_path:
        kwargs.update(model_path=options.model_path,inference_resolution=options.resolution)
    if "providers" in inspect.signature(NudeDetector).parameters:
        kwargs["providers"] = providers
    detector = NudeDetector(**kwargs)
    session = detector.onnx_session
    if options.batch_size > 1 and isinstance(session.get_inputs()[0].shape[0], int):
        raise RuntimeError("This ONNX model has a fixed batch dimension; use --batch-size 1")
    if options.device=="tensorrt":
        trt_config=_trt_options(options,detector.input_name,ort)
        session.set_providers([(desired,trt_config),*providers])
    elif session.get_providers()[0] != desired:
        session.set_providers(providers)
    if session.get_providers()[0] != desired:
        raise RuntimeError(f"Requested {desired}, but active providers are {session.get_providers()}")
    if hasattr(session,"disable_fallback"):
        session.disable_fallback()
    if gpu:
        # A real inference catches deferred CUDA/TRT library/session failures.
        import numpy as np
        blank=np.zeros((options.resolution,options.resolution,3),dtype=np.uint8)
        if options.device=="tensorrt" and options.batch_size>1:
            detector.detect_batch([blank]*options.batch_size,batch_size=options.batch_size)
        else:
            detector.detect(blank)
        if session.get_providers()[0] != desired:
            raise RuntimeError(f"{desired} inference unexpectedly fell back")
    if options.fast_postprocess:
        from video_inference import FastDetector
        detector = FastDetector(detector,fast_preprocess=options.fast_preprocess,min_confidence=options.threshold)
    return detector


def process_video(source, cache, options=Options(), *, detector=None, ffmpeg="ffmpeg",
                  ffprobe="ffprobe", progress=lambda phase, done, total: None,
                  cancelled=lambda: False):
    started = time.perf_counter()
    source, cache = Path(source).resolve(strict=True), Path(cache).resolve()
    if not source.is_file():
        raise ValueError("Select a video file")
    cache.mkdir(parents=True, exist_ok=True)
    initial = _stat(source)
    progress("hashing", 0, 0)
    source_hash = digest_file(source, cancelled)
    model_hash = digest_file(Path(options.model_path), cancelled) if options.model_path else ""
    # Include implementation options and model bytes/version in the cache key.
    if detector is None:
        from importlib.metadata import version
        model_id = ("felldude-adapter1-ultralytics-" + version("ultralytics") + ":" + model_hash if options.detector_backend == "felldude"
                    else "nevermore-v2-adapter1:" + model_hash if options.detector_backend == "nevermore"
                    else "nudenet-" + version("nudenet") + ":" + model_hash)
    else:
        # Injected detectors are for development/tests only. Don't reuse their cache.
        model_id = "injected:" + os.urandom(16).hex()
    key_options = asdict(options)
    # Keep pre-existing cache keys compatible when using the original path.
    if options.detector_backend == "nudenet":
        key_options.pop("detector_backend")
    if options.batch_size == 1:
        key_options.pop("batch_size")
    if not options.fast_postprocess:
        key_options.pop("fast_postprocess")
    if options.decoder == "cpu":
        key_options.pop("decoder")
    if not options.fast_preprocess:
        key_options.pop("fast_preprocess")
    if options.render_mode=="sequential":
        key_options.pop("render_mode")
    if not options.low_light:
        key_options.pop("low_light")
    if not options.rotated_detection:
        key_options.pop("rotated_detection")
    if not options.clip_gap_seconds:
        key_options.pop("clip_gap_seconds")
    if options.fast_postprocess and options.threshold<.25:
        key_options["low_confidence_postprocess_version"]=1
    key = hashlib.sha256(json.dumps([SCHEMA, source_hash, key_options, model_id], sort_keys=True).encode()).hexdigest()
    dest = cache / key
    manifest = dest / "manifest.json"
    if manifest.is_file():
        report = json.loads(manifest.read_text())
        if report.get("complete") and all(
            (dest / c["file"]).is_file() and digest_file(dest / c["file"], cancelled) == c["sha256"]
            for c in report["clips"]
        ) and _stat(source) == initial:
            progress("cached", 1, 1)
            return manifest
        raise RuntimeError("Existing cache entry is incomplete/corrupt; remove it before retrying")
    _check(cancelled)
    info, pts = probe(source, ffprobe)
    total = info["frame_count"]
    if _stat(source) != initial:
        raise RuntimeError("Source changed during analysis")
    if detector is None:
        progress("initializing:"+options.device,0,total)
        detector = _make_detector(options)
    session = getattr(detector,"onnx_session",None)
    active_providers = session.get_providers() if session is not None else ["injected-test"]
    progress("inference:" + active_providers[0],0,total)
    from video_motion import MotionMasks, detect_frame
    scan_size = 1920 if options.tiles else max(640,options.resolution)
    scale = min(1.,scan_size/max(info["width"],info["height"]))
    sw = max(2,round(info["width"]*scale))
    sh = max(2,round(info["height"]*scale))
    motion = MotionMasks(options.track_frames) if options.tracking == "flow" else None
    hits = {}
    count = 0
    detecting_started = time.perf_counter()
    scan_decode_wait = scan_detect = scan_tracking = 0.
    next_frame_started = time.perf_counter()
    with decoded(source, sw, sh, ffmpeg, options.decoder) as frames:
        for i, frame in enumerate(frames):
            scan_decode_wait += time.perf_counter()-next_frame_started
            _check(cancelled)
            count += 1
            boxes = []
            stage_started = time.perf_counter()
            if i % options.stride == 0:
                boxes = detect_frame(detector,frame,options,normalize,cancelled)
                if boxes:
                    hits[i] = boxes
            scan_detect += time.perf_counter()-stage_started
            stage_started = time.perf_counter()
            if motion is not None:
                motion.add(i,frame,boxes)
            scan_tracking += time.perf_counter()-stage_started
            if i % 30 == 0:
                progress("detecting", count, total)
            next_frame_started = time.perf_counter()
    if count != total:
        raise RuntimeError("Probe/decode frame count mismatch")
    stage_started = time.perf_counter()
    masks = motion.result() if motion is not None else build_masks(hits, total, options)
    scan_tracking += time.perf_counter()-stage_started
    detection_seconds = time.perf_counter() - detecting_started
    fps = Fraction(info["fps"])
    tb = Fraction(info["time_base"])
    clip_gap_frames=round(options.clip_gap_seconds*float(fps))
    ranges = render_windows(spans(masks),clip_gap_frames)
    clips = []
    progress("rendering", 0, total)
    rendering_started = time.perf_counter()
    render_decode_wait = 0.
    # Atomic publication: interrupted jobs never look complete.
    with tempfile.TemporaryDirectory(prefix=".video-job-", dir=cache) as tmp:
        stage = Path(tmp) / "entry"
        stage.mkdir()
        if ranges:
            from contextlib import ExitStack
            ranges_iter = iter(ranges)
            current = next(ranges_iter, None)
            count = 0
            next_frame_started = time.perf_counter()
            with render_frames(source,info,pts,ranges,ffmpeg,options) as frames, ExitStack() as clip_stack:
                for i, frame in frames:
                    render_decode_wait += time.perf_counter()-next_frame_started
                    _check(cancelled)
                    count += 1
                    if current:
                        start, end = current
                        if i == start:
                            filename = f"clip-{start:09d}.mp4"
                            writer = clip_stack.enter_context(encoder(stage / filename, info, ffmpeg, options.encoder))
                        if start <= i < end:
                            writer.write(obscure(frame, masks.get(i,[]), options.style).tobytes())
                        if i == end-1:
                            clip_stack.close()
                            actual = probe(stage / filename, ffprobe)[0]["frame_count"]
                            if actual != end-start:
                                raise RuntimeError("Replacement clip frame count mismatch")
                            clips.append({"file": filename, "sha256": digest_file(stage / filename, cancelled),
                                "start_frame": start, "end_frame_exclusive": end,
                                "start_pts": pts[start], "end_pts_exclusive": pts[end] if end < total else None,
                                "start_seconds": float((pts[start]-pts[0])*tb),
                                "duration_seconds": float(Fraction(end-start, 1)/fps)})
                            current = next(ranges_iter, None)
                    if i % 30 == 0:
                        progress("rendering", i+1, total)
                    next_frame_started = time.perf_counter()
            expected_count=(total if options.render_mode=="sequential" else
                            sum(b-a for a,b in render_windows(ranges,round(2*float(fps)))))
            if count != expected_count or current is not None:
                raise RuntimeError("Incomplete replacement render")
        _check(cancelled)
        if _stat(source) != initial or digest_file(source, cancelled) != source_hash:
            raise RuntimeError("Source changed during processing")
        rendering_seconds = time.perf_counter() - rendering_started
        report = {"schema": SCHEMA, "complete": True, "reviewed": False,
                  "source_sha256": source_hash, "source_stat": initial,
                  "model": model_id, "options": asdict(options), "video": info,
                  "detected_frames": len(hits), "masked_frames": len(masks), "masks": masks, "clips": clips,
                  "execution_providers": active_providers, "replacement_encoder": options.encoder,
                  "video_decoder": options.decoder, "render_mode": options.render_mode,
                  "clip_gap_frames": clip_gap_frames,
                  "render_decoded_frames": count if ranges else 0,
                  "scan_profile": {"decode_wait_seconds": round(scan_decode_wait,3),
                                   "detect_pipeline_seconds": round(scan_detect,3),
                                   "tracking_seconds": round(scan_tracking,3),
                                   "other_seconds": round(max(0.,detection_seconds-scan_decode_wait-scan_detect-scan_tracking),3),
                                   "render_decode_wait_seconds": round(render_decode_wait,3),
                                   **{k:round(v,3) for k,v in getattr(detector,"profile",{}).items()}},
                  "timings_seconds": {"detect_and_track": round(detection_seconds,3),
                                      "render_and_verify": round(rendering_seconds,3),
                                      "total_before_publish": round(time.perf_counter()-started,3)},
                  "scan_fps": round(total/max(detection_seconds,.001),2),
                  "splice_ready": False, "audio": "original unchanged; clips are video-only"}
        (stage / "manifest.json").write_text(json.dumps(report, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        _check(cancelled)
        if dest.exists():
            raise RuntimeError("Another job created this cache entry; retry")
        stage.rename(dest)
    progress("complete", total, total)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("--cache", required=True)
    parser.add_argument("--resolution", type=int, default=320)
    parser.add_argument("--detector", choices=["nudenet","nevermore","felldude"], default="nudenet")
    parser.add_argument("--model-path", default="")
    parser.add_argument("--threshold", type=float, default=.30)
    parser.add_argument("--stride", type=int, default=1)
    parser.add_argument("--style", choices=["blur","soft-blur","pixelate","black"], default="blur")
    parser.add_argument("--tiles", action="store_true", help="Scan full view and overlapping near-square crops")
    parser.add_argument("--tracking", choices=["hold","flow"], default="hold")
    parser.add_argument("--track-frames", type=int, default=18)
    parser.add_argument("--margin", type=float, default=.20)
    parser.add_argument("--device", choices=["cpu","cuda","tensorrt"], default="cpu")
    parser.add_argument("--encoder", choices=["cpu","nvenc"], default="cpu")
    parser.add_argument("--clip-gap-seconds", type=float, default=0., help="Merge nearby clips, keeping originally unmasked frames clear")
    parser.add_argument("--render-mode", choices=["sequential","seek"], default="sequential", help="Seek only to flagged windows with source timestamp verification")
    parser.add_argument("--decoder", choices=["cpu","nvdec"], default="cpu", help="Optional NVIDIA hardware decoding; frames returned to system memory")
    parser.add_argument("--batch-size", type=int, default=1, help="Batch overlapping crops on the model (requires --tiles)")
    parser.add_argument("--rotated-detection", action="store_true", help="Additional 90-degree rotated inference views for sideways poses")
    parser.add_argument("--low-light", action="store_true", help="Additional inference on exposure-enhanced frames for higher recall")
    parser.add_argument("--fast-preprocess", action="store_true", help="Accelerated BGR preprocessing (requires --fast-postprocess)")
    parser.add_argument("--fast-postprocess", action="store_true", help="Vectorize candidate filtering while preserving NudeNet NMS")
    args = parser.parse_args()
    options = Options(resolution=args.resolution, model_path=args.model_path,
                      threshold=args.threshold, stride=args.stride, style=args.style,
                      tiles=args.tiles, tracking=args.tracking, track_frames=args.track_frames,
                      margin=args.margin, device=args.device, encoder=args.encoder,
                      batch_size=args.batch_size, fast_postprocess=args.fast_postprocess, decoder=args.decoder,
                      fast_preprocess=args.fast_preprocess, render_mode=args.render_mode, low_light=args.low_light,
                      rotated_detection=args.rotated_detection, clip_gap_seconds=args.clip_gap_seconds,
                      detector_backend=args.detector)
    started = time.perf_counter()
    manifest = process_video(args.source, args.cache, options,
          progress=lambda phase, done, total: print(phase, done, total, flush=True))
    print(manifest)
    print(f"Elapsed: {time.perf_counter()-started:.2f}s")


if __name__ == "__main__":
    main()
