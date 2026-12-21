"""Optional acceleration retaining the pinned NudeNet 3.4.2 preprocessing and NMS."""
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


class FastDetector:
    """Use the same pinned package's transform and postprocess after filtering."""
    def __init__(self, detector):
        from nudenet.nudenet import _read_image, _postprocess
        self.onnx_session=detector.onnx_session
        self.input_name=detector.input_name
        self.input_width=detector.input_width
        self.input_height=detector.input_height
        self._read_image=_read_image
        self._postprocess=_postprocess

    def detect(self,image):
        return self.detect_batch([image],batch_size=1)[0]

    def detect_batch(self,images,batch_size=4):
        result=[]
        for i in range(0,len(images),batch_size):
            batch=[self._read_image(img,self.input_width) for img in images[i:i+batch_size]]
            inputs=np.concatenate([meta[0] for meta in batch],axis=0)
            outputs=self.onnx_session.run(None,{self.input_name:inputs})
            if len(outputs)!=1 or outputs[0].shape[0]!=len(batch):
                raise RuntimeError("Unexpected model output batch size")
            for j,meta in enumerate(batch):
                _,xr,yr,xpad,ypad,w,h=meta
                filtered=filter_predictions(outputs[0][j:j+1])
                result.append(self._postprocess([filtered],xpad,ypad,xr,yr,w,h,
                                                self.input_width,self.input_height))
        return result
