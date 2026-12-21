"""Create a standalone, frame-aligned review MP4 from a verified clip manifest.

This is an offline review export, not a Plex stream splicer or parental approval.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
from contextlib import ExitStack, contextmanager
from fractions import Fraction
from pathlib import Path

import video_censor as video


def validate_manifest(source, manifest, ffprobe, cancelled):
    report=json.loads(manifest.read_text(encoding="utf-8"))
    if not report.get("complete") or report.get("schema")!=video.SCHEMA:
        raise ValueError("A complete supported video manifest is required")
    initial=video._stat(source)
    if video.digest_file(source,cancelled)!=report["source_sha256"]:
        raise ValueError("Source checksum does not match manifest")
    info,pts=video.probe(source,ffprobe)
    if any(info[k]!=report["video"][k] for k in ("width","height","fps","time_base","first_pts","frame_count")):
        raise ValueError("Source video timing or dimensions do not match manifest")
    clips=sorted(report["clips"],key=lambda c:c["start_frame"])
    if not clips:
        raise ValueError("No replacement clips in this manifest; no censored preview can be generated")
    masks={int(i):boxes for i,boxes in report["masks"].items()}
    if len(masks)!=len(report["masks"]) or any(not boxes or i<0 or i>=len(pts) for i,boxes in masks.items()):
        raise ValueError("Invalid manifest mask intervals")
    gap=report.get("clip_gap_frames",0)
    if type(gap) is not int or not 0<=gap<=round(5*float(Fraction(info["fps"]))):
        raise ValueError("Invalid replacement clip merge gap")
    if [(c["start_frame"],c["end_frame_exclusive"]) for c in clips]!=video.render_windows(video.spans(masks),gap):
        raise ValueError("Replacement clips do not exactly cover the recorded mask intervals")
    verified=[]
    for c in clips:
        video._check(cancelled)
        start,end=c["start_frame"],c["end_frame_exclusive"]
        name=c["file"]
        if not re.fullmatch(r"clip-\d{9,}\.mp4",name) or name!=f"clip-{start:09d}.mp4":
            raise ValueError("Invalid replacement clip filename")
        path=(manifest.parent/name).resolve(strict=True)
        if path.parent!=manifest.parent or path==source:
            raise ValueError("Replacement clip is outside its manifest directory")
        if c["start_pts"]!=pts[start] or c["end_pts_exclusive"]!=(pts[end] if end<len(pts) else None):
            raise ValueError("Replacement clip does not match source timestamps")
        stat=video._stat(path)
        if video.digest_file(path,cancelled)!=c["sha256"]:
            raise ValueError(f"Replacement clip checksum failed: {name}")
        actual,_=video.probe(path,ffprobe)
        if any(actual[k]!=info[k] for k in ("width","height","fps")) or actual["frame_count"]!=end-start:
            raise ValueError(f"Replacement clip timing or dimensions failed: {name}")
        verified.append((start,end,path,stat,c["sha256"]))
    return info,initial,verified,report["source_sha256"]


@contextmanager
def preview_encoder(path, source, info, ffmpeg, ffprobe, mode):
    audio_info=json.loads(video._run([ffprobe,"-v","error","-select_streams","a:0",
                         "-show_entries","stream=index","-of","json",str(source)]))
    audio=bool(audio_info.get("streams"))
    cmd=[ffmpeg,"-nostdin","-v","error","-y","-copyts","-f","rawvideo","-pix_fmt","bgr24",
         "-s",f'{info["width"]}x{info["height"]}',"-r",info["fps"],"-i","-"]
    duration=Fraction(info["frame_count"])/Fraction(info["fps"])
    if audio:
        origin=info["first_pts"]*Fraction(info["time_base"])
        cmd+=["-itsoffset",f"{-float(origin):.9f}","-i",str(source),
              "-map","0:v:0","-map","1:a:0","-af","atrim=start=0",
              "-c:a","aac","-b:a","192k","-t",f"{float(duration):.9f}"]
    else:
        cmd+=["-map","0:v:0","-an"]
    codec=(["-c:v","h264_nvenc","-preset","p4","-rc","vbr","-cq","19","-b:v","0"]
           if mode=="nvenc" else ["-c:v","libx264","-preset","veryfast","-crf","18"])
    cmd+=codec+["-pix_fmt","yuv420p","-movflags","+faststart",str(path)]
    with tempfile.TemporaryFile() as errors:
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=errors,creationflags=video.CREATE_FLAGS)
        try:
            yield proc.stdin
            proc.stdin.close()
            if proc.wait():
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors="replace")[-2000:])
        finally:
            video._stop(proc)
            if not proc.stdin.closed:
                proc.stdin.close()


def create_preview(source,manifest,output,*,encoder="cpu",ffmpeg="ffmpeg",ffprobe="ffprobe",
                   progress=lambda phase,done,total:None,cancelled=lambda:False):
    source=Path(source).resolve(strict=True)
    manifest=Path(manifest).resolve(strict=True)
    output=Path(output).resolve()
    if output.suffix.lower()!=".mp4" or output.exists() or output in (source,manifest):
        raise ValueError("Choose a new .mp4 output path; existing files are never overwritten")
    if encoder not in ("cpu","nvenc"):
        raise ValueError("Invalid preview encoder")
    output.parent.mkdir(parents=True,exist_ok=True)
    progress("verifying_preview_inputs",0,0)
    info,initial,clips,source_digest=validate_manifest(source,manifest,ffprobe,cancelled)
    total=info["frame_count"]
    width,height=info["width"],info["height"]
    with tempfile.TemporaryDirectory(prefix=".preview-",dir=output.parent) as tmp:
        stage=Path(tmp)/"preview.mp4"
        count=0
        current=iter(clips)
        clip=next(current,None)
        frames=None
        progress("creating_preview",0,total)
        with video.decoded(source,width,height,ffmpeg) as original, preview_encoder(
                stage,source,info,ffmpeg,ffprobe,encoder) as writer, ExitStack() as active:
            for i,frame in enumerate(original):
                video._check(cancelled)
                if i>=total:
                    raise RuntimeError("Source decoded more frames than expected")
                if clip:
                    start,end,path,_,_=clip
                    if i==start:
                        frames=active.enter_context(video.decoded(path,width,height,ffmpeg))
                    if start<=i<end:
                        replacement=next(frames,None)
                        if replacement is None:
                            raise RuntimeError("Replacement clip ended early")
                        frame=replacement
                    if i==end-1:
                        if next(frames,None) is not None:
                            raise RuntimeError("Replacement clip contains unexpected extra frames")
                        active.close()
                        clip=next(current,None)
                writer.write(frame.tobytes())
                count+=1
                if i%30==0:
                    progress("creating_preview",count,total)
            if clip is not None or count!=total:
                raise RuntimeError("Incomplete preview; refusing to publish")
        progress("verifying_preview",total,total)
        actual,_=video.probe(stage,ffprobe)
        if any(actual[k]!=info[k] for k in ("width","height","fps","frame_count")):
            raise RuntimeError("Preview timing or dimensions do not match source")
        if video._stat(source)!=initial or video.digest_file(source,cancelled)!=source_digest:
            raise RuntimeError("Source changed during preview")
        for _,_,path,stat,digest in clips:
            if video._stat(path)!=stat or video.digest_file(path,cancelled)!=digest:
                raise RuntimeError("A replacement clip changed during preview")
        video._check(cancelled)
        # Same-filesystem hardlink publishes only complete files and fails if the
        # destination already exists (even if created by another process).
        os.link(stage,output)
    progress("preview_complete",total,total)
    return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("--manifest",required=True)
    parser.add_argument("--output",required=True)
    parser.add_argument("--encoder",choices=["cpu","nvenc"],default="cpu")
    args=parser.parse_args()
    print(create_preview(args.source,args.manifest,args.output,encoder=args.encoder,
                         progress=lambda phase,done,total: print(phase,done,total,flush=True)))


if __name__=="__main__":
    main()
