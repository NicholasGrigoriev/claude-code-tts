"""Persistent HTTP TTS server. Loads Kokoro once, keeps it warm.

Usage:
    python server.py                 # Run server in foreground
    python server.py --ensure-running  # Start as background process if not already up
"""

import argparse
import atexit
import json
import os
import sys
import tempfile
import threading
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn

import winsound

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from play import samples_to_wav, stop_playback, play_chime

MODEL_PATH = os.path.join(SCRIPT_DIR, "models", "kokoro-v1.0.onnx")
VOICES_PATH = os.path.join(SCRIPT_DIR, "models", "voices-v1.0.bin")
PID_FILE = os.path.join(tempfile.gettempdir(), "claude_tts.pid")

HOST = "localhost"
PORT = 7951

LANG_MAP = {
    "a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr",
    "h": "hi", "i": "it", "j": "ja", "p": "pt-br", "z": "cmn",
}

kokoro = None
gen_lock = threading.Lock()
DEFAULT_CHIME_DELAY = 0.4  # seconds between open chime and speech
DEFAULT_CHIME_END_DELAY = 0.2  # seconds between speech and close chime


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class TTSHandler(BaseHTTPRequestHandler):

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"status": "ready"})
        else:
            self._json(404, {"error": "not found"})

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
            body = json.loads(self.rfile.read(length)) if length else {}
            text = body.get("text", "")
            voice = body.get("voice", "bm_lewis")
            chime = body.get("chime", True)
            chime_delay = body.get("chime_delay", DEFAULT_CHIME_DELAY)
            chime_end_delay = body.get("chime_end_delay", DEFAULT_CHIME_END_DELAY)

            if not text:
                self._json(400, {"error": "text is required"})
                return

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
                winsound.PlaySound(path, winsound.SND_FILENAME)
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
    DETACHED = 0x00000008
    NEW_GROUP = 0x00000200

    proc = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__)],
        creationflags=DETACHED | NEW_GROUP,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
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
