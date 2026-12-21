"""Command-line entry point for Voice Clone Studio."""

import argparse
import hashlib
import sys
import threading
from pathlib import Path


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Voice Clone Studio — render local speech and audiobooks.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", help="Text to speak directly")
    source.add_argument("--input", type=Path, nargs="+", help="TXT, EPUB or PDF files, or a folder of documents")
    parser.add_argument("--output", required=True, type=Path, help="WAV or MP3 filename, or a batch destination folder")
    parser.add_argument("--format", choices=("wav", "mp3"), help="Batch format (default: mp3)")
    parser.add_argument("--engine", choices=("omnivoice", "pocket"), default="omnivoice")
    voice = parser.add_mutually_exclusive_group()
    voice.add_argument("--voice", type=Path, help="Reference WAV or MP3 to clone")
    voice.add_argument("--preset", type=str.lower, help="alba (default), marius, javert, jean, fantine, cosette, eponine, azelma")
    parser.add_argument("--speed", type=float, help="OmniVoice speed from 0.5 to 2.0")
    parser.add_argument("--steps", type=int, help="OmniVoice diffusion steps from 4 to 32")
    parser.add_argument("--chunk-size", type=int, default=3, help="Sentences per chunk, 1 to 10 (default: 3)")
    parser.add_argument("--overwrite", action="store_true", help="Regenerate chunks and replace completed output")
    args = parser.parse_args(argv)
    if args.engine == "pocket" and (args.speed is not None or args.steps is not None):
        parser.error("--speed and --steps require OmniVoice")
    if args.speed is not None and not 0.5 <= args.speed <= 2:
        parser.error("--speed must be between 0.5 and 2")
    if args.steps is not None and not 4 <= args.steps <= 32:
        parser.error("--steps must be between 4 and 32")
    if not 1 <= args.chunk_size <= 10:
        parser.error("--chunk-size must be between 1 and 10")
    if args.voice and (not args.voice.is_file() or args.voice.suffix.lower() not in (".mp3", ".wav")):
        parser.error("--voice must point to an existing WAV or MP3")
    if args.text is not None and not args.text.strip():
        parser.error("--text cannot be blank")

    documents = []
    batch = False
    for path in args.input or []:
        if path.is_dir():
            batch = True
            documents.extend(sorted(item for item in path.iterdir()
                                    if item.is_file() and item.suffix.lower() in (".txt", ".epub", ".pdf")))
        elif path.is_file() and path.suffix.lower() in (".txt", ".epub", ".pdf"):
            documents.append(path)
        else:
            parser.error(f"Missing or unsupported document: {path}")
    if args.input and not documents:
        parser.error("No supported documents found")
    args.batch = batch or len(documents) > 1 or bool(args.format)
    if args.batch:
        if args.output.is_file() or args.output.suffix.lower() in (".wav", ".mp3"):
            parser.error("Batch output must be a directory")
        jobs = [(doc, args.output / f"{doc.stem}.{args.format or 'mp3'}") for doc in documents]
    else:
        if args.output.is_dir() or args.output.suffix.lower() not in (".wav", ".mp3"):
            parser.error("Choose a .wav or .mp3 output filename")
        jobs = [(documents[0] if documents else None, args.output)]
    if not jobs:
        parser.error("--format requires document input")
    destinations = {output.resolve() for _, output in jobs}
    if len(destinations) != len(jobs):
        parser.error("Multiple documents would write the same filename")
    if args.voice and args.voice.resolve() in destinations:
        parser.error("Output would replace the reference recording")
    return parser, args, jobs


def status(message):
    print(message, file=sys.stderr, flush=True)


def progress(done, total, message):
    if message:
        status(f"[{done / total:.0%}] {message}")


def main(argv=None):
    parser, args, jobs = parse_args(argv)
    import audiobook
    from filelock import FileLock, Timeout

    presets = (audiobook.PocketVoice.PRESET_VOICES if args.engine == "pocket"
               else audiobook.VoiceCore.OMNIVOICE_PRESETS)
    if args.preset and args.preset not in presets:
        parser.error(f"Unknown preset. Choose from {', '.join(presets)}")
    settings = audiobook.Settings(
        engine=args.engine, voice=args.preset or "alba",
        reference=str(args.voice.resolve()) if args.voice else None,
        speed=args.speed or 1.0, steps=args.steps or 32, chunk_size=args.chunk_size,
    )
    signature = hashlib.sha256(repr(settings).encode())
    if args.voice:
        with args.voice.open("rb") as recording:
            for block in iter(lambda: recording.read(1024 * 1024), b""):
                signature.update(block)

    failed = False
    for index, (document, output) in enumerate(jobs, 1):
        status(f"[{index}/{len(jobs)}] {document or 'Direct text'} -> {output}")
        try:
            cache = output.parent / ".voiceclone"
            cache.mkdir(parents=True, exist_ok=True)
            with FileLock(str(cache / (output.name + ".lock")), timeout=0):
                if output.exists() and not args.overwrite:
                    if args.batch and output.is_file() and output.stat().st_size:
                        status(f"Skipping existing file: {output}")
                        continue
                    raise FileExistsError(f"{output} already exists. Use --overwrite to replace it.")
                text = audiobook.load_document(document) if document else args.text
                key = signature.copy()
                key.update(text.encode("utf-8"))
                folder = cache / f"{output.name}-{key.hexdigest()[:20]}"
                audiobook.render(
                    text, settings, folder, output, args.overwrite, threading.Event(),
                    status, progress, lambda mode: None,
                )
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
        except Timeout:
            status(f"Another job is writing {output}")
            failed = True
        except Exception as exc:
            status(f"Error rendering {output}: {exc}")
            failed = True
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        status("Interrupted. Repeat the command to resume completed chunks.")
        sys.exit(130)
    except (ImportError, OSError) as exc:
        status(f"Error: {exc}")
        sys.exit(1)
