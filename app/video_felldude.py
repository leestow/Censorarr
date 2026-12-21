"""Experimental Felldude YOLO adapter; user supplies trusted local weights."""
import time

import numpy as np

# The model's labels are not sex-specific. Activity/person labels are excluded:
# they do not establish precise anatomical coverage.
CLASS_MAP = {
    "breast": "FEMALE_BREAST_EXPOSED",
    "vulva": "FEMALE_GENITALIA_EXPOSED",
    "butt": "BUTTOCKS_EXPOSED",
    "penis": "MALE_GENITALIA_EXPOSED",
    "anal": "ANUS_EXPOSED",
}


class _Provider:
    def __init__(self, provider):
        self.provider = provider

    def get_providers(self):
        return [self.provider]


def translate_results(result):
    names = result.names
    if result.boxes is None:
        return []
    data = result.boxes.data.detach().cpu().numpy()
    if data.ndim != 2 or data.shape[1] != 6:
        raise RuntimeError("Unexpected YOLO detection output shape")
    h, w = result.orig_shape
    mapped = []
    for x1, y1, x2, y2, confidence, idx in data:
        values = np.array([x1, y1, x2, y2, confidence, idx], dtype=float)
        if not np.isfinite(values).all() or int(idx) != idx or not 0 <= confidence <= 1:
            continue
        label = names.get(int(idx)) if isinstance(names, dict) else names[int(idx)] if 0 <= int(idx) < len(names) else None
        cls = CLASS_MAP.get(str(label).lower())
        if not cls:
            continue
        x1, x2 = max(0., min(w, float(x1))), max(0., min(w, float(x2)))
        y1, y2 = max(0., min(h, float(y1))), max(0., min(h, float(y2)))
        if x2 > x1 and y2 > y1:
            mapped.append({"class": cls, "score": float(confidence),
                           "box": [x1, y1, x2-x1, y2-y1]})
    return mapped


class FelldudeDetector:
    def __init__(self, model_path, device, resolution, threshold):
        import torch
        from ultralytics import YOLO

        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDA is not available to PyTorch")
        self.device = "cuda:0" if device == "cuda" else "cpu"
        self.model = YOLO(str(model_path), task="detect")
        names = {str(v).lower() for v in self.model.names.values()}
        if not set(CLASS_MAP).issubset(names):
            raise ValueError(f"Unexpected model labels: {sorted(names)}")
        self.resolution = resolution
        self.threshold = threshold
        self.onnx_session = _Provider("PyTorch:CUDA" if device == "cuda" else "PyTorch:CPU")
        self.profile = {"inference_pipeline_seconds": 0., "postprocess_seconds": 0.,
                        "inference_calls": 0, "inference_images": 0}
        self.detect(np.zeros((resolution, resolution, 3), dtype=np.uint8))
        if device == "cuda":
            actual_device = next(self.model.predictor.model.model.parameters()).device.type
            if actual_device != "cuda":
                raise RuntimeError(f"Model unexpectedly running on {actual_device}")
        self.profile = {k: 0 for k in self.profile}

    def detect(self, frame):
        started = time.perf_counter()
        results = self.model.predict(source=frame, imgsz=self.resolution,
                                     conf=self.threshold, device=self.device,
                                     verbose=False, save=False)
        self.profile["inference_pipeline_seconds"] += time.perf_counter() - started
        self.profile["inference_calls"] += 1
        self.profile["inference_images"] += 1
        if len(results) != 1:
            raise RuntimeError("Model did not return exactly one frame result")
        started = time.perf_counter()
        result = translate_results(results[0])
        self.profile["postprocess_seconds"] += time.perf_counter() - started
        return result
