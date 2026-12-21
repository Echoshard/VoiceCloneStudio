# 🎙️ Voice Clone Studio

[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-D22128?style=for-the-badge)](LICENSE)
[![OmniVoice Engine](https://img.shields.io/badge/TTS_Engine-OmniVoice-8ec5ff?style=for-the-badge)](https://github.com/k2-fsa/OmniVoice)
[![CUDA Accelerated](https://img.shields.io/badge/Hardware-CUDA%20Accelerated-green?style=for-the-badge&logo=nvidia)](https://developer.nvidia.com/cuda-zone)

Voice Clone Studio is a local desktop audiobook generator with two speech engines. Load PDF, EPUB, or text files, preview or clone a voice, and render WAV chunks or combine them into one MP3.

## 🚀 Setup & Launch

Voice Clone Studio features a simple, single-click setup and launch process:

1. Double-click **`run_VoiceCloneStudio.bat`** to launch Voice Clone Studio. On first run, it will automatically:
   - Initialize an isolated Python Virtual Environment (`.venv`).
   - Query your GPU hardware/drivers and install the optimal matching CUDA-accelerated (`cu130`, `cu128`, `cu126`, `cu124`, `cu121`, `cu118`) or CPU-only PyTorch build with automatic fallback.
   - Download and configure isolated **FFmpeg** bin utilities in the project directory.
   - Install OmniVoice 0.2.1, Pocket TTS 4.0.1, and the document and audio libraries.
   - Launch the desktop interface. Each engine downloads its model on first use.
2. If you ever change GPU drivers or want to reconfigure your PyTorch installation, simply run **`reinstall_gpu_torch.bat`**.
3. Existing installs pick up the new engine the next time you run the launcher.

---

## Choose an Engine

- **OmniVoice** is the default. It supports multilingual narration, CUDA or CPU, and voice design. In **Generate**, choose a profile and use **Sample** to audition it, or generate the book directly. The studio caches a voice reference for the profile in `voice_anchors/` and reuses it across chunks.
- **Pocket TTS** uses Kyutai's full-size October 2026 English model on CPU. Choose a built-in voice under **Presets**, or use **Clone** with your own reference audio. The studio prepares the reference once per job and reuses the voice state across chunks.

With either engine, **Clone** accepts WAV or MP3. **Clip 30s** makes a shorter reference when needed. **Sample** previews the current voice, and **Save Sample** writes `saved_voice.wav` to the output folder and selects it as the clone reference.

Before the first download, paste a [Hugging Face read token](https://huggingface.co/settings/tokens) into the studio prompt or continue without a token for public models. For Pocket TTS cloning, first accept the [Kyutai model terms](https://huggingface.co/kyutai/pocket-tts) with the same account. The **Hugging Face** button lets you sign in or replace your token later.

The Hugging Face library saves the token locally in the studio's ignored `models/` folder by default. The GUI and CLI share this login. Keep that folder private when copying the project.

## Generate and Resume

Choose an output directory and click **Generate**. **Stop** leaves completed WAVs available for resume. To continue, use the same text, voice, engine, and **Sentences / chunk** setting with **Overwrite WAVs** off. Pocket TTS uses its own WAV filenames and defaults to `final_output_pocket.mp3`. **Combine MP3** uses FFmpeg to merge a complete run.

## Command line

After the initial setup, run `VoiceClone.bat` from PowerShell. It uses the studio's virtual environment and resolves paths from your current folder. You can also call `.\.venv\Scripts\python.exe cli.py` with the same arguments.

```powershell
.\VoiceClone.bat --help
.\VoiceClone.bat --engine pocket --preset alba --text "Welcome to the show." --output hello.wav
.\VoiceClone.bat --engine omnivoice --voice narrator.wav --input book.epub --output book.mp3
.\VoiceClone.bat --engine pocket --voice narrator.mp3 --input chapter1.txt chapter2.pdf --output chapters --format wav
.\VoiceClone.bat --input ".\Books" --output ".\Audiobooks" --chunk-size 3 --speed 1.05 --steps 24
```

OmniVoice and the alba profile are the defaults. Use `--voice` for a recording or `--preset` for a built-in voice. Both engines accept `--chunk-size` from 1 to 10 sentences. OmniVoice also accepts `--speed` from 0.5 to 2 and `--steps` from 4 to 32.

For one input, choose a WAV or MP3 filename. Multiple files or a folder create one output per document, defaulting to MP3. Folder scans include TXT, PDF and EPUB files at the top level. Supply `--format wav` or `--format mp3` to use a destination folder with a single document too.

Press Ctrl+C to interrupt a job. Repeat the command to resume completed chunks from `.voiceclone` beside the destination. The cache matches the text, voice recording and settings. Batch jobs skip existing completed files by name. A single job reports an error if the destination exists. Use `--overwrite` to regenerate everything and replace the output after a successful export.

Progress goes to standard error. Exit codes are 0 for success, 1 for a failed job, 2 for invalid arguments and 130 for a keyboard interrupt handled by Python.

## Tests

Run these commands from the project folder.

- Run the offline unit tests with `.\.venv\Scripts\python.exe -m unittest discover -v`.
- Run the OmniVoice synthesis check with `.\.venv\Scripts\python.exe -m tests.test_voice`. It downloads the model if needed and writes `tests/test_sampling.wav`.

## 📄 License & Ethical Policy

This project uses the **OmniVoice** model by k2-fsa under the Apache 2.0 license.

> [!IMPORTANT]  
> **Synthetic Voice Ethics Policy**
> - **Consent First:** Do not clone any individual's voice without their explicit, documented consent.
> - **Deception Prevention:** Do not use synthetic voices to impersonate public figures, create deepfakes, or generate deceptive media.
> - **Label Synthetic Output:** Always disclose to listeners that the audiobook narration was generated synthetically using AI.
