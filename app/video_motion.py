"""Overlapping tile inference and bounded bidirectional optical-flow tracking."""
from collections import deque
import math


def intersection(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))


def area(a):
    return max(0,a[2]-a[0])*max(0,a[3]-a[1])


def similar(a, b):
    intr = intersection(a,b)
    return intr > 0 and (intr / max(area(a)+area(b)-intr, 1e-9) >= .40
                         or intr / max(min(area(a),area(b)), 1e-9) >= .80)


def enclosing(a,b):
    return min(a[0],b[0]), min(a[1],b[1]), max(a[2],b[2]), max(a[3],b[3])


def merge_regions(items):
    """Combine duplicate detections on the SAME frame, never across time."""
    out=[]
    for label, box in items:
        for i,(old_label, old_box) in enumerate(out):
            if old_label==label and similar(box,old_box):
                out[i]=(label,enclosing(box,old_box))
                break
        else:
            out.append((label,box))
    return out


def tiles(width, height, overlap=.25):
    """Global view plus overlapping near-square crops covering every pixel."""
    side=min(width,height)
    if side == max(width,height):
        return [(0,0,width,height)]
    def starts(length):
        if length<=side:
            return [0]
        count=math.ceil((length-side)/(side*(1-overlap)))
        return [round(i*(length-side)/count) for i in range(count+1)]
    return [(0,0,width,height)]+[(x,y,x+side,y+side)
        for y in starts(height) for x in starts(width)]


def detect_tiled(detector, frame, options, normalize, cancelled=lambda:False):
    h,w=frame.shape[:2]
    output=[]
    regions=tiles(w,h)
    size=options.batch_size
    for i in range(0,len(regions),size):
        if cancelled():
            raise InterruptedError("Video processing cancelled")
        group=regions[i:i+size]
        crops=[frame[y:b,x:r].copy() for x,y,r,b in group]
        detections=(detector.detect_batch(crops,batch_size=size) if size>1
                    else [detector.detect(crops[0])])
        if len(detections)!=len(group):
            raise RuntimeError("Model returned the wrong number of batch detections")
        for (x,y,r,b),detected in zip(group,detections):
            for label, box in normalize(detected,r-x,b-y,options):
                x1,y1,x2,y2=box
                output.append((label,((x+x1*(r-x))/w,(y+y1*(b-y))/h,
                                      (x+x2*(r-x))/w,(y+y2*(b-y))/h)))
    return merge_regions(output)


def detect_frame(detector, frame, options, normalize, cancelled=lambda:False):
    """Optional exposure augmentation; infer on both views, render originals."""
    def run(image):
        if cancelled():
            raise InterruptedError("Video processing cancelled")
        if options.tiles:
            return detect_tiled(detector,image,options,normalize,cancelled)
        h,w=image.shape[:2]
        return normalize(detector.detect(image),w,h,options)
    result=run(frame)
    enhanced=frame
    if options.low_light:
        import cv2
        import numpy as np
        lut=np.rint(255*(np.arange(256,dtype=np.float32)/255)**.55).astype(np.uint8)
        enhanced=cv2.LUT(frame,lut)
        result=merge_regions(result+run(enhanced))
    if options.rotated_detection:
        import cv2
        # Rotated views help detect sideways poses. Map all coordinates back
        # to the original orientation before tracking and rendering.
        clockwise=run(cv2.rotate(enhanced,cv2.ROTATE_90_CLOCKWISE))
        counter=run(cv2.rotate(enhanced,cv2.ROTATE_90_COUNTERCLOCKWISE))
        result=merge_regions(result+
            [(label,(b[1],1-b[2],b[3],1-b[0])) for label,b in clockwise]+
            [(label,(1-b[3],b[0],1-b[1],b[2])) for label,b in counter])
    return result


