"""One-time setup: download Kokoro model files and verify."""

import os
import sys
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(SCRIPT_DIR, "models")

FILES = {
    "kokoro-v1.0.onnx": {
        "url": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
        "size_mb": 300,
    },
    "voices-v1.0.bin": {
        "url": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
        "size_mb": 38,
    },
}


def download(name, url, dest):
    """Download with progress indicator."""
    print(f"Downloading {name}...")
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req) as resp:
        total = int(resp.headers.get("Content-Length", 0))
        downloaded = 0
        chunk_size = 1024 * 1024
        with open(dest, "wb") as f:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = downloaded * 100 // total
                    mb = downloaded // (1024 * 1024)
                    total_mb = total // (1024 * 1024)
                    print(f"\r  {mb}/{total_mb} MB ({pct}%)", end="", flush=True)
        print()


def main():
    os.makedirs(MODEL_DIR, exist_ok=True)

    for name, info in FILES.items():
        dest = os.path.join(MODEL_DIR, name)
        if os.path.exists(dest):
            size = os.path.getsize(dest)
            expected_min = info["size_mb"] * 1024 * 1024 * 0.8
            if size > expected_min:
                print(f"{name}: already present ({size // (1024 * 1024)} MB)")
                continue
            print(f"{name}: file too small ({size} bytes), re-downloading")
        download(name, info["url"], dest)

    print("\nVerifying models...")
    from kokoro_onnx import Kokoro

    kokoro = Kokoro(
        os.path.join(MODEL_DIR, "kokoro-v1.0.onnx"),
        os.path.join(MODEL_DIR, "voices-v1.0.bin"),
    )

    samples, sr = kokoro.create("Setup complete.", voice="bm_lewis", speed=1.0, lang="en-gb")
    print(f"Generated test audio: {len(samples)} samples at {sr} Hz")

    sys.path.insert(0, SCRIPT_DIR)
    from play import play_sync

    print("Playing test audio...")
    play_sync(samples, sr)
    print("\nSetup complete. All models verified.")


if __name__ == "__main__":
    main()
