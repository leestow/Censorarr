import sys
import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace, ModuleType

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from video_motion import tiles, detect_tiled, detect_frame, MotionMasks, flow_box
from video_censor import Options, normalize, obscure, _make_detector, _trt_options

class MotionTests(unittest.TestCase):
    def test_tiles_cover_full_width_and_map_coordinates(self):
        import numpy as np
        boxes=tiles(1920,802)
        self.assertEqual(boxes[0],(0,0,1920,802))
        self.assertEqual(boxes[-1][-2:],(1920,802))
        self.assertTrue(all(a[2]>b[0] for a,b in zip(boxes[1:],boxes[2:])))
        class Fake:
            def __init__(self): self.i=0
            def detect(self, frame):
                self.i+=1
                return [{"class":"FEMALE_BREAST_EXPOSED","score":.9,"box":[100,100,50,50]}] if self.i==len(boxes) else []
        result=detect_tiled(Fake(),np.zeros((802,1920,3),np.uint8),Options(margin=0),normalize)
        self.assertAlmostEqual(result[0][1][0],(boxes[-1][0]+100)/1920)

    def test_light_augmentation_recovers_detection_without_modifying_original(self):
        import numpy as np
        frame=np.full((100,100,3),25,np.uint8)
        class Fake:
            def detect(self,frame):
                return [{"class":"FEMALE_BREAST_EXPOSED","score":.9,"box":[10,10,30,30]}] if frame.mean()>40 else []
        self.assertFalse(detect_frame(Fake(),frame,Options(),normalize))
        self.assertTrue(detect_frame(Fake(),frame,Options(low_light=True),normalize))
        self.assertTrue(np.all(frame==25))

    def test_rotated_detection_maps_back_to_source(self):
        import numpy as np
        frame=np.zeros((100,200,3),np.uint8)
        class Fake:
            def __init__(self): self.calls=0
            def detect(self,frame):
                self.calls+=1
                if self.calls==2:
                    return [{"class":"FEMALE_BREAST_EXPOSED","score":.9,"box":[60,40,20,60]}]
                return []
        actual=detect_frame(Fake(),frame,Options(rotated_detection=True,margin=0),normalize)
        self.assertEqual(len(actual),1)
        for a,b in zip(actual[0][1],(.2,.2,.5,.4)):
            self.assertAlmostEqual(a,b)

    def test_bidirectional_motion_without_union(self):
        # Synthetic frame index used as a deterministic motion observation.
        def shift(a,b,box):
            dx=(b-a)*.02
            return tuple(v+dx if i in (0,2) else v for i,v in enumerate(box))
        m=MotionMasks(2,flow=shift,to_gray=lambda f:f)
        for i in range(6):
            m.add(i,i,[("a",(.3,.2,.5,.4))] if i==2 else [])
        result=m.result()
        self.assertEqual(sorted(result),[0,1,2,3,4])
        for i,boxes in result.items():
            self.assertEqual(len(boxes),1)
            self.assertAlmostEqual(boxes[0][0],.3+(i-2)*.02)
            self.assertAlmostEqual(boxes[0][2]-boxes[0][0],.2)

    def test_real_optical_flow_on_translation(self):
        import cv2
        import numpy as np
        a=np.zeros((100,160),dtype=np.uint8)
        a[25:75,40:90]=np.random.default_rng(123).integers(20,240,(50,50),dtype=np.uint8)
        b=cv2.warpAffine(a,np.float32([[1,0,5],[0,1,-3]]),(160,100))
        result=flow_box(a,b,(40/160,.25,90/160,.75))
        self.assertIsNotNone(result)
        json.dumps(result, allow_nan=False)
        self.assertTrue(all(isinstance(v,float) for v in result))
        self.assertAlmostEqual(result[0],45/160,delta=.02)
        self.assertAlmostEqual(result[1],.22,delta=.02)
        self.assertIsNone(flow_box(a,np.full_like(a,255),(40/160,.25,90/160,.75)))

    def test_motion_masks_convert_numpy_scalars_for_manifest(self):
        import numpy as np
        m=MotionMasks(2,flow=lambda a,b,box:tuple(np.float32(v) for v in box),to_gray=lambda f:f)
        m.add(0,0,[("a",(.3,.2,.5,.4))])
        m.add(1,1,[])
        self.assertEqual(sorted(m.result()),[0,1])
        json.dumps(m.result(),allow_nan=False)

    def test_soft_blur_leaves_distant_pixels(self):
        import numpy as np
        frame=np.random.default_rng(123).integers(0,256,(100,100,3),dtype=np.uint8)
        result=obscure(frame.copy(),[(.3,.3,.7,.7)],"soft-blur")
        self.assertTrue(np.array_equal(frame[:10],result[:10]))
        self.assertGreater(float(frame[35:65,35:65].std()),float(result[35:65,35:65].std())*2)

    def test_tensorrt_profiles_and_engine_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            model=Path(tmp)/"model.onnx"
            model.write_bytes(b"test-model")
            options=Options(device="tensorrt",model_path=str(model),resolution=640,
                            tiles=True,batch_size=4)
            with patch("importlib.metadata.version",return_value="10.9.0.34"), patch(
                    "subprocess.check_output",return_value=b"GPU-123, 580.1"):
                config=_trt_options(options,"images",SimpleNamespace(__version__="1.23.2"))
                self.assertTrue(config["trt_fp16_enable"])
                self.assertEqual(config["trt_profile_min_shapes"],"images:1x3x640x640")
                self.assertEqual(config["trt_profile_opt_shapes"],"images:4x3x640x640")
                self.assertTrue(Path(config["trt_engine_cache_path"]).is_dir())
                model.write_bytes(b"changed-model")
                changed=_trt_options(options,"images",SimpleNamespace(__version__="1.23.2"))
                self.assertNotEqual(config["trt_engine_cache_path"],changed["trt_engine_cache_path"])

    def test_cuda_unavailable_is_error(self):
        fake_ort=ModuleType("onnxruntime")
        fake_ort.get_available_providers=lambda:["CPUExecutionProvider"]
        fake_nude=ModuleType("nudenet")
        fake_nude.NudeDetector=lambda:None
        with patch.dict(sys.modules,{"onnxruntime":fake_ort,"nudenet":fake_nude}):
            with self.assertRaisesRegex(RuntimeError,"CUDA provider unavailable"):
                _make_detector(Options(device="cuda"))

if __name__ == "__main__":
    unittest.main()
