# Changelog

## 1.7.2

- Automatically prefer original program audio over commentary and existing CLEAN tracks when selecting a source. Explicit track selection remains available (PR #19).
- Fix NVIDIA runtime dependency resolution to honor pinned versions in native GPU worker builds.
- Added an optional CLEAN subtitle track (off by default). When enabled, Censorarr masks every profanity match in the English text subtitle Subtitle Assist picked and embeds it as an `English - CLEAN` subtitle track. Original subtitle tracks and subtitle files are never changed.
- The CLEAN subtitle uses the same dictionary, severity threshold, overrides, custom words and user exceptions as the CLEAN audio. Mask styles: asterisks (default), first letter kept, or word removed.
- New `clean_subtitle` config section and Settings controls (title, language tag, mask style, default flag, placement before original subtitles). Requires Subtitle Assist; controls are disabled with a hint when it is off.
- Normal processing adds the CLEAN subtitle in the same remux as the CLEAN audio. A title with no audio detections but profanity in its subtitle is remuxed with only the CLEAN subtitle and reported with the new `subtitle-only-clean` status.
- Approving a review now also adds the CLEAN subtitle; review choices still apply to audio detections only.
- New subtitles-only job that adds or replaces the CLEAN subtitle without transcription, keeping the existing CLEAN audio as-is. Start it per title (Clean subtitles), for a Library selection (Clean subtitles selected), or for the whole processed library from Settings (with a count and confirmation). Titles with no usable subtitle finish as `no-subtitle-source`; titles awaiting review are refused or skipped when queued and left for the review. These jobs wait while Plex is playing (when Plex playback gating is on) without holding up other manual jobs, and do not follow the processing schedule. A subtitles-only job does not change a title's Library status.
- Titles that got their CLEAN subtitle during normal processing or a review approval are recorded as such, so the backfill does not queue them again.
- MP4/M4V files get the CLEAN subtitle as `mov_text` with a matching handler name; MKV files get SRT. Original subtitle flags are never changed: when no original MP4 subtitle is the default, the MP4 format's mandatory enabled subtitle is the CLEAN one.
- Output validation checks for exactly one CLEAN subtitle and that every original subtitle track is kept with its default/forced flags.
- Fixed Subtitle Assist and CLEAN subtitle jobs appearing stuck on ASS/SSA subtitles that contain vector drawings. Drawing coordinates are no longer checked against the dictionary; words in the same cue still are.
- Fixed subtitles-only job progress: both bars now move while the embedded subtitle is extracted, and the overall bar no longer sits at 0% and then jumps to 85%.
- New wiki page: CLEAN Subtitles.

## 1.7.1

- Fix mobile media search and header layout at phone widths (issues #17, PR #18).

- Prevent automatic scans from repeatedly analyzing unchanged files awaiting review; keep the saved report until approval, a changed file/configuration, or manual reprocessing (issue #12).

### Native Windows and shared worker fixes

- Stop Current now removes the active manual queue entry before restarting the worker; stopped jobs should not immediately be picked up again (issue #9).
- Worker cancellation now attempts to terminate its FFmpeg/FFprobe process tree, using Windows taskkill or a POSIX process group.
- Clearing the live log uses a visibility marker instead of truncating an active worker log file; the UI, streaming endpoint and log download show messages after the latest clear.
- Authenticated Windows settings can adopt new local, mapped-drive, and UNC media roots; normal browsing/processing remains restricted to configured roots.
- Disabled TV folders no longer fail Windows setup because their unused path does not begin with a Linux slash; the wizard displays Windows path guidance.
- Suppress native Windows subprocess console windows during FFmpeg/FFprobe processing and preview.
- Do not display an AI worker connection error when Dialogue Enhancement is disabled.
- Add cross-platform CI syntax checks and regression tests for queue cancellation and log clearing.

## 1.7.0

- Fixed GitHub issue #5: native Windows transcription no longer fails when the dashboard briefly locks `heartbeat.json` during a status refresh.
- Kept atomic heartbeat writes but switched to per-update, uniquely named temporary files, closed before replacement.
- Retry transient Windows access/sharing violations (WinError 5/32) up to six total attempts, with 100 ms between retries.
- Heartbeat filesystem failures now produce a warning and allow transcription, rescue, remux, and validation to continue; the last valid heartbeat remains intact.
- Added self-tests for normal and monotonic progress updates, transient sharing violations, persistent locks, cleanup of temporary files, and nonfatal failure behavior.
- Updated core app, worker, native installers, and documentation to the 1.7.0 version identifier.

## 1.6.9

- Promoted the current family-safe development checkpoint into the 1.6.9 release line.
- Added the expanded Family Safe Media interface and supporting media-management improvements developed on `family-safe-media`.
- Added Dialogue Enhancement support and the AI-capable GPU-worker path while retaining the existing CLEAN profanity workflow.
- Added the experimental Plex Live Mute controls for testing timestamp-driven profanity filtering without replacing the existing CLEAN-track workflow.
- Updated application, Docker/Synology worker, GPU worker, installer metadata, README, install notes, and Wiki current-version labels to 1.6.9.

## 1.6.8

- Added automatic stable-release checks against GitHub Releases. When a newer Censorarr version is available, the web UI shows an update banner with the installed version, newest version, release-notes link, and install capability.
- Added one-click Docker/Synology source updates. Censorarr downloads the release tarball, backs up the current `/app` source under `/config/update-backups`, installs the new app source, and gracefully restarts the container.
- Added optional **Auto-install safe updates**. Automatic updates default to off and check every six hours when enabled.
- Docker/Synology self-update is intentionally restricted to verified source-only releases. If `Dockerfile`, `requirements.txt`, `docker-entrypoint.sh`, `docker-compose.yml`, `en.json`, or `config.example.yaml` changed, Censorarr reports that a manual container/project update is required instead of risking a partial update.
- Self-updates are deferred while a movie or episode is actively processing. Manual update requests are rejected until the current media job is finished or stopped.
- Native Windows/Linux installations receive the update-available notification and release link; automatic installer replacement is not yet enabled for native packages.
- Docker/Synology web and media-worker runtime now report `1.6.8`.

## 1.6.7

- Fixed the **Process** button on TV episode detail pages when Sonarr reports a host/NAS path that differs from Censorarr's mounted `/tv` path.
- Manual processing now retries the requested path through every configured Sonarr, Radarr, Plex, and Bazarr path mapping before rejecting it.
- Processing remains restricted to the configured Censorarr Movies/TV roots after mapping, preserving the existing filesystem security boundary.
- Process/Reprocess failures from media detail pages now display the API error instead of appearing to do nothing.
- Fixed the v1.6.6 Plex-readability protection not reaching the separate Docker/Synology media-worker process. Docker/Synology now launches through `censorarr_worker.py`, which installs the permission fix inside the process that actually remuxes and replaces the media file.
- Processed replacements now restore owner/group first and apply permissions last, while guaranteeing read access for owner, group, and other so a restrictive `0600`/`0700` source cannot disappear from Plex after processing.
- After a CLEAN track is successfully added or replaced, Censorarr now performs the existing targeted Plex refresh and then requests a targeted Plex **Analyze** for the same movie/episode so Plex re-reads the changed audio-stream list immediately.
- Plex Analyze failures are logged as warnings and do not turn an otherwise successful CLEAN-track job into a failed media job.
- Docker/Synology web and media-worker runtime now report `1.6.7`; the repository `VERSION` is `1.6.7`.

## 1.6.6

- Fixed processed media retaining restrictive source permissions such as `0700`/`0600`, which could make a movie disappear from Plex after Censorarr replaced the original file.
- Added `safety.ensure_readable_output` (default `true`). Censorarr now preserves existing owner/group and broader mode bits while guaranteeing read access for owner, group, and other on processed replacements.
- Permission-setting failures are now logged instead of being silently ignored.
- Main app runtime now reports version `1.6.6`.

## 1.6.5

- Synology `auto` compatibility mode now scans nested Movies/TV folders (to depth 4) instead of checking only `/media` and `/tv`, so mixed DSM ACLs are detected before privileges are dropped.
- `auto` also checks for media files that are individually unreadable by the requested PUID/PGID and falls back to container root when root can access the same tree.
- Permission-denied media failures remain visible as normal failures, but now carry retryable permission metadata instead of being treated as deterministic ffprobe failures.
- A permission failure retries automatically when the runtime identity changes or when the file later becomes readable, without repeatedly invoking ffprobe while access is still blocked.
- Main app and GPU worker now report version `1.6.5`.

### Native installer packaging (2026-08-17)

- Added a native Windows 11 x64 installer built and smoke-tested by GitHub Actions.
- Added a native Debian/Ubuntu-family x86_64 `.deb` package built and smoke-tested on Ubuntu 22.04.
- Native Linux installs Censorarr under `/opt/censorarr`, keeps persistent data under `/var/lib/censorarr`, and runs through a dedicated `censorarr` system user and `systemd` service.
- Native Linux binds to localhost by default; LAN binding and web authentication are configured in `/etc/default/censorarr`.
- Windows and Linux native installer assets are published to the matching version on GitHub Releases without overwriting an already-published versioned asset.

### Cross-platform folder picker hotfix (2026-08-16)

- Added **Browse…** buttons for the Movies and TV folder fields in both the Setup Wizard and normal Settings.
- Docker/Synology browsing is constrained to configured/mounted media roots rather than exposing the container filesystem.
- Native Windows browsing lists available drives and supports local drives, mapped drives, and manually entered UNC network paths.
- Manual media browsing/processing now uses the configured media roots as its security boundary, allowing native Windows library paths to work instead of assuming `/media` and `/tv`.
- Settings saves keep Plex, Radarr, Sonarr, and Bazarr mapping destinations synchronized with the selected local Movies/TV roots, including Windows paths.

### Log viewer compatibility hotfix (2026-08-16)

- The container entrypoint now keeps `/config/censorarr.log` as a dashboard compatibility alias to the active `logging.file` target from `config.yaml`.
- Existing upgrades that still use `/config/plexclean.log` now show the correct live Censorarr log without requiring the user to rewrite the persistent configuration first.
- Custom log paths are also supported at container startup, and Tail / Live Stream / Download / Clear continue to operate through the dashboard alias.
- If a non-empty standalone `/config/censorarr.log` already exists while another log target is configured, it is preserved as `/config/censorarr.log.before-alias` before the alias is created.

## 1.6.4

- Added Synology DSM ACL compatibility mode (`CENSORARR_SYNOLOGY_COMPAT_MODE=auto|true|false`).
- `auto` keeps the configured PUID/PGID when possible and falls back to container root only when DSM ACLs block the media mount for that identity but root can read the same media tree.
- Added media-root preflight before Whisper/model loading. Permission problems now keep the worker alive in a clear `permissions-error` state instead of causing a restart loop.
- The first-run Setup Wizard now checks media access before setup can complete.
- Dashboard status now identifies media permission failures.
- ffprobe/read failures on an individual media file are recorded as a file error and no longer terminate the whole worker.
- Main app and GPU worker now both report version `1.6.4`.

## 1.6.3

- Completed Censorarr naming cleanup across main app, Docker examples, documentation, marker/log/temp defaults, and GPU-worker protocol names.
- Renamed the main engine module to `censorarr.py`.
- Renamed Docker service/container examples to `censorarr` and `censorarr-gpu-worker`.
- Main app and GPU worker now both report version `1.6.3`.
- Added a standalone GPU-worker README and install flow.
- Retains the v1.6.x Setup Wizard, optional integrations, Media fallback catalogs, dashboard count fixes, UI branding updates, and bounded GPU audio chunking.

### Packaging correction (2026-08-16)
- Preserve empty `config/` and `work/` directories in Git/GitHub with `.gitkeep` files.
- Use relative project-local bind mounts (`./app`, `./config`, `./work`, etc.) so Synology Container Manager projects can be created in any folder without editing internal Censorarr paths.
- No application code/version change; remains Censorarr 1.6.3.