def gray_frame(frame):
    import cv2
    h,w=frame.shape[:2]
    scale=min(1.,640/max(w,h))
    return cv2.cvtColor(cv2.resize(frame,(max(2,round(w*scale)),max(2,round(h*scale))),
                                  interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2GRAY)


def shot_cut(a,b):
    import cv2
    return cv2.mean(cv2.absdiff(a,b))[0] > 44


def flow_box(a,b,box):
    """Propagate only when sufficient local features survive forward/backward
    consistency checks. Re-detection resets drift. Never bridge a hard cut."""
    import cv2
    import numpy as np
    if shot_cut(a,b):
        return None
    h,w=a.shape
    x1,y1,x2,y2=box
    l,t,r,d=int(x1*w),int(y1*h),math.ceil(x2*w),math.ceil(y2*h)
    mask=np.zeros_like(a)
    mask[max(0,t):min(h,d),max(0,l):min(w,r)]=255
    pts=cv2.goodFeaturesToTrack(a,maxCorners=30,qualityLevel=.01,minDistance=3,mask=mask)
    if pts is None or len(pts)<3:
        return None
    q,s,_=cv2.calcOpticalFlowPyrLK(a,b,pts,None,winSize=(21,21),maxLevel=3)
    if q is None or s is None:
        return None
    back,s2,_=cv2.calcOpticalFlowPyrLK(b,a,q,None,winSize=(21,21),maxLevel=3)
    if back is None or s2 is None:
        return None
    p=pts.reshape(-1,2); q=q.reshape(-1,2); back=back.reshape(-1,2)
    valid=(s.ravel()==1)&(s2.ravel()==1)&(np.linalg.norm(back-p,axis=1)<1.5)&np.isfinite(q).all(axis=1)
    if int(valid.sum())<3 or valid.mean()<.45:
        return None
    p,q=p[valid],q[valid]
    delta=np.median(q-p,axis=0)
    if np.linalg.norm(delta)>max(16,.75*max(r-l,d-t)):
        return None
    residual=np.linalg.norm((q-p)-delta,axis=1)
    if np.median(residual)>max(2.,.15*min(r-l,d-t)):
        return None
    pc=np.median(p,axis=0); qc=np.median(q,axis=0)
    p_dist=np.linalg.norm(p-pc,axis=1)
    q_dist=np.linalg.norm(q-qc,axis=1)
    usable=p_dist>3
    scale=float(np.median(q_dist[usable]/p_dist[usable])) if usable.sum()>=3 else 1.
    scale=min(1.20,max(.85,scale))
    cx=((x1+x2)/2*w-pc[0])*scale+qc[0]
    cy=((y1+y2)/2*h-pc[1])*scale+qc[1]
    hw=(x2-x1)*w*scale/2; hh=(y2-y1)*h*scale/2
    out=(max(0.,(cx-hw)/w),max(0.,(cy-hh)/h),min(1.,(cx+hw)/w),min(1.,(cy+hh)/h))
    return tuple(float(v) for v in out) if area(out)>0 else None


class MotionMasks:
    """Streaming, bounded-memory motion tracking, seeded by detector anchors.
    Propagates backward through recent frames and forward until another
    detection, a cut, loss of features, or the configured frame limit.
    """
    def __init__(self, max_frames=18, flow=flow_box, to_gray=gray_frame):
        self.max_frames=max_frames
        self.flow=flow
        self.to_gray=to_gray
        self.history=deque(maxlen=max_frames)
        self.active=[]
        self.masks={}
        self.direct={}

    @staticmethod
    def matches(items,label,box):
        return any(l==label and similar(b,box) for l,b in items)

    def add(self,i,frame,hits):
        gray=self.to_gray(frame)
        hits=merge_regions(hits)
        # Only propagate tracks across adjacent frames with usable evidence.
        propagated=[]
        if self.history:
            old=self.history[-1][1]
            for label, box, anchor in self.active:
                if i-anchor>self.max_frames:
                    continue
                new=self.flow(old,gray,box)
                if new is not None and not self.matches(hits,label,new):
                    propagated.append((label,new,anchor))
        self.active=propagated+[(l,b,i) for l,b in hits]
        current=merge_regions(hits+[(l,b) for l,b,_ in propagated])
        if current:
            self.masks[i]=current
        if hits:
            self.direct[i]=hits
        # Refine the leading edge using local image motion, not a static hold.
        for label,box in hits:
            before=gray
            for j,old in reversed(self.history):
                new=self.flow(before,old,box)
                if new is None or self.matches(self.direct.get(j,[]),label,new):
                    break
                prior=self.masks.get(j,[])
                if not self.matches(prior,label,new):
                    self.masks[j]=merge_regions(prior+[(label,new)])
                # Existing matching forward mask wins; don't inflate from
                # different historical estimates on this same frame.
                box,before=new,old
        self.history.append((i,gray))
        # The image history is bounded; direct detections only needed inside it.
        if self.history:
            self.direct.pop(i-self.max_frames-1,None)

    def result(self):
        return {int(i):[tuple(float(v) for v in b) for _,b in items] for i,items in sorted(self.masks.items())}
