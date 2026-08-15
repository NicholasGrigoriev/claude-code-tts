"""Persistent HTTP TTS server. Loads Kokoro once, keeps it warm.

Usage:
    python server.py                 # Run server in foreground
    python server.py --ensure-running  # Start as background process if not already up
"""

import argparse
import atexit
import json
import os
import re
import sys
import tempfile
import threading
import time
import unicodedata
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from play import samples_to_wav, stop_playback, play_chime, play_file_sync

MODEL_PATH = os.path.join(SCRIPT_DIR, "models", "kokoro-v1.0.onnx")
VOICES_PATH = os.path.join(SCRIPT_DIR, "models", "voices-v1.0.bin")
PID_FILE = os.path.join(tempfile.gettempdir(), "claude_tts.pid")

HOST = "localhost"
PORT = 7951
LOG_FILE = os.path.join(SCRIPT_DIR, "tts_history.jsonl")
MAX_LOG_LINES = 50

LANG_MAP = {
    "a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr",
    "h": "hi", "i": "it", "j": "ja", "p": "pt-br", "z": "cmn",
}

kokoro = None
gen_lock = threading.Lock()
log_lock = threading.Lock()


def sanitize_text(text):
    """Clean text for TTS: normalize unicode, strip symbols that shouldn't be spoken."""
    # Normalize unicode (handles composed vs decomposed forms)
    text = unicodedata.normalize("NFKC", text)
    # Replace dashes, hyphens, minuses, horizontal bars with a comma-pause
    text = re.sub(r"[\u2012\u2013\u2014\u2015\u2212\uFE58\uFE63\uFF0D]", ", ", text)
    # Replace bullet points and list markers
    text = re.sub(r"[\u2022\u2023\u2043\u25E6\u25AA\u25AB\u2219]", " ", text)
    # Replace ellipsis character with three dots (TTS handles those better)
    text = text.replace("\u2026", "...")
    # Replace smart quotes with plain quotes
    text = re.sub(r"[\u2018\u2019\u201A\u201B]", "'", text)
    text = re.sub(r"[\u201C\u201D\u201E\u201F]", '"', text)
    # Strip other non-printable / symbol unicode that TTS would mangle
    text = re.sub(r"[^\x20-\x7E\n\t]", " ", text)
    # Collapse multiple spaces / comma-space runs
    text = re.sub(r"(\s*,\s*)+", ", ", text)
    text = re.sub(r"  +", " ", text)
    return text.strip()


def log_request(text, voice):
    """Append a speak request to the JSONL history file, keeping last MAX_LOG_LINES."""
    from datetime import datetime
    entry = json.dumps({
        "timestamp": datetime.now().isoformat(),
        "text": text,
        "voice": voice
    })
    with log_lock:
        try:
            lines = []
            if os.path.exists(LOG_FILE):
                with open(LOG_FILE, "r", encoding="utf-8") as f:
                    lines = f.readlines()
            lines.append(entry + "\n")
            lines = lines[-MAX_LOG_LINES:]
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.writelines(lines)
        except OSError:
            pass
DEFAULT_CHIME_DELAY = 0.4  # seconds between open chime and speech
DEFAULT_CHIME_END_DELAY = 0.2  # seconds between speech and close chime


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class TTSHandler(BaseHTTPRequestHandler):

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"status": "ready"})
        elif self.path.startswith("/history"):
            self._handle_history()
        else:
            self._json(404, {"error": "not found"})

    def _handle_history(self):
        try:
            # Parse ?n=5 from query string, default 5
            count = 5
            if "?" in self.path:
                params = dict(p.split("=") for p in self.path.split("?")[1].split("&") if "=" in p)
                count = int(params.get("n", 5))
            lines = []
            if os.path.exists(LOG_FILE):
                with open(LOG_FILE, "r", encoding="utf-8") as f:
                    lines = f.readlines()
            entries = [json.loads(l) for l in lines[-count:]]
            self._json(200, entries)
        except Exception as e:
            self._json(500, {"error": str(e)})

    def do_POST(self):
        if self.path == "/speak":
            self._handle_speak()
        elif self.path == "/stop":
            stop_playback()
            self._json(200, {"status": "stopped"})
        else:
            self._json(404, {"error": "not found"})

    def _handle_speak(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if length else b""
            # Decode robustly: try UTF-8 first, fall back to latin-1
            try:
                decoded = raw.decode("utf-8")
            except UnicodeDecodeError:
                decoded = raw.decode("latin-1")
            body = json.loads(decoded) if decoded else {}
            text = sanitize_text(body.get("text", ""))
            voice = body.get("voice", "bm_lewis")
            chime = body.get("chime", True)
            chime_delay = body.get("chime_delay", DEFAULT_CHIME_DELAY)
            chime_end_delay = body.get("chime_end_delay", DEFAULT_CHIME_END_DELAY)

            if not text:
                self._json(400, {"error": "text is required"})
                return

            log_request(text, voice)
            stop_playback()

            # Generate speech while chime plays / before playback
            lang = LANG_MAP.get(voice[0], "en-us")
            with gen_lock:
                samples, sr = kokoro.create(text, voice=voice, speed=1.0, lang=lang)
            samples = samples * 0.5

            # Play chime -> delay -> speech
            if chime:
                play_chime()
                if chime_delay > 0:
                    time.sleep(chime_delay)

            path = samples_to_wav(samples, sr)
            try:
                play_file_sync(path)
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass

            # End chime
            if chime:
                if chime_end_delay > 0:
                    time.sleep(chime_end_delay)
                play_chime()

            self._json(200, {"status": "done"})
        except Exception as e:
            self._json(500, {"error": str(e)})

    def _json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def check_health():
    """Return True if the server is already responding."""
    import urllib.request
    try:
        req = urllib.request.Request(f"http://{HOST}:{PORT}/health")
        with urllib.request.urlopen(req, timeout=2) as resp:
            return json.loads(resp.read()).get("status") == "ready"
    except Exception:
        return False


def ensure_running():
    """Start as a detached background process if not already up."""
    if check_health():
        print("Claude-TTS already running")
        return

    import subprocess

    # start_new_session detaches from the calling terminal, so the server
    # outlives the hook that spawned it (the Linux equivalent of the old
    # CREATE_NO_WINDOW flag).
    proc = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__)],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )

    for _ in range(30):
        time.sleep(0.5)
        if check_health():
            print(f"Claude-TTS started (PID {proc.pid})")
            return

    print("Warning: Claude-TTS may not have started", file=sys.stderr)


def main():
    global kokoro

    parser = argparse.ArgumentParser(description="Claude-TTS Server")
    parser.add_argument("--ensure-running", action="store_true",
                        help="Start as background process if not already running")
    args = parser.parse_args()

    if args.ensure_running:
        ensure_running()
        return

    from kokoro_onnx import Kokoro

    kokoro = Kokoro(MODEL_PATH, VOICES_PATH)

    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))
    atexit.register(lambda: os.unlink(PID_FILE) if os.path.exists(PID_FILE) else None)

    server = ThreadingHTTPServer((HOST, PORT), TTSHandler)
    print(f"Claude-TTS listening on {HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
