import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

from profanity_detector import Detector


def constant(path):
    root = Path(path)
    config = dict(sample_rate=16000, alphabet="_ я", vocabulary=["я"], threshold=0.855)
    (root / "config.json").write_text(json.dumps(config))
    np.savez(root / "fbank.npz", filters=np.ones((257, 80)), window=np.ones(400))
    logits = np.eye(3, dtype="f")[[2, 1, 2]] * 16
    outputs = {"logits": logits[None], "presence": np.ones((1, 3), dtype="f") * 5}
    tensor = lambda name, shape: helper.make_tensor_value_info(name, TensorProto.FLOAT, shape)
    graph = helper.make_graph([], "repeat", [tensor("features", [1, "time", 80])],
                              [tensor(k, v.shape) for k, v in outputs.items()],
                              [numpy_helper.from_array(v, k) for k, v in outputs.items()])
    onnx.save(helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=9),
              root / "model.onnx")


class CpuInference(unittest.TestCase):
    def test_repeated_words_and_empty_clip(self):
        with tempfile.TemporaryDirectory() as path:
            constant(path)
            detector = Detector(path)
            self.assertEqual(detector.clip(np.zeros(8000)), ["я", "я"])
            self.assertEqual(detector.clip(np.array([])), [])

    def test_stream_flushes_final_partial_block_without_replaying_it(self):
        with tempfile.TemporaryDirectory() as path:
            constant(path)
            detector = Detector(path)
            self.assertEqual(list(detector.stream([])), [])
            self.assertEqual(list(detector.stream([np.zeros(8000)])), ["я", "я"])
            self.assertEqual(list(detector.stream([np.zeros(160)] * 50)), ["я", "я"])

    def test_emits_before_end_of_audio_and_across_window_boundaries(self):
        with tempfile.TemporaryDirectory() as path:
            constant(path)
            pulse_model(path)
            detector = Detector(path)
            x = np.zeros(16000 * 10, dtype="f")
            for sample in [9200, 61300, 110000]:
                x[sample:sample + 1800:2] = 1
            chunks = (x[i:i + 800] for i in range(0, len(x), 800))
            words = detector.stream(chunks)
            self.assertEqual(next(words), "я")
            self.assertGreater(len(list(chunks)), 150)
            for size in (513, 5120, len(x)):
                self.assertEqual(list(detector.stream(x[i:i + size] for i in range(0, len(x), size))),
                                 ["я", "я", "я"])

    def test_stream_rejects_invalid_audio(self):
        with tempfile.TemporaryDirectory() as path:
            constant(path)
            detector = Detector(path)
            for invalid in ([np.nan], [[0, 0]]):
                with self.assertRaises(ValueError):
                    list(detector.stream([invalid]))


def pulse_model(path):
    dims = [1, "T", 1]
    tensor = lambda name, shape: helper.make_tensor_value_info(name, TensorProto.FLOAT, shape)
    ops = [
        helper.make_node("ReduceMax", ["features"], ["energy"], axes=[2]),
        helper.make_node("Slice", ["energy", "start", "stop", "axis", "step"], ["peak"]),
        helper.make_node("Sub", ["peak", "peak"], ["zero"]),
        helper.make_node("Add", ["zero", "bias"], ["presence"]),
        helper.make_node("Sub", ["zero", "bias"], ["space"]),
        helper.make_node("Concat", ["zero", "space", "peak"], ["logits"], axis=2),
    ]
    constants = {"start": [0], "stop": [100000], "axis": [1], "step": [4],
                 "bias": np.array([10.], dtype="f")}
    graph = helper.make_graph(ops, "pulses", [tensor("features", [1, "time", 80])],
                              [tensor("logits", [1, "T", 3]), tensor("presence", dims)],
                              [numpy_helper.from_array(np.asarray(v), k) for k, v in constants.items()])
    onnx.save(helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=9),
              Path(path) / "model.onnx")
