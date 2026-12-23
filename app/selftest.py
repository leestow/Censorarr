#!/usr/bin/env python3
import json
import os
import subprocess
import tempfile
import time
import sys
import types
from pathlib import Path
from unittest import mock

# Allow parser/matcher/remux construction tests to run in a source checkout that does not
# have faster-whisper installed. The real Docker image always installs it from requirements.txt.
try:
    import faster_whisper  # noqa: F401
except ModuleNotFoundError:
    fw = types.ModuleType('faster_whisper')
    class _WhisperModelStub:
        pass
    fw.WhisperModel = _WhisperModelStub
    sys.modules['faster_whisper'] = fw

import censorarr as pc
import subtitle_assist as sa
import integrations as integrations


def profanity_tests(matcher):
    cases = [
        ([{'start':0,'end':.3,'word':'asshole','probability':.9}], 'arsehole'),
        ([{'start':0,'end':.2,'word':'ass','probability':.9},{'start':.2,'end':.5,'word':'hole','probability':.9}], 'arsehole'),
        ([{'start':0,'end':.3,'word':'assholes','probability':.9}], 'arsehole'),
        ([{'start':0,'end':.3,'word':'shits','probability':.9}], 'shit'),
        ([{'start':0,'end':.3,'word':'shitting','probability':.9}], 'shit'),
    ]
    for words, expected in cases:
        got = matcher.match_words(words)
        assert got and got[0].matched_id == expected, (words, got)
    fuzzy = matcher.fuzzy_targets('hassle', .72)
    assert any(x[0] == 'arsehole' for x in fuzzy), fuzzy
    print('Matcher/family/fuzzy tests: PASS')
    print('Active severity>=3 entries:', len(matcher.active))
    print('hassle fuzzy target:', fuzzy[0])


