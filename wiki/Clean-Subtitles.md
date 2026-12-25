# CLEAN Subtitles

CLEAN subtitles are an optional companion to the [CLEAN audio track](Clean-Audio-Review-and-Safety.md). When the feature is on, Censorarr takes the English text subtitle that [Subtitle Assist](Bazarr-and-Subtitles.md) already picked for a title, masks every profanity match in it, and embeds the result as a separate **English - CLEAN** subtitle track.

What you read then matches what you hear on the CLEAN audio.

Original subtitle tracks and subtitle files next to your media are never changed.

The feature is **off by default**. Upgrading Censorarr does not remux or change any file until you turn it on.

## Requirements

- Subtitle Assist must be enabled (`subtitle_assist.enabled: true`). CLEAN subtitles use the same subtitle source, so there are no separate source settings.
- The title needs a usable English text subtitle, either embedded in the file or as a file next to it (`.srt`, `.ass`, `.ssa`, `.vtt`).

When Subtitle Assist is off, the CLEAN subtitle controls in Settings are disabled with a hint, and the Clean subtitles buttons explain why they cannot run.

## Settings

In the web UI, open **Settings** and find the **CLEAN subtitle** section, right below **CLEAN audio**.

In `config.yaml`:

```yaml
clean_subtitle:
  enabled: false
  title: English - CLEAN
  language: eng
  mask_style: asterisks
  make_default: false
  place_first: true
```

| Setting | Default | What it does |
|---|---|---|
| `enabled` | `false` | Creates a CLEAN subtitle track. Needs Subtitle Assist. |
| `title` | `English - CLEAN` | Name of the CLEAN subtitle track. Any subtitle with this name is treated as the CLEAN subtitle: it is replaced on each run and never used as a source. |
| `language` | `eng` | Language tag written on the CLEAN subtitle track. |
| `mask_style` | `asterisks` | How a masked word looks (see below). |
| `make_default` | `false` | Marks the CLEAN subtitle as the default subtitle and clears the default flag on every other subtitle track. When off, the CLEAN subtitle is neither default nor forced. |
| `place_first` | `true` | Puts the CLEAN subtitle before the original subtitle tracks, so players that pick the first English subtitle choose it. Turn off to append it after the originals and keep your existing order. |

There is no setting for replacing an existing CLEAN subtitle: it is always replaced, never duplicated.

### Mask styles

| Style | Example |
|---|---|
| `asterisks` | `What the ****?` |
| `first_letter` | `What the f***?` |
| `remove` | `What the?` |

With `remove`, Censorarr also tidies the line: extra spaces are collapsed, no space is left before punctuation, and a line or cue that is left with no words is dropped.

### Which words are masked

The CLEAN subtitle uses the same word list as the CLEAN audio: the dictionary, severity threshold, dictionary overrides, custom words and user exceptions. A word you added as a user exception stays unmasked in the subtitle too. See [Profanity & Detection](Profanity-and-Detection.md).

Every match in the subtitle is masked, even where the audio was not muted at that moment. Multi-word phrases are masked as a whole. Formatting such as italics tags is kept.

## Where the subtitle comes from

The CLEAN subtitle is built from exactly the subtitle Subtitle Assist chooses for detection, following your existing Subtitle Assist rules:

- `use_embedded` and `use_external` decide whether embedded tracks and subtitle files next to the media are considered.
- Forced-only subtitles are skipped when `ignore_forced_only` is on.
- Untagged subtitles are accepted as English when `accept_untagged_english` is on.
- An English subtitle file next to the media (for example `Movie.en.srt`) is preferred over an embedded track.
- The CLEAN subtitle itself is never used as a source, so later runs always read the original text.

### How Bazarr helps

If Bazarr is enabled for Subtitle Assist, subtitles Bazarr downloads are used as the CLEAN subtitle source with no extra settings. During normal automatic processing Censorarr can wait for Bazarr as described in [Bazarr & Subtitles](Bazarr-and-Subtitles.md), which improves CLEAN subtitle coverage.

Subtitles-only jobs (below) never ask Bazarr for a subtitle or wait for one. They use whatever subtitle is already available.

## What happens to a file

During normal processing, Censorarr decides what to write after detection:

| Audio detections | Subtitle masks | Result |
|---|---|---|
| Yes | Any (even none) | CLEAN audio and CLEAN subtitle are added together in one remux. |
| None | At least one | The file is remuxed with only the CLEAN subtitle. The job status is `subtitle-only-clean` and the report says it was a subtitle-only clean. |
| None | None | The file is left untouched, as before. |

If no usable subtitle exists, the CLEAN audio is still added as usual; the title just gets no CLEAN subtitle.

