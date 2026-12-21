# Experimental offline video censorship

This feature is opt-in and isolated from Censorarr's normal profanity workflow. It
scans individual movies or episodes, records tracked regional masks, and saves
only independently rendered replacement clips. It does not replace or modify the
source file, audio tracks, Plex server configuration or existing audio reports.

## Install and run

Use this feature branch, not the stable release. Install the optional dependency
into the same Python environment that runs Censorarr:

    python -m pip install -r requirements-video.txt

FFmpeg 6+ with libx264 and FFprobe must be on PATH. For Docker, install the optional
requirements in a custom image derived from this checkout (copy the file and run
pip during build), or install in the running container for a disposable test only.
A rebuild is needed to persist container-only dependency changes. Restart Censorarr,
open **Video Censorship** from the sidebar, paste a configured media file's path,
select options, and start the job. Only one manual video job runs at a time. The CPU
NudeNet 320 model is embedded in the optional dependency. No network inference.

The standalone CLI can run on a separate computer with access to the same files:

    python app/video_censor.py /path/movie.mp4 --cache /path/video-cache

For a locally downloaded 640m ONNX model:

    python app/video_censor.py /path/movie.mp4 --cache /path/video-cache --resolution 640 --model-path /path/640m.onnx

Stage 2 adds optional 640m, tiles, optical-flow tracking and CUDA/NVENC switches (see below). The GPU worker protocol and automated Radarr/Sonarr queue integration remain unchanged.

## Cache contract

The app puts the cache next to its config file in video-cache/. Every completed
entry is a directory keyed by source SHA-256, detector version/model identity and
settings. A manifest records source timestamps, source fingerprint, selected
classes, frame masks and replacement clips. Clip timestamps are relative to the
first source video frame, with source PTS supplied separately. Frame intervals
are half-open. Each clip has an integrity checksum. An unchanged real-detector
job can reuse existing verified results. Failed/cancelled jobs do not publish a
completed manifest. A process crash may leave a hidden .video-job-* temp directory;
remove it after confirming no job is running.

Original audio is not duplicated. Replacement clips are H.264, 8-bit 4:2:0,
video-only, and are NOT compressed-stream-splice-ready. Manual preview is not a
review approval; manifests explicitly mark reviewed=false and splice_ready=false.

## Limitations and next steps

- Experimental CFR, even-resolution, 8-bit SDR only. VFR, HDR, rotated and other
  unsupported formats fail rather than silently shift timestamps.
- Model detection runs every frame by default at reduced resolution; spatial
  padding and conservative overlapping-box association bridge short gaps.
  The optional flow mode uses local optical flow, not persistent identity tracking.
  Brief flashes, occlusion and distant subjects can be missed. Sampling fewer frames is riskier.
- Review all content before family viewing. A zero-detection video is not a
  certification. Opaque cover is more conservative than blur.
- A scan plus flagged-clip render can take two decoding passes. SHA-256 reads
  the source twice to detect changes. Cancel is cooperative and may wait for an
  active decode, probe, hash or inference call to return.
- A later playback stage must align compressed GOP boundaries, match codec
  parameters and timestamps, preserve audio/subtitles, and validate random seek
  and playback on supported Plex clients. Do not use these previews as a
  playback replacement without that stage. Never silently fall back to
  uncensored source in a future filtered playback mode.

## Tests

    python -m unittest discover -s tests -p test_video_censor.py -v

Tests use synthetic FFmpeg test patterns and an injected detector; they validate
frame ranges, conservative tracking, clip rendering and cancellation, not AI
accuracy. For real detector testing, use local media you are permitted to process.

## Stage 2: tiled detection, motion tracking, and NVIDIA acceleration

Test the improved options from the CLI before using them for family viewing.
The existing basic command remains compatible, and old cache results remain intact.

For Windows in the existing test virtual environment (Python 3.10), install CUDA
12 / cuDNN 9 runtime wheels alongside the GPU ONNX Runtime. **Do not install both
onnxruntime and onnxruntime-gpu into the same environment.** The optional NudeNet
package metadata declares the CPU ONNX distribution; its import works with the
GPU replacement. Running a dependency resolver for NudeNet again may reinstall
the CPU distribution, so do the replacement last.

    .\.venv\Scripts\python.exe -m pip uninstall -y onnxruntime onnxruntime-gpu
    .\.venv\Scripts\python.exe -m pip install "onnxruntime-gpu[cuda,cudnn]==1.23.2"

A compatible NVIDIA driver and FFmpeg with h264_nvenc are required. See
https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html for
runtime prerequisites. On Windows the engine preloads the NVIDIA runtime DLLs
from site-packages, explicitly sets session providers (NudeNet 3.4.2 ignores its
providers argument internally), disables provider failure fallback and runs a
warm-up inference. A CUDA-requested job fails if CUDA is not the active primary
provider. Unsupported individual ONNX nodes may still execute on CPU. It reports
the session provider in console progress and the manifest.

    .\.venv\Scripts\python.exe app\video_censor.py test.mp4 --cache ".\video-cache" --resolution 640 --model-path ".\640m.onnx" --tiles --tracking flow --track-frames 18 --style soft-blur --device cuda --encoder nvenc