def mute_filter_tests():
    ranges = [(i * .10, i * .10 + .05) for i in range(183)]
    filt = pc.build_mute_filter(ranges)
    pieces = filt.split(',volume=')
    assert len(pieces) == 3, len(pieces)
    assert filt.count('between(') == 183
    # Actual FFmpeg parser check; this catches the >100-term expression regression.
    cmd = [
        'ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','anullsrc=r=8000:cl=mono',
        '-t','0.2','-af',filt,'-f','null','-'
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    print('Large-mute FFmpeg batching test (183 ranges): PASS')


def subtitle_tests(matcher):
    with tempfile.TemporaryDirectory(prefix='censorarr-selftest-') as td:
        p = Path(td) / 'sample.srt'
        p.write_text(
            '1\n00:00:40,000 --> 00:00:44,000\n'
            "Don't go out a total asshole. Cooperate for once.\n\n",
            encoding='utf-8'
        )
        cues = sa.parse_srt(p)
        assert len(cues) == 1 and 'asshole' in cues[0]['text'].lower()
        # Simulate the known class of ASR miss: subtitle says asshole, ASR says hassle.
        words_text = ["Don't", 'go', 'out', 'a', 'total', 'hassle', 'Cooperate', 'for', 'once']
        tw = []
        t = 10.05
        for word in words_text:
            tw.append({'start': t, 'end': t + .32, 'word': word, 'probability': .85})
            t += .38
        cfg = {'subtitle_assist': {'enabled': True, 'alignment_tolerance_seconds': 2.0,
                                   'minimum_alignment_ratio': .45}}
        cand = sa.build_candidates(cues, tw, matcher, cfg)
        hit = next((x for x in cand if x['matched_id'] == 'arsehole'), None)
        assert hit, cand
        assert 'hassle' in hit.get('baseline_text', '').lower(), hit
        assert hit.get('strong_alignment') is True, hit
        assert hit.get('alignment_method') == 'global-text', hit
        assert hit.get('start',99) < 20, hit  # proves text alignment ignored the subtitle's +30s timestamp error
        print('Global subtitle/transcript alignment test (+30s bad timing, asshole vs hassle): PASS')


SRT_WITH_PROFANITY = (
    '1\n00:00:01,000 --> 00:00:03,000\n'
    "Don't be a <i>fucking</i> idiot.\n\n"
    '2\n00:00:04,000 --> 00:00:06,000\n'
    'Nothing to see here.\n'
    'Move along.\n\n'
    '3\n00:00:07,500 --> 00:00:09,000\n'
    "That's bull shit, man.\n\n"
    '4\n00:00:10,000 --> 00:00:12,000\n'
    "Shit! He's fuckin' late and the fucker's cold.\n\n"
)


def clean_subtitle_mask_tests(matcher):
    """Pure masking of an SRT with the profanity matcher (no ffmpeg)."""
    clean_cfg = {'mask_style': 'asterisks'}
    masked, masks = sa.mask_srt(SRT_WITH_PROFANITY, matcher, clean_cfg)
    assert masked == (
        '1\n00:00:01,000 --> 00:00:03,000\n'
        "Don't be a <i>*******</i> idiot.\n\n"
        '2\n00:00:04,000 --> 00:00:06,000\n'
        'Nothing to see here.\n'
        'Move along.\n\n'
        '3\n00:00:07,500 --> 00:00:09,000\n'
        "That's **** ****, man.\n\n"
        '4\n00:00:10,000 --> 00:00:12,000\n'
        "****! He's ******' late and the ******'s cold.\n\n"
    ), masked
    summary = [(m['cue_index'], m['cue_start'], m['cue_end'], m['original'], m['masked'], m['matched_id']) for m in masks]
    assert summary == [
        (0, 1.0, 3.0, 'fucking', '*******', 'fuck'),
        (2, 7.5, 9.0, 'bull shit', '**** ****', 'bullshit'),
        (3, 10.0, 12.0, 'Shit', '****', 'shit'),
        (3, 10.0, 12.0, 'fuckin', '******', 'fuck'),
        (3, 10.0, 12.0, 'fucker', '******', 'fuck'),
    ], summary

    # A cue with nothing to mask comes back byte-identical, and so does a subtitle with no matches.
    plain = '7\n00:01:00,000 --> 00:01:02,000\n<b>Hello</b> there.\n\n'
    assert sa.mask_srt(plain, matcher, clean_cfg) == (plain, [])

    # ASS vector drawings that ffmpeg turns into SRT text are not matched (was ~10 s per large cue),
    # but words sharing the cue still are.
    drawing = '<font face="Lato">{\\an5}m 58 27 b 58 28 58 28 58 29 ' + '58 30 ' * 3000 + '</font>'
    assert sa.cue_tokens(drawing) == [] and sa.mask_cue_text(drawing, matcher, clean_cfg) == (drawing, [])
    shape = 'm 0 0 l 100 0 100.5 -50 c'
    for before, after in ((f'{shape} what the fuck', f'{shape} what the ****'), (f'What the fuck\n{shape}', f'What the ****\n{shape}')):
        assert sa.mask_cue_text(before, matcher, clean_cfg)[0] == after
    assert sa.cue_tokens(f'{shape} what the fuck') == ['what', 'the', 'fuck']
    assert sa.cue_tokens("I'm 5 m 10 away") == ["I'm", '5', 'm', '10', 'away']

    # User exceptions stay unmasked in subtitles too.
    saved = matcher.user_exceptions
    matcher.user_exceptions = {'phrases': {pc.canonicalize_pattern('bull shit'), pc.canonicalize_pattern('shit')}, 'ids': {'fuck'}}
    try:
        masked, masks = sa.mask_srt(SRT_WITH_PROFANITY, matcher, clean_cfg)
    finally:
        matcher.user_exceptions = saved
    assert masks == [] and masked == SRT_WITH_PROFANITY, (masked, masks)
    print('CLEAN subtitle masking (asterisks, markup, phrases, exceptions, punctuation): PASS')


def clean_subtitle_mask_style_tests(matcher):
    """first_letter keeps each masked word's first letter; remove drops the words and tidies spacing."""
    masked, masks = sa.mask_srt(SRT_WITH_PROFANITY, matcher, {'mask_style': 'first_letter'})
    assert masked == (
        '1\n00:00:01,000 --> 00:00:03,000\n'
        "Don't be a <i>f******</i> idiot.\n\n"
        '2\n00:00:04,000 --> 00:00:06,000\n'
        'Nothing to see here.\n'
        'Move along.\n\n'
        '3\n00:00:07,500 --> 00:00:09,000\n'
        "That's b*** s***, man.\n\n"
        '4\n00:00:10,000 --> 00:00:12,000\n'
        "S***! He's f*****' late and the f*****'s cold.\n\n"
    ), masked
    assert [m['masked'] for m in masks] == ['f******', 'b*** s***', 'S***', 'f*****', 'f*****'], masks
    print('CLEAN subtitle mask style first_letter: PASS')

    extra = (
        '5\n00:00:13,000 --> 00:00:14,000\n'
        '<i>Shit.</i>\n\n'
        '6\n00:00:15,000 --> 00:00:16,000\n'
        '- Fuck!\n'
        '- Run.\n\n'
    )
    masked, masks = sa.mask_srt(SRT_WITH_PROFANITY + extra, matcher, {'mask_style': 'remove'})
    assert masked == (
        '1\n00:00:01,000 --> 00:00:03,000\n'
        "Don't be a idiot.\n\n"
        '2\n00:00:04,000 --> 00:00:06,000\n'
        'Nothing to see here.\n'
        'Move along.\n\n'
        '3\n00:00:07,500 --> 00:00:09,000\n'
        "That's, man.\n\n"
        '4\n00:00:10,000 --> 00:00:12,000\n'
        "He's late and the cold.\n\n"
        '5\n00:00:15,000 --> 00:00:16,000\n'
        '- Run.\n\n'
    ), masked
    assert len(masks) == 7 and all(m['masked'] == '' for m in masks), masks
    assert [m['cue_index'] for m in masks] == [0, 2, 3, 3, 3, 4, 5], masks
    print('CLEAN subtitle mask style remove (spacing tidied, emptied lines/cues dropped): PASS')


def _make_media(path, srt_text=None, clean_audio=False, existing_clean_srt=None):
    """Synthesize a small media file: video, English audio, optional CLEAN audio and English text subtitle.

    .mp4/.m4v paths get mov_text subtitles and handler names, like real MP4 files."""
    td = path.parent
    mp4 = path.suffix.lower() in ('.mp4', '.m4v')
    cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
           '-f', 'lavfi', '-i', 'color=c=black:s=64x64:r=10:d=13',
           '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
    maps = ['-map', '0:v', '-map', '1:a']
    meta = ['-metadata:s:a:0', 'title=English', '-metadata:s:a:0', 'language=eng']
    n_in = 2
    if clean_audio:
        cmd += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=mono']
        maps += ['-map', f'{n_in}:a']
        meta += ['-metadata:s:a:1', 'title=English - CLEAN', '-metadata:s:a:1', 'language=eng']
        n_in += 1
    sub_rel = 0
    for title, text in (('English - CLEAN', existing_clean_srt), ('English', srt_text)):
        if text is None:
            continue
        sp = td / f'input-{sub_rel}.srt'
        sp.write_text(text, encoding='utf-8')
        cmd += ['-i', str(sp)]
        maps += ['-map', f'{n_in}:s']
        meta += [f'-metadata:s:s:{sub_rel}', f'title={title}', f'-metadata:s:s:{sub_rel}', 'language=eng']
        if mp4:
            meta += [f'-metadata:s:s:{sub_rel}', f'handler_name={title}']
        n_in += 1; sub_rel += 1
    if mp4:
        meta += ['-metadata:s:a:0', 'handler_name=English']
        if clean_audio:
            meta += ['-metadata:s:a:1', 'handler_name=English - CLEAN']
    cmd += maps + meta + ['-t', '13', '-c:v', 'mpeg4', '-c:a', 'aac', '-c:s', 'mov_text' if mp4 else 'srt', str(path)]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _streams(probe, kind):
    return [st for st in probe.get('streams', []) if st.get('codec_type') == kind]


def _extract_sub_texts(path, rel):
    cp = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', str(path), '-map', f'0:s:{rel}', '-f', 'srt', '-'],
                        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return [c['text'] for c in sa.parse_srt_cues(cp.stdout)]


def _clean_subtitle_cfg(td, **overrides):
    cfg = pc.deep_merge(pc.DEFAULT_CONFIG, {
        'dry_run': False,
        'clean_subtitle': {'enabled': True},
        'reports': {'directory': str(td / 'reports')},
        'marker': {'enabled': False},
    })
    return pc.deep_merge(cfg, overrides)


def clean_subtitle_config_tests():
    defaults = pc.deep_merge(pc.DEFAULT_CONFIG, {'clean_track': {'title': 'X'}})['clean_subtitle']
    assert defaults == {'enabled': False, 'title': 'English - CLEAN', 'language': 'eng', 'mask_style': 'asterisks',
                        'make_default': False, 'place_first': True}, defaults
    # Subtitle Assist never offers a clean subtitle (by title or MP4 handler name) as a source.
    probe = _probe({'codec_type': 'subtitle', 'codec_name': 'subrip', 'tags': {'language': 'eng', 'title': 'English - CLEAN'}},
                   {'codec_type': 'subtitle', 'codec_name': 'mov_text', 'tags': {'language': 'eng', 'handler_name': 'English - CLEAN'}},
                   {'codec_type': 'subtitle', 'codec_name': 'subrip', 'tags': {'language': 'eng', 'title': 'English'}})
    cfg = pc.deep_merge(pc.DEFAULT_CONFIG, {'subtitle_assist': {'use_external': False}})
    sources = sa.list_sources(Path('/nonexistent/movie.mkv'), probe, cfg)
    assert [x['global_index'] for x in sources] == [2], sources
    print('CLEAN subtitle config defaults + source exclusion: PASS')


EXPECTED_CLEAN_CUES = [
    "Don't be a <i>*******</i> idiot.",
    'Nothing to see here.\nMove along.',
    "That's **** ****, man.",
    "****! He's ******' late and the ******'s cold.",
]


def clean_subtitles_job_tests(matcher):
    """Subtitles-only job end to end on synthetic MKV files."""
    with tempfile.TemporaryDirectory(prefix='censorarr-clean-subs-') as td, mock.patch.object(pc, 'update_heartbeat'):
        td = Path(td)
        cfg = _clean_subtitle_cfg(td)
        movie = td / 'Movie.mkv'
        _make_media(movie, srt_text=SRT_WITH_PROFANITY, clean_audio=True)
        original_cues = _extract_sub_texts(movie, 0)
        src_audio = _streams(pc.ffprobe(movie), 'audio')

        result = pc.clean_subtitles_file(movie, cfg, matcher)
        assert result['status'] == 'clean-subtitles-applied', result
        assert result['masks'] == 5, result
        probe = pc.ffprobe(movie)
        subs = _streams(probe, 'subtitle')
        titles = [(st.get('tags') or {}).get('title') for st in subs]
        assert titles == ['English - CLEAN', 'English'], titles
        clean = subs[0]
        assert (clean.get('tags') or {}).get('language') == 'eng', clean
        assert not (clean.get('disposition') or {}).get('default'), clean
        assert not (clean.get('disposition') or {}).get('forced'), clean
        assert _extract_sub_texts(movie, 0) == EXPECTED_CLEAN_CUES
        assert _extract_sub_texts(movie, 1) == original_cues
        out_audio = _streams(probe, 'audio')
        assert [(a.get('tags') or {}).get('title') for a in out_audio] == ['English', 'English - CLEAN'], out_audio
        assert [a.get('channels') for a in out_audio] == [a.get('channels') for a in src_audio], out_audio
        assert len(_streams(probe, 'video')) == 1
        report = json.loads(pc.report_json_from_txt(result['report']).read_text(encoding='utf-8'))
        cs = report['clean_subtitle']
        assert cs['subtitles_only'] is True and cs['mask_count'] == 5, cs
        assert cs['source']['title'] == 'English', cs
        # AAC encoder delay gives the synthetic file a small negative start time on some FFmpeg builds (5.1: 0.021 s).
        assert (cs['masks'][0]['original'], cs['masks'][0]['masked']) == ('fucking', '*******'), cs
        assert abs(cs['masks'][0]['cue_start'] - 1.0) < 0.05, cs
        assert 'fucking' in Path(result['report']).read_text(encoding='utf-8')

        # Second run: replaces the clean subtitle and never reads it as the source.
        result = pc.clean_subtitles_file(movie, cfg, matcher)
        assert result['status'] == 'clean-subtitles-applied' and result['masks'] == 5, result
        subs = _streams(pc.ffprobe(movie), 'subtitle')
        assert [(st.get('tags') or {}).get('title') for st in subs] == ['English - CLEAN', 'English'], subs
        assert _extract_sub_texts(movie, 0) == EXPECTED_CLEAN_CUES

        # An existing clean subtitle placed elsewhere is replaced, not duplicated.
        other = td / 'Other.mkv'
        _make_media(other, srt_text=SRT_WITH_PROFANITY, existing_clean_srt='1\n00:00:01,000 --> 00:00:02,000\nstale\n\n')
        result = pc.clean_subtitles_file(other, cfg, matcher)
        assert result['status'] == 'clean-subtitles-applied', result
        assert [(st.get('tags') or {}).get('title') for st in _streams(pc.ffprobe(other), 'subtitle')] == ['English - CLEAN', 'English']
        assert _extract_sub_texts(other, 0) == EXPECTED_CLEAN_CUES

        # Dry run: file byte-identical, report lists planned masks.
        dry = td / 'Dry.mkv'
        _make_media(dry, srt_text=SRT_WITH_PROFANITY)
        before = dry.read_bytes()
        result = pc.clean_subtitles_file(dry, _clean_subtitle_cfg(td, dry_run=True), matcher)
        assert result['status'] == 'dry-run' and result['masks'] == 5, result
        assert dry.read_bytes() == before
        report = json.loads(pc.report_json_from_txt(result['report']).read_text(encoding='utf-8'))
        assert report['dry_run'] is True and report['clean_subtitle']['mask_count'] == 5, report

        # No usable text subtitle.
        bare = td / 'Bare.mkv'
        _make_media(bare)
        before = bare.read_bytes()
        result = pc.clean_subtitles_file(bare, cfg, matcher)
        assert result['status'] == 'no-subtitle-source', result
        assert bare.read_bytes() == before

        # Feature or Subtitle Assist disabled: nothing happens, with a reason.
        before = dry.read_bytes()
        for off in ({'clean_subtitle': {'enabled': False}}, {'subtitle_assist': {'enabled': False}}):
            result = pc.clean_subtitles_file(dry, _clean_subtitle_cfg(td, **off), matcher)
            assert result['status'] == 'clean-subtitles-disabled' and result.get('reason'), result
            assert dry.read_bytes() == before
    print('Subtitles-only CLEAN subtitle job end to end (MKV): PASS')


def clean_subtitles_progress_tests(matcher):
    """A subtitles-only job moves both bars through extraction and remux, without a jump to 85%."""
    def run_job(movie, cfg):
        with mock.patch.object(pc, 'update_heartbeat') as hb:
            result = pc.clean_subtitles_file(movie, cfg, matcher)
        assert result['status'] == 'clean-subtitles-applied', result
        return [(c.args[0], c.kwargs.get('progress'), c.kwargs.get('overall_progress')) for c in hb.call_args_list]

    with tempfile.TemporaryDirectory(prefix='censorarr-clean-subs-progress-') as td:
        td = Path(td)
        cfg = _clean_subtitle_cfg(td)
        embedded = td / 'Embedded.mkv'
        _make_media(embedded, srt_text=SRT_WITH_PROFANITY)
        calls = run_job(embedded, cfg)
        assert ('preparing', 100.0, 40.0) in calls, calls
        remux = [c for c in calls if c[0] == 'remuxing']
        assert remux[0] == ('remuxing', 0.0, 40.0) and remux[-1] == ('remuxing', 100.0, 98.0), calls
        overall = [c[2] for c in calls if c[2] is not None]
        assert overall == sorted(overall), calls

        # An external SRT needs no extraction, so the remux owns the bar from the start.
        external = td / 'External.mkv'
        _make_media(external)
        (td / 'External.en.srt').write_text(SRT_WITH_PROFANITY, encoding='utf-8')
        remux = [c for c in run_job(external, cfg) if c[0] == 'remuxing']
        assert remux[0] == ('remuxing', 0.0, 0.0) and remux[-1] == ('remuxing', 100.0, 98.0), remux
    print('Subtitles-only job progress: PASS')


def ffmpeg_progress_stderr_test():
    """Heavy stderr output must not deadlock the progress reader."""
    code = "import sys; sys.stderr.write('x' * 1000000); sys.stderr.flush(); print('progress=end')"
    script = [sys.executable, '-c', code]
    real_popen = subprocess.Popen
    seen = []
    with mock.patch.object(pc.subprocess, 'Popen', side_effect=lambda cmd, **kw: real_popen(script, **kw)):
        cp = pc.run_ffmpeg_progress(['ffmpeg'], 10.0, seen.append)
    assert len(cp.stderr) == 1000000 and seen[-1] == 100.0
    print('FFmpeg progress with heavy stderr: PASS')


def _set_sub_default(path, rel):
    """Re-mux in place so subtitle stream ``rel`` carries the default disposition."""
    tmp = path.with_name('default-' + path.name)
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(path), '-map', '0', '-c', 'copy',
                    f'-disposition:s:{rel}', 'default', str(tmp)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    tmp.replace(path)


def clean_subtitle_placement_tests(matcher):
    """make_default and place_first settings on the subtitles-only job."""
    def sub_summary(path):
        return [((st.get('tags') or {}).get('title'), bool((st.get('disposition') or {}).get('default')))
                for st in _streams(pc.ffprobe(path), 'subtitle')]

    with tempfile.TemporaryDirectory(prefix='censorarr-clean-subs-place-') as td, mock.patch.object(pc, 'update_heartbeat'):
        td = Path(td)
        media = td / 'Default.mkv'
        _make_media(media, srt_text=SRT_WITH_PROFANITY)
        _set_sub_default(media, 0)
        assert sub_summary(media) == [('English', True)], sub_summary(media)
        result = pc.clean_subtitles_file(media, _clean_subtitle_cfg(td, clean_subtitle={'make_default': True}), matcher)
        assert result['status'] == 'clean-subtitles-applied', result
        assert sub_summary(media) == [('English - CLEAN', True), ('English', False)], sub_summary(media)

        last = td / 'Last.mkv'
        _make_media(last, srt_text=SRT_WITH_PROFANITY, existing_clean_srt='1\n00:00:01,000 --> 00:00:02,000\nstale\n\n')
        result = pc.clean_subtitles_file(last, _clean_subtitle_cfg(td, clean_subtitle={'place_first': False}), matcher)
        assert result['status'] == 'clean-subtitles-applied', result
        assert sub_summary(last) == [('English', False), ('English - CLEAN', False)], sub_summary(last)
        assert _extract_sub_texts(last, 1) == EXPECTED_CLEAN_CUES
    print('CLEAN subtitle make_default / place_first placement: PASS')


PLAIN_SRT = (
    '1\n00:00:01,000 --> 00:00:03,000\n'
    'Nothing to see here.\n\n'
    '2\n00:00:04,000 --> 00:00:06,000\n'
    'Move along.\n\n'
)
PROFANE_WORDS = [{'start': 1.0, 'end': 1.4, 'word': 'fucking', 'probability': .9},
                 {'start': 1.5, 'end': 1.8, 'word': 'idiot', 'probability': .9}]


def _pipeline_cfg(td, **overrides):
    """Full-pipeline config for synthetic media: no Whisper rescue passes, caches/reports in td."""
    base = _clean_subtitle_cfg(td, rescue={'enabled': False},
                               subtitle_assist={'use_dialogue_as_rescue_prompt': False},
                               audio_cache={'enabled': False})
    return pc.deep_merge(base, overrides)


def _process(media, cfg, matcher, words):
    """Run the normal pipeline with Whisper replaced by a fixed transcript."""
    def fake_transcribe(_model, _audio, _cfg, prompt=None, **_kw):
        return [] if prompt else [dict(w) for w in words]
    with mock.patch.object(pc, 'transcribe', side_effect=fake_transcribe), mock.patch.object(pc, 'update_heartbeat'):
        return pc.process_file(media, cfg, None, matcher)


def _titles(probe, kind):
    return [(st.get('tags') or {}).get('title') for st in _streams(probe, kind)]


def _report(result):
    return json.loads(pc.report_json_from_txt(result['report']).read_text(encoding='utf-8'))


def pipeline_clean_subtitle_tests(matcher):
    """Normal processing adds the CLEAN subtitle in the same remux as CLEAN audio (or alone)."""
    with tempfile.TemporaryDirectory(prefix='censorarr-pipeline-subs-') as td:
        td = Path(td)
        cfg = _pipeline_cfg(td)

        # 1. Audio detections: CLEAN audio and CLEAN subtitle in one remux.
        movie = td / 'Both.mkv'
        _make_media(movie, srt_text=SRT_WITH_PROFANITY)
        original_cues = _extract_sub_texts(movie, 0)
        result = _process(movie, cfg, matcher, PROFANE_WORDS)
        assert result['status'] == 'applied', result
        probe = pc.ffprobe(movie)
        assert _titles(probe, 'audio') == ['English - CLEAN', 'English'], _titles(probe, 'audio')
        assert _titles(probe, 'subtitle') == ['English - CLEAN', 'English'], _titles(probe, 'subtitle')
        assert _extract_sub_texts(movie, 0) == EXPECTED_CLEAN_CUES
        assert _extract_sub_texts(movie, 1) == original_cues
        cs = _report(result)['clean_subtitle']
        assert cs['subtitles_only'] is False and cs['mask_count'] == 5, cs

        # 1b. Audio detections, nothing to mask in the subtitle: the CLEAN subtitle still comes along.
        plain = td / 'PlainSubs.mkv'
        _make_media(plain, srt_text=PLAIN_SRT)
        result = _process(plain, cfg, matcher, PROFANE_WORDS)
        assert result['status'] == 'applied', result
        probe = pc.ffprobe(plain)
        assert _titles(probe, 'subtitle') == ['English - CLEAN', 'English'], _titles(probe, 'subtitle')
        assert _extract_sub_texts(plain, 0) == ['Nothing to see here.', 'Move along.']
        assert _report(result)['clean_subtitle']['mask_count'] == 0

        # 1c. Combined pass replaces an existing CLEAN subtitle (and CLEAN audio) instead of duplicating it.
        again = td / 'Again.mkv'
        _make_media(again, srt_text=SRT_WITH_PROFANITY, clean_audio=True,
                    existing_clean_srt='1\n00:00:01,000 --> 00:00:02,000\nstale\n\n')
        result = _process(again, cfg, matcher, PROFANE_WORDS)
        assert result['status'] == 'applied', result
        probe = pc.ffprobe(again)
        assert _titles(probe, 'audio') == ['English - CLEAN', 'English'], _titles(probe, 'audio')
        assert _titles(probe, 'subtitle') == ['English - CLEAN', 'English'], _titles(probe, 'subtitle')
        assert _extract_sub_texts(again, 0) == EXPECTED_CLEAN_CUES

        # 2. No audio detections but the subtitle has matches: subtitle-only clean.
        subs_only = td / 'SubsOnly.mkv'
        _make_media(subs_only, srt_text=SRT_WITH_PROFANITY)
        src_audio = _streams(pc.ffprobe(subs_only), 'audio')
        result = _process(subs_only, cfg, matcher, [])
        assert result['status'] == 'subtitle-only-clean', result
        probe = pc.ffprobe(subs_only)
        assert _titles(probe, 'audio') == ['English'], _titles(probe, 'audio')
        assert [a.get('codec_name') for a in _streams(probe, 'audio')] == [a.get('codec_name') for a in src_audio]
        assert _titles(probe, 'subtitle') == ['English - CLEAN', 'English'], _titles(probe, 'subtitle')
        assert _extract_sub_texts(subs_only, 0) == EXPECTED_CLEAN_CUES
        report = _report(result)
        assert report['clean_subtitle']['subtitles_only'] is True and report['clean_subtitle']['mask_count'] == 5, report
        assert report['mute_ranges'] == [], report
        assert 'subtitle-only clean' in Path(result['report']).read_text(encoding='utf-8')

        # 3. Nothing in either: the file is not remuxed.
        untouched = td / 'Nothing.mkv'
        _make_media(untouched, srt_text=PLAIN_SRT)
        before = untouched.read_bytes()
        result = _process(untouched, cfg, matcher, [])
        assert result['status'] == 'no-detections', result
        assert untouched.read_bytes() == before

        # Dry run: planned masks reported, file untouched.
        dry = td / 'Dry.mkv'
        _make_media(dry, srt_text=SRT_WITH_PROFANITY)
        before = dry.read_bytes()
        result = _process(dry, _pipeline_cfg(td, dry_run=True), matcher, [])
        assert result['status'] == 'dry-run', result
        assert dry.read_bytes() == before
        cs = _report(result)['clean_subtitle']
        assert cs['subtitles_only'] is True and cs['mask_count'] == 5, cs
        assert [(m['original'], m['masked']) for m in cs['masks']][:1] == [('fucking', '*******')], cs
        assert abs(cs['masks'][0]['cue_start'] - 1.0) < 0.05, cs
        assert "'fucking' -> '*******'" in Path(result['report']).read_text(encoding='utf-8')

        # Feature off: CLEAN audio only, exactly as before; subtitle-only matches leave the file alone.
        off_cfg = _pipeline_cfg(td, clean_subtitle={'enabled': False})
        off = td / 'Off.mkv'
        _make_media(off, srt_text=SRT_WITH_PROFANITY)
        result = _process(off, off_cfg, matcher, PROFANE_WORDS)
        assert result['status'] == 'applied', result
        assert _titles(pc.ffprobe(off), 'subtitle') == ['English'], _titles(pc.ffprobe(off), 'subtitle')
        assert 'clean_subtitle' not in _report(result)
        off2 = td / 'Off2.mkv'
        _make_media(off2, srt_text=SRT_WITH_PROFANITY)
        before = off2.read_bytes()
        result = _process(off2, off_cfg, matcher, [])
        assert result['status'] == 'no-detections', result
        assert off2.read_bytes() == before
    assert pc.SUBTITLE_ONLY_STATUS in pc.PLEX_REFRESH_STATUSES
    print('Full pipeline CLEAN subtitle (audio+subs, subtitle-only, untouched, dry run, off): PASS')


def _clear_mp4_track_enabled(path):
    """Clear the "enabled" tkhd flag on every track but the first two (video, audio), the way some
    non-ffmpeg muxers leave subtitle tracks; ffprobe then reports no default subtitle."""
    data = bytearray(path.read_bytes())
    i, n = 0, 0
    while (i := data.find(b'tkhd', i)) >= 0:
        n += 1
        if n > 2:
            data[i + 7] &= 0xFE
        i += 4
    path.write_bytes(bytes(data))


def clean_subtitle_original_flags_validation_tests():
    """Validation refuses a remux that changed an original subtitle's default/forced flags."""
    cfg = pc.deep_merge(pc.DEFAULT_CONFIG, {'clean_subtitle': {'enabled': True}})
    def sub(title, default=0, forced=0):
        return {'codec_type': 'subtitle', 'codec_name': 'subrip', 'tags': {'title': title, 'language': 'eng'},
                'disposition': {'default': default, 'forced': forced}}
    def probe(*subs, fmt='matroska,webm'):
        return {'format': {'format_name': fmt}, 'streams': list(subs)}
    src = probe(sub('English'), sub('English SDH', forced=1))
    pc.validate_clean_subtitle(src, probe(sub('English - CLEAN'), sub('English'), sub('English SDH', forced=1)), cfg)
    for bad in (probe(sub('English - CLEAN'), sub('English', default=1), sub('English SDH', forced=1)),
                probe(sub('English - CLEAN'), sub('English'), sub('English SDH'))):
        try:
            pc.validate_clean_subtitle(src, bad, cfg)
        except RuntimeError as exc:
            assert 'preserved' in str(exc), exc
        else:
            raise AssertionError('changed original subtitle flags were accepted')
    # MP4 with no default original: CLEAN carries the muxer's forced flag; accepted.
    mp4 = 'mov,mp4,m4a,3gp,3g2,mj2'
    pc.validate_clean_subtitle(probe(sub('English'), fmt=mp4), probe(sub('English'), sub('English - CLEAN', default=1), fmt=mp4),
                               pc.deep_merge(cfg, {'clean_subtitle': {'place_first': False}}))
    # ...but not when an original already holds it.
    try:
        pc.validate_clean_subtitle(probe(sub('English', default=1), fmt=mp4),
                                   probe(sub('English - CLEAN', default=1), sub('English', default=1), fmt=mp4), cfg)
    except RuntimeError as exc:
        assert 'default' in str(exc), exc
    else:
        raise AssertionError('a default CLEAN subtitle beside a default original was accepted')
    print('CLEAN subtitle validation keeps original subtitle flags: PASS')


def _track_name(st):
    tags = st.get('tags') or {}
    return tags.get('title') or tags.get('handler_name')


def clean_subtitles_mp4_job_tests(matcher):
    """Subtitles-only job end to end on synthetic MP4/M4V files (mov_text + handler name)."""
    with tempfile.TemporaryDirectory(prefix='censorarr-clean-subs-mp4-') as td, mock.patch.object(pc, 'update_heartbeat'):
        td = Path(td)
        cfg = _clean_subtitle_cfg(td)
        for name in ('Movie.mp4', 'Movie.m4v'):
            movie = td / name
            _make_media(movie, srt_text=SRT_WITH_PROFANITY, clean_audio=True)
            original_cues = _extract_sub_texts(movie, 0)
            src_audio = _streams(pc.ffprobe(movie), 'audio')

            for run in (1, 2):  # the second run replaces the clean subtitle and never reads it as the source
                source_index = [st['index'] for st in _streams(pc.ffprobe(movie), 'subtitle') if _track_name(st) == 'English']
                result = pc.clean_subtitles_file(movie, cfg, matcher)
                assert result['status'] == 'clean-subtitles-applied' and result['masks'] == 5, (name, run, result)
                probe = pc.ffprobe(movie)
                subs = _streams(probe, 'subtitle')
                assert [st.get('codec_name') for st in subs] == ['mov_text', 'mov_text'], (name, run, subs)
                assert [_track_name(st) for st in subs] == ['English - CLEAN', 'English'], (name, run, subs)
                clean = subs[0]
                tags = clean.get('tags') or {}
                assert tags.get('handler_name') == 'English - CLEAN', (name, run, clean)
                assert tags.get('language') == 'eng', (name, run, clean)
                assert not (clean.get('disposition') or {}).get('default'), (name, run, clean)
                assert not (clean.get('disposition') or {}).get('forced'), (name, run, clean)
                assert len(sa.find_clean_subtitle_streams(probe, cfg)) == 1, (name, run)
                assert _extract_sub_texts(movie, 0) == EXPECTED_CLEAN_CUES, (name, run)
                assert _extract_sub_texts(movie, 1) == original_cues, (name, run)
                out_audio = _streams(probe, 'audio')
                assert [_track_name(a) for a in out_audio] == ['English', 'English - CLEAN'], (name, run, out_audio)
                assert [a.get('channels') for a in out_audio] == [a.get('channels') for a in src_audio], out_audio
                assert len(_streams(probe, 'video')) == 1
                # The clean subtitle is never offered as a source on later runs.
                sources = sa.list_sources(movie, probe, cfg)
                assert [x.get('global_index') for x in sources] == [subs[1]['index']], (name, run, sources)
                report = json.loads(pc.report_json_from_txt(result['report']).read_text(encoding='utf-8'))
                assert [report['clean_subtitle']['source']['global_index']] == source_index, (source_index, report['clean_subtitle']['source'])

        # An existing clean subtitle (recognized by handler name) placed elsewhere is replaced, not duplicated.
        other = td / 'Other.mp4'
        _make_media(other, srt_text=SRT_WITH_PROFANITY, existing_clean_srt='1\n00:00:01,000 --> 00:00:02,000\nstale\n\n')
        result = pc.clean_subtitles_file(other, cfg, matcher)
        assert result['status'] == 'clean-subtitles-applied', result
        subs = _streams(pc.ffprobe(other), 'subtitle')
        assert [_track_name(st) for st in subs] == ['English - CLEAN', 'English'], subs
        assert _extract_sub_texts(other, 0) == EXPECTED_CLEAN_CUES
        # MP4 always enables (reports as default) one subtitle track. The original English was not
        # default and stays exactly so; the flag the stale CLEAN subtitle held stays on the CLEAN one.
        assert [bool((st.get('disposition') or {}).get('default')) for st in subs] == [True, False], subs

        # No original subtitle is enabled (a non-ffmpeg muxer) and CLEAN is placed last: the forced
        # flag still goes to CLEAN, never to an original.
        bare = td / 'NoDefault.mp4'
        _make_media(bare, srt_text=SRT_WITH_PROFANITY)
        _clear_mp4_track_enabled(bare)
        assert not any((st.get('disposition') or {}).get('default') for st in _streams(pc.ffprobe(bare), 'subtitle'))
        result = pc.clean_subtitles_file(bare, _clean_subtitle_cfg(td, clean_subtitle={'place_first': False}), matcher)
        assert result['status'] == 'clean-subtitles-applied', result
        subs = _streams(pc.ffprobe(bare), 'subtitle')
        assert [_track_name(st) for st in subs] == ['English', 'English - CLEAN'], subs
        assert [bool((st.get('disposition') or {}).get('default')) for st in subs] == [False, True], subs

        # External SRT beside an MP4 without embedded subtitles: the clean subtitle is the only
        # subtitle track, which the MP4 muxer necessarily marks enabled (reported as default).
        ext = td / 'External.mp4'
        _make_media(ext)
        (td / 'External.en.srt').write_text(SRT_WITH_PROFANITY, encoding='utf-8')
        result = pc.clean_subtitles_file(ext, cfg, matcher)
        assert result['status'] == 'clean-subtitles-applied' and result['masks'] == 5, result
        subs = _streams(pc.ffprobe(ext), 'subtitle')
        assert [_track_name(st) for st in subs] == ['English - CLEAN'] and subs[0].get('codec_name') == 'mov_text', subs
        assert _extract_sub_texts(ext, 0) == EXPECTED_CLEAN_CUES

        # Dry run leaves the MP4 byte-identical.
        dry = td / 'Dry.mp4'
        _make_media(dry, srt_text=SRT_WITH_PROFANITY)
        before = dry.read_bytes()
        result = pc.clean_subtitles_file(dry, _clean_subtitle_cfg(td, dry_run=True), matcher)
        assert result['status'] == 'dry-run' and result['masks'] == 5, result
        assert dry.read_bytes() == before
    print('Subtitles-only CLEAN subtitle job end to end (MP4/M4V mov_text): PASS')


def _review(media, cfg, matcher, words, excluded=None, pass_matcher=True):
    """Analyze in review mode, then apply the review (excluding the given detection indices)."""
    review_cfg = pc.deep_merge(cfg, {'review_mode': {'enabled': True}})
    pending = _process(media, review_cfg, matcher, words)
    assert pending['status'] == 'awaiting-review', pending
    kwargs = {'matcher': matcher} if pass_matcher else {}
    with mock.patch.object(pc, 'update_heartbeat'):
        return pc.apply_report_to_file(media, pending['report'], cfg, excluded or [], **kwargs)


def review_clean_subtitle_tests(matcher):
    """Approving a review adds the CLEAN subtitle in the same remux as CLEAN audio (or alone)."""
    with tempfile.TemporaryDirectory(prefix='censorarr-review-subs-') as td:
        td = Path(td)
        cfg = _pipeline_cfg(td)

        # Approved audio detections: CLEAN audio and CLEAN subtitle together.
        both = td / 'Both.mkv'
        _make_media(both, srt_text=SRT_WITH_PROFANITY)
        original_cues = _extract_sub_texts(both, 0)
        result = _review(both, cfg, matcher, PROFANE_WORDS)
        assert result['status'] == 'applied', result
        probe = pc.ffprobe(both)
        assert _titles(probe, 'audio') == ['English - CLEAN', 'English'], _titles(probe, 'audio')
        assert _titles(probe, 'subtitle') == ['English - CLEAN', 'English'], _titles(probe, 'subtitle')
        assert _extract_sub_texts(both, 0) == EXPECTED_CLEAN_CUES
        assert _extract_sub_texts(both, 1) == original_cues
        report = _report(result)
        assert report['review']['approved_mute_ranges'] == 1, report['review']
        cs = report['clean_subtitle']
        assert cs['subtitles_only'] is False and cs['mask_count'] == 5, cs
        assert result['clean_subtitle_masks'] == 5, result

        # Exclusions apply to audio only: every audio detection excluded, the subtitle is still
        # fully masked, so the approval is a subtitle-only clean.
        excl = td / 'Excluded.mkv'
        _make_media(excl, srt_text=SRT_WITH_PROFANITY)
        src_audio = _streams(pc.ffprobe(excl), 'audio')
        n = len(_report(_process(excl, pc.deep_merge(cfg, {'review_mode': {'enabled': True}}), matcher, PROFANE_WORDS))['detections'])
        assert n >= 1
        result = _review(excl, cfg, matcher, PROFANE_WORDS, excluded=list(range(n)))
        assert result['status'] == 'subtitle-only-clean', result
        probe = pc.ffprobe(excl)
        assert _titles(probe, 'audio') == ['English'], _titles(probe, 'audio')
        assert [a.get('codec_name') for a in _streams(probe, 'audio')] == [a.get('codec_name') for a in src_audio]
        assert _titles(probe, 'subtitle') == ['English - CLEAN', 'English'], _titles(probe, 'subtitle')
        assert _extract_sub_texts(excl, 0) == EXPECTED_CLEAN_CUES
        cs = _report(result)['clean_subtitle']
        assert cs['subtitles_only'] is True and cs['mask_count'] == 5, cs

        # Nothing approved and nothing to mask: file untouched.
        plain = td / 'Plain.mkv'
        _make_media(plain, srt_text=PLAIN_SRT)
        before = plain.read_bytes()
        result = _review(plain, cfg, matcher, [])
        assert result['status'] == 'no-detections', result
        assert plain.read_bytes() == before

        # Feature off: CLEAN audio only, exactly as before (matcher not even needed).
        off_cfg = _pipeline_cfg(td, clean_subtitle={'enabled': False})
        off = td / 'Off.mkv'
        _make_media(off, srt_text=SRT_WITH_PROFANITY)
        result = _review(off, off_cfg, matcher, PROFANE_WORDS, pass_matcher=False)
        assert result['status'] == 'applied', result
        probe = pc.ffprobe(off)
        assert _titles(probe, 'audio') == ['English - CLEAN', 'English'], _titles(probe, 'audio')
        assert _titles(probe, 'subtitle') == ['English'], _titles(probe, 'subtitle')
        assert 'clean_subtitle' not in _report(result)
        off2 = td / 'Off2.mkv'
        _make_media(off2, srt_text=SRT_WITH_PROFANITY)
        before = off2.read_bytes()
        result = _review(off2, off_cfg, matcher, [], pass_matcher=False)
        assert result['status'] == 'no-detections', result
        assert off2.read_bytes() == before
    print('Review apply CLEAN subtitle (audio+subs, exclusions, untouched, off): PASS')


def clean_subtitles_awaiting_review_tests():
    """A subtitles-only job declines a title awaiting review (its remux would invalidate the review)."""
    reason = pc.clean_subtitles_decline_reason({'status': 'awaiting-review', 'report': 'r.txt'})
    assert reason and 'review' in reason.lower(), reason
    assert pc.clean_subtitles_decline_reason(None) is None
    assert pc.clean_subtitles_decline_reason({'status': 'applied'}) is None
    assert pc.clean_subtitles_decline_reason({'status': 'no-detections'}) is None
    print('Clean subtitles job declines titles awaiting review: PASS')


def embedded_clean_subtitle_record_tests(matcher):
    """Normal processing and review apply record an embedded CLEAN subtitle in per-file state."""
    rec = pc.embedded_clean_subtitle_record
    assert rec({'status': 'no-detections', 'report': 'r.txt'}) is None
    assert rec({'status': 'dry-run', 'report': 'r.txt', 'clean_subtitle_masks': 2}) is None
    with tempfile.TemporaryDirectory(prefix='censorarr-embedded-subs-') as td:
        td = Path(td)
        cfg = _pipeline_cfg(td)
        both = td / 'Both.mkv'
        _make_media(both, srt_text=SRT_WITH_PROFANITY)
        result = _process(both, cfg, matcher, PROFANE_WORDS)
        got = rec(result)
        assert got is not None and got['status'] == 'clean-subtitles-applied' and got['masks'] == 5, got
        assert got['report'] == result['report'] and got['time'] > 0, got
        subs_only = td / 'SubsOnly.mkv'
        _make_media(subs_only, srt_text=SRT_WITH_PROFANITY)
        got = rec(_process(subs_only, cfg, matcher, []))
        assert got is not None and got['masks'] == 5, got
        # CLEAN audio applied, but no subtitle to clean: nothing embedded, nothing recorded.
        nosubs = td / 'NoSubs.mkv'
        _make_media(nosubs)
        result = _process(nosubs, cfg, matcher, PROFANE_WORDS)
        assert result['status'] == 'applied' and rec(result) is None, result
        # Review apply embeds it too.
        review = td / 'Review.mkv'
        _make_media(review, srt_text=SRT_WITH_PROFANITY)
        result = _review(review, cfg, matcher, PROFANE_WORDS)
        got = rec(result)
        assert result['status'] == 'applied' and got is not None and got['masks'] == 5, (result, got)
    print('Embedded CLEAN subtitle recorded for backfill: PASS')


def clean_subtitles_start_gate_tests():
    """A gated subtitles-only job waits without blocking other manual jobs or being dropped."""
    with tempfile.TemporaryDirectory(prefix='censorarr-queue-') as td:
        saved = pc.MANUAL_QUEUE
        pc.MANUAL_QUEUE = Path(td) / 'manual_queue.json'
        try:
            queue = [{'id': '1', 'path': '/m/A.mkv', 'mode': 'clean-subtitles'},
                     {'id': '2', 'path': '/m/B.mkv', 'mode': 'clean-subtitles'},
                     {'id': '3', 'path': '/m/C.mkv', 'mode': 'process'}]
            pc.MANUAL_QUEUE.write_text(json.dumps(queue))
            assert pc.pop_manual_job()['id'] == '1'
            assert pc.pop_manual_job(skip_modes={'clean-subtitles'})['id'] == '3'
            assert json.loads(pc.MANUAL_QUEUE.read_text()) == queue  # nothing dropped
            pc.MANUAL_QUEUE.write_text(json.dumps(queue[:2]))
            assert pc.pop_manual_job(skip_modes={'clean-subtitles'}) is None
        finally:
            pc.MANUAL_QUEUE = saved
    # Only the Plex playback rule applies: the processing schedule does not hold these manual jobs.
    outside = {'processing_schedule': {'enabled': True, 'start': '00:00', 'end': '00:00', 'days': []},
               'plex_activity': {'pause_when_streaming': False}}
    assert not integrations.processing_gate(outside)[0]
    assert pc.clean_subtitles_start_gate(outside)[0]
    saved_sessions = integrations.plex_active_sessions
    integrations.plex_active_sessions = lambda _cfg: [{'title': 'Movie', 'state': 'playing'}]
    try:
        playing = {**outside, 'plex_activity': {'pause_when_streaming': True}}
        allowed, gate, extra = pc.clean_subtitles_start_gate(playing)
        assert not allowed and gate == 'plex-active' and extra['sessions'], (allowed, gate, extra)
        integrations.plex_active_sessions = lambda _cfg: [{'title': 'Movie', 'state': 'paused'}]
        assert pc.clean_subtitles_start_gate(playing)[0]
    finally:
        integrations.plex_active_sessions = saved_sessions
    print('Clean subtitles start gate (Plex playback only, no queue stall): PASS')


def clean_subtitles_state_tests():
    """A subtitles-only remux keeps the file's existing completion record valid."""
    rec = {'status': 'clean-subtitles-applied', 'masks': 3}
    # Existing processed entry: status kept, fingerprint follows the remuxed file, result recorded alongside.
    old = {'fingerprint': '1:1', 'config_signature': 'sig', 'status': 'applied', 'report': 'a.txt', 'rating': 'R'}
    new = pc.record_clean_subtitles_state(old, rec, old_fp='1:1', new_fp='2:2', media_type='movie')
    assert new == {**old, 'fingerprint': '2:2', 'clean_subtitle': rec}, new
    # A stale entry (file changed since) is not revalidated.
    new = pc.record_clean_subtitles_state(old, rec, old_fp='9:9', new_fp='2:2', media_type='movie')
    assert new['fingerprint'] == '1:1' and new['clean_subtitle'] == rec, new
    # Never processed: no top-level status (the title still reads as unprocessed in the Library) and
    # no config signature, so the scanner still processes it normally.
    new = pc.record_clean_subtitles_state(None, rec, old_fp='1:1', new_fp='2:2', media_type='movie')
    assert new == {'fingerprint': '2:2', 'media_type': 'movie', 'clean_subtitle': rec}, new

    with tempfile.TemporaryDirectory(prefix='censorarr-marker-') as td:
        media = Path(td) / 'Movie.mkv'
        media.write_bytes(b'before')
        cfg = pc.deep_merge(pc.DEFAULT_CONFIG, {'dry_run': False})
        old_fp = pc.fingerprint(media)
        pc.marker_path(media, cfg).write_text(json.dumps({'files': {media.name: {
            'done': True, 'status': 'applied', 'fingerprint': old_fp, 'features': {'profanity_censoring': {'complete': True}}}}}))
        media.write_bytes(b'after remux')
        os.utime(media, ns=(1, 2))
        assert not pc.marker_matches(media, cfg)
        pc.marker_refresh_after_clean_subtitles(media, cfg, old_fp, rec)
        assert pc.marker_matches(media, cfg)
        entry = pc.marker_load(media, cfg)['files'][media.name]
        assert entry['status'] == 'applied' and entry['features'] == {'profanity_censoring': {'complete': True}}, entry
        assert entry['clean_subtitle'] == rec, entry
        # No marker for an unprocessed file: none is invented.
        other = Path(td) / 'Other.mkv'; other.write_bytes(b'x')
        pc.marker_refresh_after_clean_subtitles(other, cfg, 'nope', rec)
        assert other.name not in pc.marker_load(other, cfg)['files']
    assert 'clean-subtitles-applied' in pc.PLEX_REFRESH_STATUSES and 'applied' in pc.PLEX_REFRESH_STATUSES
    print('Subtitles-only state/marker bookkeeping: PASS')


def mp4_clean_track_metadata_tests():
    """Regression test for MP4 CLEAN-track naming/validation."""
    with tempfile.TemporaryDirectory(prefix='censorarr-mp4-meta-') as td:
        td = Path(td)
        src = td / 'source.mp4'
        out = td / 'output.mp4'
        subprocess.run([
            'ffmpeg','-hide_banner','-loglevel','error','-y',
            '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','0.5','-c:a','aac',str(src)
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cfg = {
            'clean_track': {
                'title': 'English - CLEAN', 'language': 'eng',
                'replace_existing_clean': True, 'codec': 'auto', 'place_clean_first': True, 'make_default': True,
            },
            'safety': {'duration_tolerance_seconds': 2.0},
        }
        src_probe = pc.ffprobe(src)
        seen_progress = []
        pc.remux_with_clean_track(src, out, 0, src_probe, [], cfg, progress_callback=seen_progress.append)
        assert seen_progress and seen_progress[-1] == 100.0, seen_progress
        out_probe = pc.ffprobe(out)
        pc.validate_output(src_probe, out_probe, cfg)
        clean = pc.find_clean_audio_streams(out_probe, 'English - CLEAN')
        assert len(clean) == 1, clean
        clean_stream, clean_rel = clean[0]
        assert clean_rel == 0, clean
        assert bool((clean_stream.get('disposition') or {}).get('default')), clean_stream
        audio = [st for st in out_probe.get('streams', []) if st.get('codec_type') == 'audio']
        assert len(audio) == 2, audio
        assert not bool((audio[1].get('disposition') or {}).get('default')), audio
        tags = clean_stream.get('tags', {}) or {}
        assert str(tags.get('handler_name', '')).strip() == 'English - CLEAN', tags
        print('MP4 CLEAN-first + default + handler_name validation test: PASS')


def _probe(*streams, duration='10.0'):
    return {'streams': [dict(st, index=i) for i, st in enumerate(streams)], 'format': {'duration': duration}}


def _expect_validation_failure(src_probe, out_probe, cfg, **kwargs):
    try:
        pc.validate_output(src_probe, out_probe, cfg, **kwargs)
    except RuntimeError:
        return
    raise AssertionError(f'validation unexpectedly passed: {kwargs} {out_probe}')


def optional_clean_audio_validation_tests():
    """Validation only expects a CLEAN audio track when one was requested."""
    cfg = {'clean_track': {'title': 'English - CLEAN', 'place_clean_first': True, 'make_default': False},
           'safety': {'duration_tolerance_seconds': 2.0}}
    video = {'codec_type': 'video', 'codec_name': 'h264'}
    eng = {'codec_type': 'audio', 'codec_name': 'eac3', 'tags': {'language': 'eng'}}
    clean = {'codec_type': 'audio', 'codec_name': 'ac3', 'tags': {'title': 'English - CLEAN'}}
    sub = {'codec_type': 'subtitle', 'codec_name': 'subrip'}

    # Default behavior unchanged: a CLEAN audio track is required.
    _expect_validation_failure(_probe(video, eng, sub), _probe(video, eng, sub), cfg)
    pc.validate_output(_probe(video, eng, sub), _probe(video, clean, eng, sub), cfg)

    # No CLEAN audio requested: audio streams must come through unchanged.
    pc.validate_output(_probe(video, eng, sub), _probe(video, eng, sub), cfg, expect_clean_audio=False)
    pc.validate_output(_probe(video, clean, eng, sub), _probe(video, clean, eng, sub), cfg, expect_clean_audio=False)
    _expect_validation_failure(_probe(video, eng, sub), _probe(video, clean, eng, sub), cfg, expect_clean_audio=False)
    _expect_validation_failure(_probe(video, clean, eng, sub), _probe(video, eng, sub), cfg, expect_clean_audio=False)
    _expect_validation_failure(_probe(video, clean, eng), _probe(video, eng, clean), cfg, expect_clean_audio=False)
    _expect_validation_failure(_probe(video, eng, sub), _probe(video, eng, sub, duration='20.0'), cfg, expect_clean_audio=False)
    _expect_validation_failure(_probe(video, eng, sub), _probe(eng, sub), cfg, expect_clean_audio=False)
    print('Optional CLEAN audio validation tests: PASS')


def remux_without_clean_audio_tests():
    """A remux asked for no CLEAN audio keeps every audio stream, including an existing CLEAN, as a copy."""
    with tempfile.TemporaryDirectory(prefix='censorarr-remux-no-audio-') as td:
        td = Path(td)
        src = td / 'source.mkv'
        out = td / 'output.mkv'
        subprocess.run([
            'ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
            '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo',
            '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=mono',
            '-map', '0:a', '-map', '1:a', '-t', '0.5', '-c:a', 'aac',
            '-metadata:s:a:0', 'title=English - CLEAN', '-metadata:s:a:0', 'language=eng',
            '-metadata:s:a:1', 'title=English', '-metadata:s:a:1', 'language=eng',
            '-disposition:a:0', 'default', '-disposition:a:1', '0',
            str(src),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cfg = {
            'clean_track': {
                'title': 'English - CLEAN', 'language': 'eng',
                'replace_existing_clean': True, 'codec': 'auto', 'place_clean_first': True, 'make_default': True,
            },
            'safety': {'duration_tolerance_seconds': 2.0},
        }
        src_probe = pc.ffprobe(src)
        pc.remux_clean_tracks(src, out, src_probe, cfg, clean_audio=None)
        out_probe = pc.ffprobe(out)
        pc.validate_output(src_probe, out_probe, cfg, expect_clean_audio=False)
        audio = [st for st in out_probe.get('streams', []) if st.get('codec_type') == 'audio']
        titles = [str((st.get('tags') or {}).get('title', '')) for st in audio]
        assert titles == ['English - CLEAN', 'English'], titles
        assert [st.get('channels') for st in audio] == [2, 1], audio
        assert bool((audio[0].get('disposition') or {}).get('default')), audio
        assert not bool((audio[1].get('disposition') or {}).get('default')), audio
        print('Remux without CLEAN audio keeps existing audio streams unchanged: PASS')


def overall_progress_tests():
    assert pc._overall_progress('preparing', 0) == 0.0
    assert pc._overall_progress('preparing', 100) == 8.0
    assert pc._overall_progress('transcribing', 0) == 8.0
    assert pc._overall_progress('transcribing', 100) == 55.0
    assert pc._overall_progress('rescue', 50) == 67.0
    assert pc._overall_progress('subtitle-assist', 100) == 85.0
    assert pc._overall_progress('remuxing', 100) == 98.0
    assert pc._overall_progress('validating', 100) == 100.0
    assert pc._overall_progress('completed', 0) == 100.0
    print('Dual overall/stage progress mapping tests: PASS')



def heartbeat_tests():
    """Issue #5: dashboard file locks must not terminate transcription."""
    with tempfile.TemporaryDirectory(prefix="censorarr-heartbeat-") as td:
        heartbeat = Path(td) / "heartbeat.json"
        original_path = Path
        real_replace = os.replace

        def heartbeat_path(value, *parts):
            if str(value) == "/config/heartbeat.json":
                return heartbeat
            return original_path(value, *parts)

        with mock.patch.object(pc, "Path", side_effect=heartbeat_path):
            # Normal atomic write, then monotonic progress for the same movie.
            pc.update_heartbeat("transcribing", "movie.mkv", progress=70)
            first = json.loads(heartbeat.read_text(encoding="utf-8"))
            assert first["status"] == "transcribing", first
            assert first["stage_progress"] == 70, first
            pc.update_heartbeat("transcribing", "movie.mkv", progress=20)
            second = json.loads(heartbeat.read_text(encoding="utf-8"))
            assert second["overall_progress"] == first["overall_progress"], second

            # Two Windows sharing violations, followed by a successful swap.
            attempts = []
            def transient_lock(src, dst):
                attempts.append(str(src))
                if len(attempts) <= 2:
                    raise PermissionError(13, "simulated Windows sharing violation")
                return real_replace(src, dst)

            with mock.patch.object(pc.os, "replace", side_effect=transient_lock), \
                 mock.patch.object(pc.time, "sleep") as sleep:
                pc.update_heartbeat("rescue", "movie.mkv", progress=50)
            assert len(attempts) == 3, attempts
            assert sleep.call_count == 2, sleep.call_count
            updated = json.loads(heartbeat.read_text(encoding="utf-8"))
            assert updated["status"] == "rescue", updated
            assert updated["overall_progress"] >= second["overall_progress"], updated

            # A permanently locked destination never propagates an exception.
            before = heartbeat.read_bytes()
            denied_paths = []
            def permanent_lock(src, dst):
                denied_paths.append(str(src))
                raise PermissionError(13, "simulated persistent Windows lock")

            with mock.patch.object(pc.os, "replace", side_effect=permanent_lock), \
                 mock.patch.object(pc.time, "sleep") as sleep, \
                 mock.patch.object(pc.logging, "warning") as warn:
                assert pc.update_heartbeat("validating", "movie.mkv", progress=99) is None
            assert len(denied_paths) == 6, denied_paths
            assert sleep.call_count == 5, sleep.call_count
            assert warn.called, "A failed heartbeat write must be logged"
            assert heartbeat.read_bytes() == before, "Old heartbeat must remain intact"
            assert attempts[0] != denied_paths[0], "Every update needs its own temporary file"
            assert not list(Path(td).glob("*.tmp")), "No temporary heartbeat files may remain"
    print("Windows heartbeat locking/retry/nonfatal/atomic-cleanup tests: PASS")


def precision_alignment_tests():
    cfg = {
        'profanity': {'padding_before_ms': 120, 'padding_after_ms': 160},
        'precision_alignment': {
            'enabled': True, 'padding_before_ms': 100, 'padding_after_ms': 100,
            'edge_search_ms': 0, 'neighbor_guard_ms': 10,
            'energy_threshold_ratio': .22, 'frame_ms': 5,
        },
    }
    det = pc.Detection(start=1.00, end=1.40, text='test', matched_id='test', severity=3, source='normal')
    words = [
        {'start': .60, 'end': .95, 'word': 'previous', 'probability': .9},
        {'start': 1.00, 'end': 1.40, 'word': 'test', 'probability': .9},
        {'start': 1.45, 'end': 1.80, 'word': 'next', 'probability': .9},
    ]
    ranges = pc.merge_mute_ranges([det], cfg, words=words)
    assert len(ranges) == 1, ranges
    # 100 ms padding would normally reach .90 and 1.50. Neighbor guards keep it out of adjacent words.
    assert ranges[0][0] >= .96 - 1e-6, ranges
    assert ranges[0][1] <= 1.44 + 1e-6, ranges
    legacy = {'profanity': {'padding_before_ms': 120, 'padding_after_ms': 160}, 'precision_alignment': {'enabled': False}}
    lr = pc.merge_mute_ranges([det], legacy)
    assert abs(lr[0][0] - .88) < .001 and abs(lr[0][1] - 1.56) < .001, lr
    print('Precision mute neighbor-protection + legacy fallback tests: PASS')


def schedule_tests():
    cfg = {'processing_schedule': {'enabled': True, 'start': '23:00', 'end': '06:00', 'days': [0]}}
    # Monday 23:30 should be in; Tuesday 01:00 belongs to Monday's overnight window; Tuesday 07:00 is out.
    mon = time.struct_time((2026,8,17,23,30,0,0,229,-1))
    tue_early = time.struct_time((2026,8,18,1,0,0,1,230,-1))
    tue_late = time.struct_time((2026,8,18,7,0,0,1,230,-1))
    assert integrations.schedule_allows_now(cfg, mon)[0]
    assert integrations.schedule_allows_now(cfg, tue_early)[0]
    assert not integrations.schedule_allows_now(cfg, tue_late)[0]
    print('Overnight processing-schedule test: PASS')



def media_file_readability_tests():
    with tempfile.TemporaryDirectory() as td:
        media = Path(td) / "sample.mkv"
        media.write_bytes(b"x")
        ok, detail = pc.media_file_readable(media)
        assert ok is True and detail == "", (ok, detail)
        sig = pc.runtime_identity_signature()
        assert isinstance(sig, str) and sig, sig


def media_preflight_tests():
    with tempfile.TemporaryDirectory() as td:
        movies = Path(td) / "movies"
        movies.mkdir()
        cfg = pc.deep_merge(pc.DEFAULT_CONFIG, {
            "media_roots": [str(movies)],
            "tv": {"enabled": False},
            "dry_run": True,
        })
        result = pc.media_access_preflight(cfg)
        assert result["ok"], result
        assert result["roots"][0]["readable"] is True, result


def tv_tests():
    cfg = {
        'media_roots': ['/media'],
        'rating_filter': {'enabled': True, 'minimum': 'PG-13'},
        'tv': {'enabled': True, 'media_roots': ['/tv'], 'rating_filter': {'enabled': True, 'minimum': 'TV-14'}},
    }
    assert pc.media_type_for(Path('/tv/Example/Season 01/Example.S01E01.mkv'), cfg) == 'episode'
    assert pc.media_type_for(Path('/media/Example (2026)/Example.mkv'), cfg) == 'movie'
    old = pc.plex_rating_for
    try:
        pc.plex_rating_for = lambda media, _cfg: ('TV-PG', 'test') if str(media).startswith('/tv/') else ('PG-13', 'test')
        assert pc.rating_decision(Path('/tv/Example/Season 01/E01.mkv'), cfg)[0] == 'skip'
        pc.plex_rating_for = lambda media, _cfg: ('TV-14', 'test') if str(media).startswith('/tv/') else ('PG-13', 'test')
        assert pc.rating_decision(Path('/tv/Example/Season 01/E01.mkv'), cfg)[0] == 'process'
        assert pc.rating_decision(Path('/media/Example.mkv'), cfg)[0] == 'process'
    finally:
        pc.plex_rating_for = old
    old_series = integrations.bazarr_series
    try:
        integrations.bazarr_series = lambda _cfg, force=False: [{'_mapped_path':'/tv/Example','sonarrSeriesId':42,'title':'Example'}]
        hit = integrations.bazarr_series_for_episode(Path('/tv/Example/Season 01/E01.mkv'), cfg)
        assert hit and hit['sonarrSeriesId'] == 42
    finally:
        integrations.bazarr_series = old_series
    print('TV library/rating/Bazarr-series mapping tests: PASS')


def sonarr_episode_join_tests():
    cfg = {'arr_integrations': {'sonarr': {'enabled': True, 'url': 'http://sonarr', 'api_key': 'x',
            'path_mappings': [{'from': '/volume1/TV Shows', 'to': '/tv'}]}}}
    old_req = integrations._arr_request
    old_series = integrations.sonarr_series
    try:
        def fake_req(_cfg, name, path, timeout=30):
            assert name == 'sonarr'
            if path.startswith('/api/v3/episode?'):
                return [{'id': 1, 'seasonNumber': 1, 'episodeNumber': 2, 'title': 'Test Episode',
                         'hasFile': True, 'episodeFileId': 10}]
            if path.startswith('/api/v3/episodefile?'):
                return [{'id': 10, 'path': '/volume1/TV Shows/Test Show/Season 01/Test.S01E02.mkv',
                         'size': 1234, 'quality': {'quality': {'name': 'WEBDL-1080p'}}}]
            raise AssertionError(path)
        integrations._arr_request = fake_req
        integrations.sonarr_series = lambda _cfg, force=False: [{'id': 42, 'path': '/volume1/TV Shows/Test Show'}]
        eps = integrations.sonarr_episodes(cfg, 42)
        assert len(eps) == 1, eps
        ef = eps[0].get('episodeFile') or {}
        assert ef.get('_mapped_file') == '/tv/Test Show/Season 01/Test.S01E02.mkv', ef
        assert ef.get('quality', {}).get('quality', {}).get('name') == 'WEBDL-1080p', ef
        print('Sonarr episode/episode-file path join test: PASS')
    finally:
        integrations._arr_request = old_req
        integrations.sonarr_series = old_series


def main():
    data_path = Path('/config/en.json') if Path('/config/en.json').exists() else (Path('/app/en.json') if Path('/app/en.json').exists() else Path(__file__).resolve().parent.parent / 'en.json')
    matcher = pc.ProfanityMatcher(data_path, 3, 4)
    profanity_tests(matcher)
    mute_filter_tests()
    subtitle_tests(matcher)
    clean_subtitle_mask_tests(matcher)
    clean_subtitle_mask_style_tests(matcher)
    clean_subtitle_config_tests()
    clean_subtitles_job_tests(matcher)
    clean_subtitles_progress_tests(matcher)
    ffmpeg_progress_stderr_test()
    clean_subtitle_placement_tests(matcher)
    clean_subtitles_mp4_job_tests(matcher)
    clean_subtitle_original_flags_validation_tests()
    clean_subtitles_state_tests()
    clean_subtitles_start_gate_tests()
    embedded_clean_subtitle_record_tests(matcher)
    clean_subtitles_awaiting_review_tests()
    pipeline_clean_subtitle_tests(matcher)
    review_clean_subtitle_tests(matcher)
    mp4_clean_track_metadata_tests()
    optional_clean_audio_validation_tests()
    remux_without_clean_audio_tests()
    overall_progress_tests()
    heartbeat_tests()
    precision_alignment_tests()
    schedule_tests()
    media_file_readability_tests()
    media_preflight_tests()
    tv_tests()
    sonarr_episode_join_tests()
    print('Censorarr v%s self-test: ALL PASS' % pc.VERSION)


if __name__ == '__main__':
    main()
