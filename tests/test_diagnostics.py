import unittest

import torch
from torch import nn

from shared.diagnostics.facade import evaluate, observe


class Diagnostics(unittest.TestCase):
    def test_ordered_repeated_tokens_before_text_decoding(self):
        result = evaluate([[1, 1, 2], [], [3]], [[1, 2, 1], [3], []],
                          [("а б", "аб"), ("", "в"), ("в", "")])
        metrics = result["metrics"]
        self.assertEqual(metrics["token_matches"], 2)
        self.assertEqual(metrics["token_f1"], .5)
        self.assertEqual(metrics["ter"], 1)
        self.assertEqual(metrics["cer"], .75)
        self.assertEqual(metrics["fp"], 1)
        self.assertEqual(metrics["fn"], 1)
        self.assertEqual(result["clips"][2]["empty_positive"], 1)

    def test_masked_layers_and_actual_update(self):
        model = nn.Sequential(nn.Identity(), nn.Linear(2, 2, bias=False))
        nn.init.eye_(model[1].weight)
        inputs = torch.tensor([[[3., 0.], [0., 3.], [99., 99.]]])
        expected = model(inputs).detach()
        optimizer = torch.optim.SGD(model.parameters(), lr=.1, weight_decay=1.)
        with observe(model, {"0": "BTC", "1": "BTC"}, [1]) as obs:
            obs.start(0, [2])
            model(inputs)
            obs.start(1, torch.tensor([2]))
            output = model(inputs)
            torch.testing.assert_close(output, expected)
            output[:, :2].sum().backward()
            obs.before_step()
            optimizer.step()
            obs.after_step()
        self.assertEqual(len(obs.rows), 2)
        row = obs.rows[1]
        self.assertEqual(row["activation_norm"], 3)
        self.assertAlmostEqual(row["effective_rank"], 2)
        self.assertAlmostEqual(row["cka"], 1)
        self.assertEqual(row["gradient_norm"], 6)
        self.assertAlmostEqual(row["weight_norm"], 2**.5)
        self.assertAlmostEqual(row["update_ratio"], .5)

    def test_zero_norm_and_hook_cleanup_after_exception(self):
        model = nn.Conv1d(1, 1, 1, bias=False)
        nn.init.zeros_(model.weight)
        inputs = torch.ones(2, 1, 3)
        with self.assertRaisesRegex(ValueError, "frame count"):
            with observe(model, {"": "BCT"}, [0, 1]) as obs:
                obs.start(0, [2, 0])
                model(inputs).sum().backward()
                obs.before_step()
                torch.optim.SGD(model.parameters(), lr=.5).step()
                obs.after_step()
                obs.start(1, [4, 3])
                model(inputs)
        model(inputs)
        row, = obs.rows
        for key in ("activation_norm", "effective_rank", "cka", "weight_norm", "update_ratio"):
            self.assertEqual(row[key], 0)
        self.assertEqual(row["update_norm"], 3)

    def test_undefined_background_rates_and_misaligned_inputs(self):
        metrics = evaluate([[]], [[]], [("", "")])["metrics"]
        for key in ("token_f1", "cer", "ter"):
            self.assertIsNone(metrics[key])
        with self.assertRaises(ValueError):
            evaluate([[]], [], [("", "")])

    def test_gradient_hook_filters_padding_and_expires_with_context(self):
        model = nn.Conv1d(1, 1, 1)
        with observe(model, {"": "BCT"}, [0, 1]) as obs:
            obs.start(0, [2])
            model(torch.ones(1, 1, 3)).sum().backward()
            obs.start(1, [0])
            delayed = model(torch.ones(1, 1, 3))
        delayed.sum().backward()
        self.assertAlmostEqual(obs.rows[0]["output_gradient_norm"], 2**.5)
        self.assertNotIn("output_gradient_norm", obs.rows[1])