Tiles cover the complete frame with overlap and include a global view. Analysis
is limited to 1920 pixels along the longest axis, rather than 640. Direct
detections anchor optical flow; each anchor is propagated at most 18 frames
(default), stopping at shot changes or unreliable local features. Mask size and
position change per frame. Feathering happens outside the fully protected core,
not across the detected region. Tracking can still drift or miss parts and must
be reviewed. `masked_frames` counts directly detected and successfully tracked
frames; `detected_frames` counts only direct AI detections.

GPU inference and NVENC encoding are separate switches. Decoding, optical flow,
tile preprocessing, and blur compositing remain CPU-side for this revision.
Use `--encoder cpu` if NVENC cannot encode, without changing CUDA inference.

The manual web page now exposes the same switches. For 640m in that page, place
the model at `models/640m.onnx` alongside the Censorarr config file. The CLI
accepts a separate local path. GPU workers and Plex integration remain pending.
These options have synthetic regression tests, but CUDA/NVENC must still be
validated on a compatible actual GPU.

Run all tests:

    python -m unittest discover -s tests -p "test_video_*.py" -v

### Experimental inference acceleration

Use `--tiles --batch-size 4 --fast-postprocess --stride 1` with the same
model, confidence and device settings to benchmark without skipping frames.
Batching groups the existing overlapping crops from one frame into a single
inference call (a dynamic batch dimension is required). Fast postprocessing
uses the pinned NudeNet 3.4.2 preprocessing and NMS, but vectorizes its
initial confidence filtering. Both options are off by default. If the model
does not support batching or GPU memory is insufficient, retry with
`--batch-size 1 --fast-postprocess`. Compare the resulting masks and clips
with the original every-frame baseline; numerical differences between batched
and unbatched GPU inference may still change detections. The implementation
does not convert weights to FP16 or change detection thresholds.

### Hardware decode and profiling

The CLI has an opt-in `--decoder nvdec` setting. This requests CUDA video
decoding in FFmpeg for both passes; decoded frames still return to CPU memory
for OpenCV, inference preprocessing and blur compositing. It is not a zero-copy
pipeline. Retry with `--decoder cpu` if the codec or GPU is unsupported. Compare
the masks and timestamps to the CPU decoder before relying on hardware decoding.

New manifests include `scan_profile`: time awaiting decoded frames, detection
(including tiled inference), motion tracking, and render decode wait. With
`--fast-postprocess`, the detection stage additionally reports preprocessing,
ONNX session runtime (including transfers and synchronization), postprocessing,
model calls and input images. Decode wait is time blocked by the reader, not
total FFmpeg compute time, because FFmpeg runs concurrently. To profile an
existing option combination, use a separate benchmark cache directory; older
cached manifests are reused unchanged.

For additional CPU preprocessing acceleration, combine
`--fast-preprocess --fast-postprocess`. The optimized path prepares the
float32 NCHW input batch directly and avoids full-size square padding when an
odd integer downsample lands exactly on source pixel centers. It preserves
the pinned NudeNet 3.4.2 BGR transform, padding, interpolation and normalization
for uint8 three-channel video. Tests compare model inputs exactly on varied
synthetic frame sizes and crops; verify on the target platform before relying
on it. It is disabled by default.


### Experimental TensorRT backend

On systems with a compatible TensorRT runtime, use `--device tensorrt`
with the original FP32 ONNX model, `--batch-size 4`, and the existing fast
processing options. ORT uses TensorRT FP16 with CUDA/CPU partition fallback,
and fails if the requested provider is not registered first after warmup.
This does not prove every node runs in TensorRT. The first run may spend
minutes building the engine; when the installed runtime and GPU identity can
be determined, the engine is cached below the model directory. Delete only
the applicable engine cache if it becomes stale; use a separate video cache
for warm-run benchmarking. Validate frame masks against the FP32 baseline.

### Sparse timestamp-verified rendering

Use `--render-mode seek` to avoid a second full-movie decode. Nearby detected
ranges are grouped into decode windows, but replacement clips still contain
only masked frames. FFmpeg seeks before each window, trims to the target
timestamp and logs the original decoded PTS for exact frame alignment checks.
Any failed timestamp or count check aborts publication. Re-run with
`--render-mode sequential` if a source's seek behavior is unsupported.
New manifests report `render_decoded_frames` (emitted window frames; actual
decoder pre-roll is additional). Seeking may be slower on short inputs or
widely scattered tiny windows; benchmark on representative movies.

### Full playback review preview

After a completed scan with replacement clips, run:

    python app/video_preview.py source.mp4 --manifest /path/to/manifest.json --output source-preview.mp4 --encoder cpu

