"""Re-render saved masks as fewer clips, without running the AI again."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import tempfile
import time
from fractions import Fraction
from pathlib import Path

import video_censor as video


def repack(source, manifest, cache, *, gap_seconds=1.0, encoder="cpu",
           ffmpeg="ffmpeg", ffprobe="ffprobe", progress=lambda phase,done,total:None,
           cancelled=lambda:False):
    if not 0<=gap_seconds<=5 or encoder not in ("cpu","nvenc"):
        raise ValueError("Invalid render settings")
    started=time.perf_counter()
    source=Path(source).resolve(strict=True)
    manifest=Path(manifest).resolve(strict=True)
    cache=Path(cache).resolve()
    cache.mkdir(parents=True,exist_ok=True)
    raw=manifest.read_bytes()
    report=json.loads(raw)
    if report.get("schema")!=video.SCHEMA or not report.get("complete"):
        raise ValueError("A complete supported manifest is required")
    initial=video._stat(source)
    progress("verifying_source",0,0)
    source_hash=video.digest_file(source,cancelled)
    if source_hash!=report["source_sha256"]:
        raise ValueError("Source checksum does not match manifest")
    info,pts=video.probe(source,ffprobe)
    if any(info[k]!=report["video"][k] for k in ("width","height","fps","time_base","first_pts","frame_count")):
        raise ValueError("Video timing or dimensions do not match manifest")
    fps=Fraction(info["fps"])
    tb=Fraction(info["time_base"])
    total=len(pts)
    masks={}
    for i,boxes in report["masks"].items():
        index=int(i)
        if index in masks or not 0<=index<total or not boxes:
            raise ValueError("Invalid mask frame in manifest")
        for box in boxes:
            if len(box)!=4 or not all(math.isfinite(x) and 0<=x<=1 for x in box) or not (box[0]<box[2] and box[1]<box[3]):
                raise ValueError("Invalid mask coordinates")
        masks[index]=boxes
    if not masks:
        raise ValueError("No masks to render")
    gap=round(gap_seconds*float(fps))
    intervals=video.render_windows(video.spans(masks),gap)
    style=report["options"]["style"]
    if style not in ("blur","soft-blur","pixelate","black"):
        raise ValueError("Unknown source mask style")
    key=hashlib.sha256(json.dumps(["repack-v1",hashlib.sha256(raw).hexdigest(),gap,encoder]).encode()).hexdigest()
    dest=cache/key
    if dest.exists():
        raise ValueError(f"Repacked output already exists: {dest}")
    clips=[]
    rendering_started=time.perf_counter()
    with tempfile.TemporaryDirectory(prefix=".repack-",dir=cache) as tmp:
        stage=Path(tmp)/"entry"
        stage.mkdir()
        for start,end in intervals:
            video._check(cancelled)
            name=f"clip-{start:09d}.mp4"
            count=0
            with video.decoded_window(source,info,pts,start,end,ffmpeg) as frames, video.encoder(
                    stage/name,info,ffmpeg,encoder) as writer:
                for i,frame in enumerate(frames,start):
                    video._check(cancelled)
                    writer.write(video.obscure(frame,masks.get(i,[]),style).tobytes())
                    count+=1
                    if i%30==0:
                        progress("repacking",i+1,total)
            actual,_=video.probe(stage/name,ffprobe)
            if count!=end-start or actual["frame_count"]!=count or any(actual[k]!=info[k] for k in ("width","height","fps")):
                raise RuntimeError("Invalid repacked clip frame count or timing")
            clips.append({"file":name,"sha256":video.digest_file(stage/name,cancelled),
                          "start_frame":start,"end_frame_exclusive":end,"start_pts":pts[start],
                          "end_pts_exclusive":pts[end] if end<total else None,
                          "start_seconds":float((pts[start]-pts[0])*tb),
                          "duration_seconds":float(Fraction(count)/fps)})
        if video._stat(source)!=initial or video.digest_file(source,cancelled)!=source_hash:
            raise RuntimeError("Source changed during repack")
        video._check(cancelled)
        report.update({"source_stat":initial,"video":info,"clips":clips,"masks":masks,
                       "masked_frames":len(masks),"clip_gap_frames":gap,"render_mode":"seek",
                       "render_decoded_frames":sum(b-a for a,b in intervals),
                       "replacement_encoder":encoder,"video_decoder":"cpu",
                       "reviewed":False,"splice_ready":False,"repacked_from":manifest.parent.name,
                       "repack_seconds":round(time.perf_counter()-started,3)})
        report["options"]=dict(report["options"],clip_gap_seconds=gap_seconds,encoder=encoder,
                               render_mode="seek",decoder="cpu")
        report["timings_seconds"]={"detect_and_track":0,"render_and_verify":round(time.perf_counter()-rendering_started,3),
                                   "total_before_publish":round(time.perf_counter()-started,3)}
        report["scan_profile"]={"reused_masks":True,"inference_calls":0,"inference_images":0}
        report["scan_fps"]=None
        (stage/"manifest.json").write_text(json.dumps(report,separators=(",",":"),allow_nan=False),encoding="utf-8")
        stage.rename(dest)
    progress("complete",total,total)
    return dest/"manifest.json"


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source")
    p.add_argument("--manifest",required=True)
    p.add_argument("--cache",required=True)
    p.add_argument("--gap-seconds",type=float,default=1.0)
    p.add_argument("--encoder",choices=["cpu","nvenc"],default="cpu")
    args=p.parse_args()
    print(repack(args.source,args.manifest,args.cache,gap_seconds=args.gap_seconds,encoder=args.encoder,
                 progress=lambda phase,done,total:print(phase,done,total,flush=True)))


if __name__=="__main__":
    main()
