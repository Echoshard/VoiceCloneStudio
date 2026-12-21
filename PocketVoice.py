import os
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf


MODEL_NAME = "english_2026-10"
PRESET_VOICES = ("alba", "marius", "javert", "jean", "fantine", "cosette", "eponine", "azelma")


@lru_cache(maxsize=1)
def _load_model():
    try:
        from pocket_tts import TTSModel
    except ModuleNotFoundError as exc:
        raise RuntimeError("Run run_VoiceCloneStudio.bat to install Pocket TTS and its dependencies.") from exc
    return TTSModel.load_model(language=MODEL_NAME)


class PocketVoice:
    """Reuse one speaker's conditioning state for all chunks in a job."""

    def __init__(self, reference_audio, preset, status_cb):
        status_cb("Loading Pocket TTS English model...")
        self.model = _load_model()
        if reference_audio:
            if not self.model.has_voice_cloning:
                raise ValueError(
                    "Pocket TTS cloning requires access at huggingface.co/kyutai/pocket-tts. "
                    "Accept the terms, then use Hugging Face in the studio or hf auth login in the CLI."
                )
            status_cb("Preparing Pocket TTS voice from reference audio...")
            self.voice_state = self.model.get_state_for_audio_prompt(Path(reference_audio), truncate=True)
        else:
            status_cb(f"Preparing Pocket TTS preset voice {preset}...")
            self.voice_state = self.model.get_state_for_audio_prompt(preset)

    def synthesize(self, text, out_path, stop_event):
        chunks = [
            chunk.cpu().numpy()
            for chunk in self.model.generate_audio_stream(self.voice_state, text, stop=stop_event)
        ]
        if stop_event.is_set():
            return False
        if not chunks or not any(chunk.size for chunk in chunks):
            raise RuntimeError("Pocket TTS returned empty audio.")

        # Publish only a complete WAV, so interrupted jobs can safely resume.
        with tempfile.NamedTemporaryFile(dir=Path(out_path).parent, suffix=".wav", delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            sf.write(temp_path, np.concatenate(chunks), self.model.sample_rate)
            if stop_event.is_set():
                return False
            os.replace(temp_path, out_path)
            return True
        finally:
            temp_path.unlink(missing_ok=True)
