import sys
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from video_nevermore import decode_output, letterbox
from video_censor import Options, normalize

NAMES=["female_breast_exposed","male_breast_exposed","penis_exposed","vagina_exposed",
       "buttocks_exposed","female_breast_covered","person","nipple_exposed"]


def output(*rows):
    return np.array(rows,dtype=np.float32).T[None]


def row(box,label,score):
    scores = [0.0]*len(NAMES)
    scores[NAMES.index(label)] = score
    return [*box,*scores]


class NevermoreTests(unittest.TestCase):
    def test_unletterbox_and_class_mapping(self):
        # Input was 100x50, scaled to 200x100, padded top/bottom by 50.
        data=output(row([100,100,40,20],"female_breast_exposed",.8),
                    row([100,100,40,20],"female_breast_covered",.9),
                    row([100,100,40,20],"person",.95),
                    row([100,100,40,20],"penis_exposed",.1))
        hits=decode_output(data,NAMES,(100,50,2,2,0,50),.2)
        self.assertEqual(len(hits),1)
        self.assertEqual(hits[0]["class"],"FEMALE_BREAST_EXPOSED")
        self.assertEqual(hits[0]["box"],[40,20,20,10])

    def test_duplicate_and_overlapping_different_classes(self):
        data=output(row([100,100,40,20],"female_breast_exposed",.8),
                    row([101,101,40,20],"nipple_exposed",.7),
                    row([100,100,40,20],"buttocks_exposed",.6))
        hits=decode_output(data,NAMES,(200,200,1,1,0,0),.2)
        self.assertEqual({h["class"] for h in hits},{"FEMALE_BREAST_EXPOSED","BUTTOCKS_EXPOSED"})
        self.assertEqual(len(hits),2)

    def test_clipped_and_invalid_boxes(self):
        data=output(row([0,0,20,20],"vagina_exposed",.8),
                    row([30,30,-1,20],"penis_exposed",.8),
                    row([float("nan"),30,20,10],"penis_exposed",.8))
        hits=decode_output(data,NAMES,(100,100,1,1,0,0),.2)
        self.assertEqual(len(hits),1)
        self.assertEqual(hits[0]["box"],[0,0,10,10])
        self.assertTrue(normalize(hits,100,100,Options()))

    def test_invalid_output_raises(self):
        with self.assertRaises(RuntimeError):
            decode_output(np.zeros((1,300,6)),NAMES,(100,100,1,1,0,0),.2)

    def test_letterbox_rgb_when_opencv_available(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("OpenCV unavailable")
        image=np.zeros((50,100,3),np.uint8)
        image[:,:,2]=255
        tensor, geometry=letterbox(image,200,200)
        self.assertEqual(tensor.shape,(1,3,200,200))
        self.assertEqual(geometry,(100,50,2,2,0,50))
        np.testing.assert_allclose(tensor[0,:,100,100],[1,0,0])
        np.testing.assert_allclose(tensor[0,:,0,0],[114/255]*3)

    def test_options(self):
        self.assertEqual(Options().detector_backend,"nudenet")
        opts=Options(detector_backend="nevermore",model_path="local.onnx",resolution=512)
        self.assertEqual(opts.resolution,512)
        with self.assertRaises(ValueError):
            Options(detector_backend="nevermore",model_path="local.onnx",resolution=512,tiles=True,batch_size=2)
        with self.assertRaises(ValueError):
            Options(resolution=512)

if __name__=="__main__":
    unittest.main()
