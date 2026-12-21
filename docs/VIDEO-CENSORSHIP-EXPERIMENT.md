# Experimental offline video censorship (stage 1)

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

The UI currently supports 320 only. The GPU worker protocol and automated
Radarr/Sonarr queue integration are intentionally unchanged; CUDA acceleration is
not validated or configured in this stage.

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
  This is not optical-flow or persistent identity tracking. Brief flashes,
  occlusion and distant subjects can be missed. Sampling fewer frames is riskier.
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
