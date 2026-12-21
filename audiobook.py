"""Document loading and audiobook rendering shared by Tk and the CLI."""

import gc
import os
import subprocess
import tempfile
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

import soundfile as sf

import PocketVoice
import VoiceCore


def load_document(path):
    path = Path(path)
    extension = path.suffix.lower()
    if extension == ".txt":
        return path.read_text(encoding="utf-8-sig")
    if extension == ".pdf":
        import pymupdf

        with pymupdf.open(path) as document:
            return "\n".join(page.get_text() for page in document)
    if extension == ".epub":
        import ebooklib
        from ebooklib import epub
        from bs4 import BeautifulSoup

        book = epub.read_epub(str(path))
        parts = []
        for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
            soup = BeautifulSoup(item.get_body_content(), "html.parser")
            parts.append(soup.get_text(" ", strip=True))
        return "\n\n".join(filter(None, parts))
    raise ValueError(f"Unsupported document: {path}")


@dataclass(frozen=True)
class Settings:
    engine: str
    voice: str
    reference: str | None = None
    transcript: str | None = None
    speed: float = 1.0
    steps: int = 32
    chunk_size: int = 3


@contextmanager
def narrator(settings, status):
    if settings.engine == "pocket":
        voice = PocketVoice.PocketVoice(settings.reference, settings.voice, status)
        yield voice.synthesize
        return

    if not VoiceCore.ensure_model_loaded(status_cb=status):
        raise RuntimeError("Failed to load OmniVoice.")
    ref = settings.reference
    if ref and not settings.transcript:
        ref = VoiceCore.prepare_ref_audio(ref)
        if not ref:
            raise ValueError("Unable to prepare the reference recording.")

    def synthesize(text, path, stop_event):
        return VoiceCore.synthesize_audio(
            text, str(path), voice=settings.voice, ref_audio_path=ref,
            ref_text=settings.transcript, speed=settings.speed, num_step=settings.steps,
            stop_event=stop_event, prepare_ref=False,
        )

    try:
        yield synthesize
    finally:
        if ref and ref != settings.reference:
            Path(ref).unlink(missing_ok=True)


def merge_audio(files, output):
    """Write beside the destination so a failed export preserves the previous file."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        merged = Path(temp) / ("book" + output.suffix.lower())
        if merged.suffix == ".wav":
            rate = sf.info(files[0]).samplerate
            with sf.SoundFile(merged, "w", samplerate=rate, channels=1, subtype="PCM_16") as target:
                for path in files:
                    with sf.SoundFile(path) as source:
                        if source.samplerate != rate or source.channels != 1:
                            raise ValueError(f"Incompatible audio in {path}")
                        for block in source.blocks(blocksize=65536, dtype="int16"):
                            target.write(block)
        else:
            listing = Path(temp) / "chunks.txt"
            with listing.open("w", encoding="utf-8") as handle:
                for path in files:
                    escaped = path.resolve().as_posix().replace("'", "'\\''")
                    handle.write(f"file '{escaped}'\n")
            bundled = Path(__file__).parent / "ffmpeg" / "ffmpeg.exe"
            result = subprocess.run(
                [str(bundled) if bundled.is_file() else "ffmpeg", "-nostdin", "-v", "error",
                 "-f", "concat", "-safe", "0", "-i", str(listing), "-c:a", "libmp3lame",
                 "-q:a", "2", str(merged)],
                capture_output=True, text=True, errors="replace",
            )
            if result.returncode or not merged.stat().st_size:
                raise RuntimeError(f"MP3 export failed: {result.stderr.strip()}")
        os.replace(merged, output)


def render(text, settings, directory, output, overwrite, stop, status, progress, loading):
    sentences = VoiceCore.split_into_sentences(text.strip())
    if not sentences:
        raise ValueError("No text found to synthesize.")
    chunks = VoiceCore.group_sentences(sentences, settings.chunk_size)
    directory.mkdir(parents=True, exist_ok=True)
    prefix = "output" if settings.chunk_size == 1 else f"output_c{settings.chunk_size}"
    if settings.engine == "pocket":
        prefix += "_pocket"
    files = [directory / f"{prefix}_{i}.wav" for i in range(1, len(chunks) + 1)]
    if settings.reference:
        ref = Path(settings.reference).resolve()
        if ref in (path.resolve() for path in files) or (output and ref == output.resolve()):
            raise ValueError("Choose a destination separate from the voice recording.")

    total = len(files)
    skipped = failed = words = generated = 0
    elapsed = 0.0
    synthesize = None
    progress(0, total, "")
    with ExitStack() as stack:
        temp = stack.enter_context(tempfile.TemporaryDirectory(dir=directory))
        for number, (chunk, path) in enumerate(zip(chunks, files), 1):
            if stop.is_set():
                break
            if not overwrite and path.is_file() and path.stat().st_size:
                skipped += 1
                progress(number, total, f"Resumed chunk {number}/{total}")
                continue
            if synthesize is None:
                loading("indeterminate")
                try:
                    synthesize = stack.enter_context(narrator(settings, status))
                finally:
                    loading("determinate")
                progress(number - 1, total, "")
            status(f"Generating chunk {number}/{total}...")
            start = time.perf_counter()
            pending = Path(temp) / path.name
            for attempt in range(1, 4):
                if stop.is_set():
                    break
                try:
                    if not synthesize(chunk, pending, stop):
                        raise RuntimeError("No audio generated.")
                    os.replace(pending, path)
                    break
                except Exception as exc:
                    if stop.is_set():
                        break
                    status(f"Chunk {number}, attempt {attempt} failed: {exc}")
                    if attempt < 3:
                        stop.wait(1)
            else:
                failed += 1
                continue
            if stop.is_set():
                break
            elapsed += time.perf_counter() - start
            generated += 1
            words += len(chunk.split())
            eta = elapsed / generated * (total - number)
            speed = words / elapsed if elapsed else 0.0
            progress(number, total, f"Chunk {number}/{total} | {speed:.1f} words/sec | ETA {eta:.0f}s")
            gc.collect()
    if stop.is_set():
        status("Stopped. Completed WAVs are available to resume.")
        return
    if failed:
        raise RuntimeError(f"{failed} chunks failed. Run again to retry missing chunks.")
    if output is None:
        status(f"Done. {total} WAVs ready, including {skipped} existing.")
        return
    status(f"Exporting {output.name}...")
    merge_audio(files, output)
    for path in files:
        path.unlink(missing_ok=True)
    status(f"Saved {output}")
