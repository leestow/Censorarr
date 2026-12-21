"""Optional acceleration retaining the pinned NudeNet 3.4.2 preprocessing and NMS."""
import time
import numpy as np


def filter_predictions(output):
    """Skip candidates NudeNet would discard before its Python per-box loop.

    Keep order, values and all classes unchanged. The upstream postprocessor
    squeezes singleton dimensions, so pad a lone candidate with a zero column.
    """
    value=np.asarray(output)
    if value.ndim!=3 or value.shape[:2]!=(1,22):
        raise RuntimeError(f"Unexpected NudeNet output shape: {value.shape}")
    candidates=value[:,:,np.max(value[0,4:,:],axis=0)>=.2]
    if candidates.shape[2]<2:
        candidates=np.pad(candidates,((0,0),(0,0),(0,2-candidates.shape[2])))
    return candidates


def low_confidence_predictions(output, metadata, resolution, threshold):
    """Opt-in lower score floor; upstream NudeNet NMS discards scores <= .25."""
    import cv2
    from nudenet.nudenet import __labels as labels
    value=np.asarray(output)
    if value.ndim!=3 or value.shape[:2]!=(1,22):
        raise RuntimeError(f"Unexpected NudeNet output shape: {value.shape}")
    rows=value[0].T
    scores=np.max(rows[:,4:],axis=1)
    selected=np.flatnonzero(np.isfinite(scores)&(scores>=threshold))
    _,_,_,xpad,ypad,w,h=metadata
    boxes=[]; conf=[]; classes=[]
    for i in selected:
        cx,cy,bw,bh=map(float,rows[i,:4])
        if not all(np.isfinite([cx,cy,bw,bh])) or bw<=0 or bh<=0:
            continue
        x=max(0.,min((cx-bw/2)*(w+xpad)/resolution,w))
        y=max(0.,min((cy-bh/2)*(h+ypad)/resolution,h))
        bw=min(bw*(w+xpad)/resolution,w-x)
        bh=min(bh*(h+ypad)/resolution,h-y)
        if bw<=0 or bh<=0:
            continue
        boxes.append([x,y,bw,bh])
        conf.append(float(scores[i]))
        classes.append(int(np.argmax(rows[i,4:])))
    if not boxes:
        return []
    inds=cv2.dnn.NMSBoxes(boxes,conf,threshold,.45)
    return [{"class":labels[classes[int(i)]],"score":conf[int(i)],
             "box":[int(v) for v in boxes[int(i)]]} for i in np.asarray(inds).reshape(-1)]


def prepare_batch(images,resolution):
    """Equivalent to NudeNet 3.4.2 _read_image for 8-bit BGR video frames.

    The upstream RGBA2BGR transform on three-channel input and its blob's
    swapRB cancel each other. Preserve its top-left anchored square padding,
    INTER_LINEAR resize, float32 normalization and metadata.
    """
    import cv2
    inputs=np.empty((len(images),3,resolution,resolution),dtype=np.float32)
    metadata=[]
    for i,image in enumerate(images):
        if image.ndim!=3 or image.shape[2]!=3 or image.dtype!=np.uint8:
            raise ValueError("Fast video preprocessing requires uint8 BGR frames")
        h,w=image.shape[:2]
        side=max(h,w)
        metadata.append((None,side/w,side/h,side-w,side-h,w,h))
        factor=side//resolution
        # For an odd integer downsample, linear interpolation lands exactly
        # on pixel centers. Sample those centers before padding, avoiding a
        # full-sized square allocation for wide video frames.
        if side%resolution==0 and factor%2==1:
            sampled=image[factor//2::factor,factor//2::factor]
            sh,sw=sampled.shape[:2]
            inputs[i].fill(0)
            np.multiply(sampled.transpose(2,0,1),np.float32(1/255),
                        out=inputs[i,:,:sh,:sw],dtype=np.float32)
        else:
            padded=(cv2.copyMakeBorder(image,0,side-h,0,side-w,cv2.BORDER_CONSTANT)
                    if h!=w else image)
            resized=cv2.resize(padded,(resolution,resolution),interpolation=cv2.INTER_LINEAR)
            np.multiply(resized.transpose(2,0,1),np.float32(1/255),
                        out=inputs[i],dtype=np.float32)
    return inputs,metadata


class FastDetector:
    """Use the same pinned package's transform and postprocess after filtering."""
    def __init__(self, detector, fast_preprocess=False, min_confidence=.30):
        from nudenet.nudenet import _read_image, _postprocess
        self.onnx_session=detector.onnx_session
        self.input_name=detector.input_name
        self.input_width=detector.input_width
        self.input_height=detector.input_height
        self.fast_preprocess=fast_preprocess
        self.min_confidence=min_confidence
        self._read_image=_read_image
        self._postprocess=_postprocess
        self.profile={"preprocess_seconds":0., "inference_seconds":0., "postprocess_seconds":0.,
                      "inference_calls":0, "inference_images":0}

    def detect(self,image):
        return self.detect_batch([image],batch_size=1)[0]

    def detect_batch(self,images,batch_size=4):
        result=[]
        for i in range(0,len(images),batch_size):
            stage_started=time.perf_counter()
            if self.fast_preprocess:
                inputs,batch=prepare_batch(images[i:i+batch_size],self.input_width)
            else:
                batch=[self._read_image(img,self.input_width) for img in images[i:i+batch_size]]
                inputs=np.concatenate([meta[0] for meta in batch],axis=0)
            self.profile["preprocess_seconds"]+=time.perf_counter()-stage_started
            stage_started=time.perf_counter()
            outputs=self.onnx_session.run(None,{self.input_name:inputs})
            self.profile["inference_seconds"]+=time.perf_counter()-stage_started
            self.profile["inference_calls"]+=1
            self.profile["inference_images"]+=len(batch)
            stage_started=time.perf_counter()
            if len(outputs)!=1 or outputs[0].shape[0]!=len(batch):
                raise RuntimeError("Unexpected model output batch size")
            for j,meta in enumerate(batch):
                _,xr,yr,xpad,ypad,w,h=meta
                if self.min_confidence<.25:
                    result.append(low_confidence_predictions(outputs[0][j:j+1],meta,
                                                             self.input_width,self.min_confidence))
                else:
                    filtered=filter_predictions(outputs[0][j:j+1])
                    result.append(self._postprocess([filtered],xpad,ypad,xr,yr,w,h,
                                                    self.input_width,self.input_height))
            self.profile["postprocess_seconds"]+=time.perf_counter()-stage_started
        return result
