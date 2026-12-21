import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from video_felldude import translate_results
from video_censor import Options, normalize

class Tensor:
    def __init__(self, rows): self.rows=np.asarray(rows, dtype=float)
    def detach(self): return self
    def cpu(self): return self
    def numpy(self): return self.rows

class FelldudeTests(unittest.TestCase):
    def test_maps_coordinates_filters_non_anatomy(self):
        result = SimpleNamespace(
            names={0:"breast",1:"person",2:"butt",3:"anal"},
            orig_shape=(100,200),
            boxes=SimpleNamespace(data=Tensor([
                [-5, 10, 40, 30, .8, 0],
                [0, 0, 100, 100, .9, 1],
                [190, 90, 220, 120, .7, 2],
                [10, 10, 20, 20, .6, 3],
                [float("nan"), 10, 20, 20, .8, 0],
            ])))
        detections = translate_results(result)
        self.assertEqual([d["class"] for d in detections],
                         ["FEMALE_BREAST_EXPOSED", "BUTTOCKS_EXPOSED", "ANUS_EXPOSED"])
        self.assertEqual(detections[0]["box"],[0,10,40,20])
        self.assertEqual(detections[1]["box"],[190,90,10,10])
        self.assertEqual(len(normalize(detections, 200, 100, Options())), 3)

    def test_no_boxes(self):
        self.assertEqual(translate_results(SimpleNamespace(names={},boxes=None)),[])

    def test_invalid_shape(self):
        result=SimpleNamespace(names={},orig_shape=(10,10),boxes=SimpleNamespace(data=Tensor([[1,2]])))
        with self.assertRaises(RuntimeError): translate_results(result)

    def test_backend_options(self):
        self.assertEqual(Options(model_path="test.pt",resolution=640,detector_backend="felldude").device,"cpu")
        with self.assertRaises(ValueError):
            Options(model_path="test.pt",resolution=640,detector_backend="felldude",fast_postprocess=True)
        with self.assertRaises(ValueError):
            Options(model_path="test.pt",resolution=640,detector_backend="felldude",device="tensorrt")

if __name__ == "__main__":
    unittest.main()