Every remux keeps all original streams as they are. Before the original file is replaced, the output is validated: when a CLEAN subtitle is expected there must be exactly one, and every other subtitle track must still be present with its default and forced flags unchanged (only `make_default` clears their default flag). A failed check leaves the original file in place, the same as for CLEAN audio. See [Safe replacement](Clean-Audio-Review-and-Safety.md#safe-replacement).

### MKV and MP4

- In MKV files the CLEAN subtitle is written as SRT.
- In MP4 and M4V files it is written as `mov_text` (the subtitle format MP4 supports), and its name is also stored as the track's handler name.
- The MP4 format always turns on (marks "default") one subtitle track when none is marked, and ffmpeg has no option to prevent this; setting every subtitle to "not default" still turns on the first one. Censorarr never changes the flags of your original subtitles, so when `make_default` is off:
  - If an original subtitle is already the default, it stays the default and the CLEAN subtitle is not.
  - If no original subtitle is the default (or there is none, for example when the CLEAN subtitle was built from a subtitle file next to the media), the CLEAN subtitle carries that flag instead of an original. Players that honor it may then show the CLEAN subtitle by default.

  Validation accepts the default flag on the CLEAN subtitle only in that second case.

### Dry run and reports

With dry run on, files are not changed, but the report still lists every planned subtitle mask.

Reports gain a CLEAN subtitle section with the source subtitle, the number of masks, and each mask (cue time, original word, masked text). The text summary includes the same information.

## Review mode

Review mode works as before. Your include/exclude choices on the review screen apply to audio detections only; the subtitle is masked in full.

When you approve a review, Censorarr rebuilds and masks the subtitle at that moment and adds it together with the CLEAN audio. If you excluded every audio detection but the subtitle still has masks, the approved file gets only the CLEAN subtitle.

## Adding CLEAN subtitles to a processed library

Titles you processed before turning the feature on can get a CLEAN subtitle without being transcribed again. A **subtitles-only job** reads the subtitle, masks it and remuxes the file. It takes minutes of disk work per title instead of a full Whisper run.

There are three ways to start subtitles-only jobs:

- **One title:** the **Clean subtitles** button next to **Process** on a movie page or an episode row.
- **A selection:** select titles in the Library and click **Clean subtitles selected**.
- **The whole library:** in Settings, under **CLEAN subtitle backfill**, click **Clean subtitles for processed library**. Censorarr counts the processed titles that have no CLEAN subtitle yet, shows the number, and asks you to confirm before queueing anything.

### What a subtitles-only job does

- Keeps the existing CLEAN audio track and every other track exactly as they are.
- Adds the CLEAN subtitle, or replaces an existing one.
- Skips review approval, so a backfill does not leave hundreds of titles waiting for you.
- Respects dry run.
- Finishes with `no-subtitle-source` when the title has no usable subtitle, so the queue keeps moving.
- Runs through the normal queue one file at a time.
- Waits while Plex is playing, if Plex playback gating is on, like other jobs. Other manual jobs queued behind it still run meanwhile. Like other manual jobs, it does not wait for the processing schedule.
- Can be stopped with **Stop current**.
- Refreshes Plex afterwards like other jobs, so the new track shows up.
- Writes its own report (`...-clean-subtitles.json` and `.txt`), so the original CLEAN audio report is not overwritten.
- Does not change a title's Library status. A title that was never processed still shows as not processed, and the scanner still processes it normally later.

A title that is **awaiting review** is not changed by a subtitles-only job. The **Clean subtitles** button refuses it with that reason, and a selection or backfill skips it and tells you which titles were skipped. Approving the review adds the CLEAN subtitle instead.

### Which titles the backfill queues

The backfill includes titles whose last result was a finished CLEAN audio track, an existing CLEAN track, or no detections. It leaves out titles that are awaiting review, failed, were cancelled, or have not been processed yet, and titles that already got a CLEAN subtitle, whether from a subtitles-only job, normal processing or a review approval.

The count comes from Censorarr's saved results, not from reading every file.

The scanner does not start a backfill on its own when you turn the feature on. You choose when to run it.

## Known limitations

- **English only.** Only English (or untagged, when accepted) subtitles are used.
- **Text subtitles only.** Image subtitles such as PGS and VobSub cannot be read, so they are not cleaned. They are left alone and do not cause failures.
- **ASS/SSA styling is not kept.** An ASS/SSA source produces a plain CLEAN subtitle; fonts, colors and positioning are lost. The original ASS/SSA track is unchanged.
- **Review screen covers audio only.** Subtitle masks cannot be included or excluded individually.
- **Embedded only.** The CLEAN subtitle is added inside the media file, not written as a separate subtitle file.
- **No Bazarr wait for subtitles-only jobs.** If a title has no subtitle yet, run the job again after Bazarr has downloaded one.
