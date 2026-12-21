"""Nevermore 2.0 ONNX adapter; local weights supplied by the operator.

Model contract: https://huggingface.co/kinkyrvn/nevermore
Credit: Kinky Raven. Model weights are AGPL-3.0 and are not bundled.
"""
import ast
import time

import numpy as np

CLASS_MAP = {
    "female_breast_exposed": "FEMALE_BREAST_EXPOSED",
    "male_breast_exposed": "MALE_BREAST_EXPOSED",
    "penis_exposed": "MALE_GENITALIA_EXPOSED",
    "vagina_exposed": "FEMALE_GENITALIA_EXPOSED",
    "buttocks_exposed": "BUTTOCKS_EXPOSED",
}
# Nipple-only detections cannot determine sex. Conservative breast masking
# when the user enables female breast censorship; may overmask male nipples.
CLASS_MAP["nipple_exposed"] = "FEMALE_BREAST_EXPOSED"


def letterbox(frame, width, height):
    import cv2
    h, w = frame.shape[:2]
    scale = min(width/w, height/h)
    rw, rh = max(1, round(w*scale)), max(1, round(h*scale))
    left, top = (width-rw)//2, (height-rh)//2
    canvas = np.full((height,width,3),114,dtype=np.uint8)
    canvas[top:top+rh,left:left+rw] = cv2.resize(frame,(rw,rh))
    tensor = np.ascontiguousarray(canvas[:,:,::-1].transpose(2,0,1)[None],dtype=np.float32)
    tensor *= np.float32(1/255)
    return tensor, (w,h,rw/w,rh/h,left,top)


def decode_output(output, names, geometry, threshold, iou=.45):
    """Decode documented raw xywh/class predictions, NMS per mapped class."""
    output = np.asarray(output)
    if output.ndim != 3 or output.shape[:2] != (1,4+len(names)):
        raise RuntimeError(f"Unexpected Nevermore output shape: {output.shape}")
    rows = output[0].T
    ids = np.argmax(rows[:,4:],axis=1)
    scores = rows[np.arange(len(rows)),4+ids]
    valid = np.isfinite(rows).all(axis=1) & (scores >= threshold) & (scores <= 1) & (rows[:,2:4]>0).all(axis=1)
    w,h,sx,sy,left,top = geometry
    groups = {}
    for ix in np.flatnonzero(valid):
        label = CLASS_MAP.get(names[int(ids[ix])])
        if label is None:
            continue
        x,y,bw,bh = map(float,rows[ix,:4])
        a = max(0.,min(w,(x-bw/2-left)/sx))
        b = max(0.,min(h,(y-bh/2-top)/sy))
        c = max(0.,min(w,(x+bw/2-left)/sx))
        d = max(0.,min(h,(y+bh/2-top)/sy))
        if c>a and d>b:
            groups.setdefault(label,[]).append((float(scores[ix]),a,b,c,d))
    result = []
    for label, group in groups.items():
        kept = []
        for score,a,b,c,d in sorted(group, reverse=True):
            def duplicate(other):
                _,x,y,r,t = other
                inter = max(0.,min(c,r)-max(a,x))*max(0.,min(d,t)-max(b,y))
                return inter/((c-a)*(d-b)+(r-x)*(t-y)-inter) > iou
            if any(duplicate(other) for other in kept):
                continue
            kept.append((score,a,b,c,d))
            result.append({"class":label,"score":score,"box":[a,b,c-a,d-b]})
    return result


class NevermoreDetector:
    def __init__(self, model_path, device, resolution, threshold):
        import onnxruntime as ort
        desired = "CUDAExecutionProvider" if device=="cuda" else "CPUExecutionProvider"
        if desired not in ort.get_available_providers():
            raise RuntimeError(f"Requested {desired} unavailable")
        providers = [desired, "CPUExecutionProvider"] if device=="cuda" else [desired]
        config = ort.SessionOptions()
        config.intra_op_num_threads = 2
        config.inter_op_num_threads = 1
        self.onnx_session = ort.InferenceSession(str(model_path),sess_options=config,providers=providers)
        if self.onnx_session.get_providers()[0] != desired:
            raise RuntimeError(f"Failed to activate {desired}")
        self.onnx_session.disable_fallback()
        inputs = self.onnx_session.get_inputs()
        outputs = self.onnx_session.get_outputs()
        if len(inputs)!=1 or len(outputs)!=1 or inputs[0].type!="tensor(float)" or outputs[0].type!="tensor(float)":
            raise ValueError("Expected a Nevermore 2.0 FP32-I/O ONNX detector")
        self.input_name = inputs[0].name
        shape = inputs[0].shape
        if len(shape)!=4 or shape[:2]!=[1,3] or not all(isinstance(x,int) and x>0 for x in shape[2:]):
            raise ValueError(f"Expected fixed 1x3xHxW input, got {shape}")
        self.height,self.width = shape[2:]
        if max(self.height,self.width)!=resolution:
            raise ValueError(f"--resolution must match model input {self.width}x{self.height}")
        metadata = self.onnx_session.get_modelmeta().custom_metadata_map
        names = ast.literal_eval(metadata.get("names","{}"))
        if not isinstance(names,dict) or sorted(names)!=list(range(len(names))):
            raise ValueError("Missing or invalid model class metadata")
        self.names = [names[i] for i in range(len(names))]
        if not all(isinstance(n,str) for n in self.names) or not set(CLASS_MAP)-{"nipple_exposed"} <= set(self.names):
            raise ValueError("Use a Nevermore 2.0 small, medium, big or huge model with anatomy-specific classes")
        self.threshold = threshold
        self.profile = dict(preprocess_seconds=0.,inference_seconds=0.,postprocess_seconds=0.,
                            inference_calls=0,inference_images=0)
        self.detect(np.zeros((self.height,self.width,3),dtype=np.uint8))
        if self.onnx_session.get_providers()[0]!=desired:
            raise RuntimeError("Model warmup did not retain requested provider")
        self.profile = {k:0 for k in self.profile}

    def detect(self, frame):
        start = time.perf_counter()
        tensor, geometry = letterbox(frame,self.width,self.height)
        self.profile["preprocess_seconds"] += time.perf_counter()-start
        start = time.perf_counter()
        output = self.onnx_session.run(None,{self.input_name:tensor})[0]
        self.profile["inference_seconds"] += time.perf_counter()-start
        self.profile["inference_calls"] += 1
        self.profile["inference_images"] += 1
        start = time.perf_counter()
        result = decode_output(output,self.names,geometry,self.threshold)
        self.profile["postprocess_seconds"] += time.perf_counter()-start
        return result
