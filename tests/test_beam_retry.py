import unittest
from string import ascii_letters

import torch

from approaches.direct_ctc.facade import beam_decoder


def competing_prefixes(count, blank=-10., final_word=-10.):
    prefixes = ascii_letters[:count]
    alphabet = "_ " + prefixes + "яю"
    decode = beam_decoder(alphabet, [c + "юю" for c in prefixes] + ["я"])
    logits = torch.tensor([[blank, -10.] + [5.] * count + [4., -10.],
                           [5., -10.] + [-10.] * count + [final_word, -10.]])
    return decode, logits


class BeamRetry(unittest.TestCase):
    def test_recovers_word_pruned_by_sixteen_incomplete_prefixes(self):
        decode, logits = competing_prefixes(16)
        self.assertEqual(decode(logits), ["я"])
        self.assertEqual(decode(logits, width=15), [])

    def test_blank_winner_survives_even_if_wider_search_would_emit(self):
        decode, logits = competing_prefixes(15, blank=4.1, final_word=4.8)
        self.assertEqual(decode(logits, width=32), ["я"])
        self.assertEqual(decode(logits), [])

    def test_no_third_search_when_both_widths_are_exhausted(self):
        decode, logits = competing_prefixes(32)
        self.assertEqual(decode(logits, width=64), ["я"])
        self.assertEqual(decode(logits), [])

    def test_preserves_repeated_words_and_silence(self):
        decode = beam_decoder("_ я", ["я"])
        logits = torch.eye(3)[[2, 1, 2]] * 12
        self.assertEqual(decode(logits), ["я", "я"])
        self.assertEqual(decode(torch.eye(3)[[0, 0]] * 12), [])
        self.assertEqual(decode(logits[:0]), [])
