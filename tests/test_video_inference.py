import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
import numpy as np
from video_inference import filter_predictions, FastDetector, prepare_batch, low_confidence_predictions
from video_motion import detect_tiled
from video_censor import Options, normalize


class InferenceTests(unittest.TestCase):
    def test_filter_keeps_exact_upstream_nms_results(self):
        from nudenet.nudenet import _postprocess
        rng=np.random.default_rng(81)
        base=rng.uniform(0,.19,(1,22,8400)).astype(np.float32)
        base[:,:4,:]*=640
        for n in (0,1,10,200):
            values=base.copy()
            values[0,4,:n]=rng.uniform(.2,1,n)
            args=(0,0,1,1,640,640,640,640)
            self.assertEqual(_postprocess([values],*args),
                             _postprocess([filter_predictions(values)],*args))

    def test_low_confidence_floor(self):
        raw=np.zeros((1,22,4),np.float32)
        raw[0,:4,0]=[200,180,50,60]
        raw[0,7,0]=.19
        raw[0,:4,1]=[400,350,50,60]
        raw[0,7,1]=.12
        meta=(None,1,1,0,0,640,640)
        result=low_confidence_predictions(raw,meta,640,.15)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["class"],"FEMALE_BREAST_EXPOSED")
        self.assertAlmostEqual(result[0]["score"],.19)

    def test_batch_maps_same_tiles_as_sequential(self):
        class Fake:
            def __init__(self): self.calls=[]
            def detect(self,frame):
                return [{"class":"FEMALE_BREAST_EXPOSED","score":.9,"box":[100,100,50,50]}]
            def detect_batch(self,frames,batch_size):
                self.calls.append(len(frames))
                return [self.detect(frame) for frame in frames]
        fake=Fake()
        frame=np.zeros((802,1920,3),np.uint8)
        single=detect_tiled(fake,frame,Options(tiles=True),normalize)
        batch=detect_tiled(fake,frame,Options(tiles=True,batch_size=4),normalize)
        self.assertEqual(single,batch)
        self.assertEqual(fake.calls,[4])

    def test_preprocess_matches_native_exactly(self):
        from nudenet.nudenet import _read_image
        rng=np.random.default_rng(42)
        shapes=[(802,1920),(1080,1920),(1920,731),(802,802),(640,640),(2,1920),
                (77,121),(200,123),(640,321),(960,960),(320,320),(641,640)]
        for res in (320,640):
            images=[rng.integers(0,256,(*shape,3),dtype=np.uint8) for shape in shapes]
            # Include a non-contiguous crop to exercise the direct sampler.
            images.append(images[0][:,123:925])
            actual,meta=prepare_batch(images,res)
            for i,img in enumerate(images):
                expected=_read_image(img,res)
                self.assertTrue(np.array_equal(actual[i:i+1],expected[0]),
                                f"Mismatch for {img.shape} at {res}")
                self.assertEqual(meta[i][1:],expected[1:])

    def test_real_model_batch_and_fast_filter(self):
        from nudenet import NudeDetector
        native=NudeDetector()
        native.onnx_session.set_providers(["CPUExecutionProvider"])
        fast=FastDetector(native,fast_preprocess=True)
        frames=[np.zeros((80,120,3),np.uint8),np.full((120,80,3),127,np.uint8)]
        expected=[native.detect(frame) for frame in frames]
        self.assertEqual(fast.detect_batch(frames,batch_size=2),expected)
        self.assertEqual(fast.profile["inference_calls"],1)
        self.assertEqual(fast.profile["inference_images"],2)
        self.assertGreater(fast.profile["inference_seconds"],0)

if __name__=="__main__":
    unittest.main()