Use `--encoder nvenc` on a compatible NVIDIA GPU. The preview validates the
source and clip checksums, video frame count, FPS and replacement intervals,
then creates a new H.264 MP4 with original frames outside the recorded mask
intervals and replacement clip frames inside them. If present, the first
source audio stream is encoded to AAC with the original timing relative to
video. Other audio tracks and subtitles are not copied. It does not perform
audio censorship. The generated file is a temporary review export, not a
Plex stream splice; all frames are re-encoded and never replace the source.
The output path must be new and its filesystem must support hard links for
atomic publication without overwriting existing files.

The authenticated Video Censorship page also offers **Generate playback
preview** for the current completed job. The full preview is kept in that
cache directory as a separate MP4; delete unwanted review copies to reclaim
storage. Generating or viewing a preview never sets reviewed or splice_ready.

### Accuracy-first augmentation

For difficult dark or sideways poses, enable `--low-light` and/or
`--rotated-detection`. These run additional inference on a gamma-enhanced
view and on both 90-degree orientations, respectively; coordinates are
mapped back to the unmodified original frame and merged before tracking.
With both flags the rotated views use the enhanced frame. They are opt-in
and increase inference cost. `--fast-postprocess --threshold 0.15` also
allows detections below NudeNet's usual internal .25 NMS score floor.
This may substantially increase false positives. Recheck the whole
preview; neither augmentation nor increased padding guarantees coverage.

### Consolidate replacement clips without changing censorship

Use `--clip-gap-seconds 1.0` during scanning to merge replacement clip
intervals separated by brief gaps. Only frames with stored masks are blurred;
clean frames between them are copied into the replacement clip unblurred
(the video is re-encoded). This avoids repeated FFmpeg/encoder startup and
verification for many short clips. The manifest's `clip_gap_frames` records
how the replacement ranges were grouped.

To try it on an already scanned video without rerunning the detector:

    python app/video_repack.py source.mp4 --manifest /path/to/manifest.json --cache /path/to/repacked-cache --gap-seconds 1.0 --encoder nvenc

The new manifest retains existing mask coordinates and detection counts;
its scan profile reports zero new inference calls. Original clips and source
are untouched. This optimization cannot repair missed detections by itself.

### Optional Nevermore 2.0 benchmark (local ONNX)

Nevermore is an alternative detector by Kinky Raven:
https://huggingface.co/kinkyrvn/nevermore (AGPL-3.0 weights, not bundled).
Review applicable licensing obligations before redistribution or network use.

Download the Small or Big FP32 ONNX weight from the model repository and use
`--detector nevermore` with `--resolution 512` (Small) or `640` (Big).
Both square and corresponding rectangular exports are accepted if the fixed
input shape matches the selected resolution. Tiny is not supported because
its class taxonomy combines male and female anatomical labels.
Example, using a local weight provided by the operator:

    python app/video_censor.py test.mp4 --cache nevermore-small-cache --detector nevermore --resolution 512 --model-path det_v2_small_512.onnx --threshold 0.20 --device cuda --tracking flow --style soft-blur --render-mode seek --clip-gap-seconds 1

The adapter uses RGB centered gray letterboxing, model metadata class labels,
class-aware NMS, and inverse coordinate mapping; no Ultralytics package or
remote Python is required. Use FP32 first on older GPUs. This path uses the
existing NumPy, OpenCV, and ONNX Runtime dependencies; batch 1 and CPU/CUDA
only. Omit the NudeNet-specific fast-preprocess and fast-postprocess flags.
The Big model's nipple-only label is conservatively mapped to the female
breast censorship category (may overmask male nipples). Covered labels are
not censored. The models do not have a dedicated anus label; keep the
NudeNet option available for that category. Neither model guarantees
complete coverage. The existing preview and manual review remain necessary.

### Felldude YOLO11 Small experiment

The optional Felldude PyTorch backend requires an independently supplied trusted
local `.pt` checkpoint and an isolated environment with Ultralytics and PyTorch.
Weights: https://huggingface.co/Felldude/Yolo11_NSFW_Small (AGPL-3.0).
PyTorch checkpoints are serialized executable objects: use only models from a
source you trust. Do not change the production worker's Python installation.

    python app/video_censor.py test.mp4 --cache felldude-cache --detector felldude --resolution 640 --model-path yolo_nsfw_s.pt --threshold .15 --device cuda --tracking flow --style soft-blur --render-mode seek

The adapter maps `breast`, `vulva`, `penis`, `butt`, and `anal` to the
existing censorship categories. The sex-neutral breast label maps to the
female-breast setting, and may also blur male breasts. The `anal` label may
describe an activity rather than an anatomical boundary; it can cause broad
masking. Person and activity labels are ignored. Bounding boxes can include
covered content and are not segmentation masks. None of the models guarantee
complete coverage. Review results manually. The manifest reports the actual
backend as PyTorch:CUDA or PyTorch:CPU rather than ONNX.
