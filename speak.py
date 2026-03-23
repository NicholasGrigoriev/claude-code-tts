"""CLI one-shot TTS. Cold start (~3-5s model load). For testing or when server isn't running."""

import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(SCRIPT_DIR, "models", "kokoro-v1.0.onnx")
VOICES_PATH = os.path.join(SCRIPT_DIR, "models", "voices-v1.0.bin")

LANG_MAP = {
    "a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr",
    "h": "hi", "i": "it", "j": "ja", "p": "pt-br", "z": "cmn",
}


def main():
    if len(sys.argv) < 2:
        print("Usage: speak.py <text> [voice]", file=sys.stderr)
        sys.exit(1)

    text = sys.argv[1]
    voice = sys.argv[2] if len(sys.argv) > 2 else "bm_lewis"

    from kokoro_onnx import Kokoro
    from play import play_sync

    kokoro = Kokoro(MODEL_PATH, VOICES_PATH)
    lang = LANG_MAP.get(voice[0], "en-us")
    samples, sr = kokoro.create(text, voice=voice, speed=1.0, lang=lang)
    play_sync(samples, sr)


if __name__ == "__main__":
    main()
