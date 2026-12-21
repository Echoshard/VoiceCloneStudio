"""Seed regressions without downloading or running the speech model.

Run with: .venv/Scripts/python.exe -m unittest tests.test_voice_seed -v
"""

import contextlib
import io
import os
import random
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import torch

import VoiceCore


class SamplingModel:
    sampling_rate = 24000

    def __init__(self):
        self.samples = []
        self.calls = []
        self.fail_next = False

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        sample = np.array([random.random(), np.random.random(), torch.rand(()).item()])
        self.samples.append(sample)
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("Transient generation failure")
        return [np.tile(sample, 2400).astype(np.float32)]


class VoiceSeedTests(unittest.TestCase):
    def setUp(self):
        self.model = SamplingModel()
        self.python_rng = random.getstate()
        self.numpy_rng = np.random.get_state()
        self.torch_rng = torch.random.get_rng_state()
        self.cuda_rng = torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None
        self.addCleanup(random.setstate, self.python_rng)
        self.addCleanup(np.random.set_state, self.numpy_rng)
        self.addCleanup(torch.random.set_rng_state, self.torch_rng)
        if self.cuda_rng is not None:
            self.addCleanup(torch.cuda.set_rng_state_all, self.cuda_rng)
        self.enterContext(patch.object(VoiceCore, "_model", self.model))
        self.enterContext(patch.object(VoiceCore, "torch", torch, create=True))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def test_no_reference_reuses_cached_voice_across_chunks_and_runs(self):
        with tempfile.TemporaryDirectory() as output_dir:
            anchor_dir = os.path.join(output_dir, "voice_anchors")
            chunks = ("First chunk.", "Second chunk.", "First chunk.")
            with patch.object(VoiceCore, "_VOICE_ANCHOR_DIR", anchor_dir):
                for index, text in enumerate(chunks):
                    # Simulate unrelated work advancing every RNG before each chunk.
                    random.random()
                    np.random.random()
                    torch.rand(17)
                    VoiceCore.synthesize_audio(
                        text, os.path.join(output_dir, f"chunk_{index}.wav"), voice="alba"
                    )

            self.assertEqual(len(self.model.calls), 1 + len(chunks))
            anchor_call, *chunk_calls = self.model.calls
            self.assertEqual(anchor_call["text"], VoiceCore.VOICE_ANCHOR_TEXT)
            self.assertIn("instruct", anchor_call)
            self.assertNotIn("ref_audio", anchor_call)
            self.assertEqual([call["text"] for call in chunk_calls], list(chunks))
            anchor_files = os.listdir(anchor_dir)
            self.assertEqual(len(anchor_files), 1)
            anchor_path = os.path.join(anchor_dir, anchor_files[0])
            for call in chunk_calls:
                self.assertEqual(call["ref_audio"], anchor_path)
                self.assertEqual(call["ref_text"], VoiceCore.VOICE_ANCHOR_TEXT)
                self.assertNotIn("instruct", call)

        for sample in self.model.samples[1:]:
            np.testing.assert_array_equal(self.model.samples[0], sample)

    def test_explicit_audition_seeds_override_default_including_zero(self):
        for seed in (0, 1, 0):
            VoiceCore.generate_audio("Audition.", instruct="male", seed=seed)
        np.testing.assert_array_equal(self.model.samples[0], self.model.samples[2])
        self.assertFalse(np.array_equal(self.model.samples[0], self.model.samples[1]))

    def test_retry_restarts_sampling_after_failure(self):
        self.model.fail_next = True
        self.assertIsNone(VoiceCore.generate_audio("Retry this chunk.", instruct="male"))
        self.assertIsNotNone(VoiceCore.generate_audio("Retry this chunk.", instruct="male"))
        np.testing.assert_array_equal(self.model.samples[0], self.model.samples[1])

    def test_cloning_keeps_reference_and_does_not_get_default_seed(self):
        with patch.object(VoiceCore, "set_seed", wraps=VoiceCore.set_seed) as seed_call:
            VoiceCore.generate_audio(
                "Cloned speech.", ref_audio="reference.wav", ref_text="Reference transcript.",
                instruct="male",
            )
        seed_call.assert_called_once_with(None)
        self.assertEqual(self.model.calls[0]["ref_audio"], "reference.wav")
        self.assertEqual(self.model.calls[0]["ref_text"], "Reference transcript.")
        self.assertNotIn("instruct", self.model.calls[0])

    def test_explicit_seed_also_applies_to_cloning(self):
        for _ in range(2):
            VoiceCore.generate_audio("Cloned speech.", ref_audio="reference.wav", seed=7)
        np.testing.assert_array_equal(self.model.samples[0], self.model.samples[1])


if __name__ == "__main__":
    unittest.main()
