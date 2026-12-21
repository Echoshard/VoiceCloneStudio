"""Exercise resume, collision handling and export without loading model weights."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import soundfile as sf

import audiobook
import cli


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.folder / "test.wav"
        self.args = ["--text", "First sentence. Second sentence.", "--chunk-size", "1",
                     "--output", str(self.output)]
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(audiobook.VoiceCore, "ensure_model_loaded", return_value=True))
        self.speech = self.enterContext(patch.object(audiobook.VoiceCore, "synthesize_audio"))
        self.speech.side_effect = self.write_audio

    @staticmethod
    def write_audio(text, path, **kwargs):
        sf.write(path, [0.1] * 800, 24000)
        return True

    def test_interrupt_resumes_only_complete_matching_chunks(self):
        def interrupt_second(text, path, **kwargs):
            self.write_audio(text, path)
            if text.startswith("Second"):
                raise KeyboardInterrupt
            return True

        self.speech.side_effect = interrupt_second
        with self.assertRaises(KeyboardInterrupt):
            cli.main(self.args)
        self.assertFalse(self.output.exists())
        self.speech.reset_mock()
        self.speech.side_effect = self.write_audio
        self.assertEqual(cli.main(self.args), 0)
        self.assertEqual(self.speech.call_count, 1)
        self.assertEqual(self.speech.call_args.args[0], "Second sentence.")
        self.assertEqual(sf.info(self.output).frames, 1600)

    def test_changed_voice_and_text_invalidate_resume(self):
        with patch.object(audiobook, "merge_audio", side_effect=OSError("Export failed")):
            self.assertEqual(cli.main(self.args), 1)
            self.assertEqual(cli.main(self.args + ["--preset", "marius"]), 1)
        changed = self.args.copy()
        changed[1] = "Changed first sentence. Second sentence."
        self.assertEqual(cli.main(changed), 0)
        self.assertEqual(self.speech.call_count, 6)

    def test_failed_overwrite_preserves_previous_output(self):
        self.output.write_bytes(b"previous")
        self.assertEqual(cli.main(self.args), 1)
        self.speech.assert_not_called()
        with patch.object(audiobook, "merge_audio", side_effect=OSError("Export failed")):
            self.assertEqual(cli.main(self.args + ["--overwrite"]), 1)
        self.assertEqual(self.output.read_bytes(), b"previous")

    def test_batch_rejects_duplicate_names_before_rendering(self):
        files = [self.folder / "chapter.txt", self.folder / "chapter.pdf"]
        for path in files:
            path.touch()
        with self.assertRaises(SystemExit) as error:
            cli.main(["--input", *map(str, files), "--output", str(self.folder)])
        self.assertEqual(error.exception.code, 2)
        self.speech.assert_not_called()
