"""WAV generation and playback utility for Kokoro TTS.

Linux port: the original used winsound + Windows MCI (ctypes.windll.winmm).
Here playback shells out to ffplay/mpv/paplay, which speak to PipeWire.
Public API is unchanged, so server.py and the hooks call it the same way.
"""

import os
import shutil
import subprocess
import tempfile
import threading
import wave

import numpy as np

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CHIME_PATH = os.path.join(_SCRIPT_DIR, "chime_ent.mp3")

# Live playback processes, so stop_playback() can cut them off mid-sentence
# the way SND_PURGE used to.
_procs = []
_procs_lock = threading.Lock()


def _build_cmd(path, volume_pct):
    """Command line for playing `path` at `volume_pct` (0-100), no window, no output."""
    if shutil.which("ffplay"):
        return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet",
                "-af", f"volume={volume_pct / 100:.2f}", path]
    if shutil.which("mpv"):
        return ["mpv", "--no-video", "--really-quiet",
                f"--volume={volume_pct}", path]
    if shutil.which("paplay"):
        # paplay is WAV-only; volume is on a 0-65536 scale
        return ["paplay", f"--volume={int(volume_pct * 655.36)}", path]
    raise RuntimeError("No audio player found (install ffmpeg, mpv, or libpulse)")


def _spawn(path, volume_pct):
    proc = subprocess.Popen(
        _build_cmd(path, volume_pct),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )
    with _procs_lock:
        _procs.append(proc)
    return proc


def _reap():
    """Drop finished processes from the tracking list."""
    with _procs_lock:
        _procs[:] = [p for p in _procs if p.poll() is None]


def _play_file(path, volume_pct=100, block=True):
    proc = _spawn(path, volume_pct)
    if block:
        proc.wait()
        _reap()
    return proc


def play_chime():
    """Play the communicator chime at half volume. Blocks until done."""
    if os.path.exists(CHIME_PATH):
        _play_file(CHIME_PATH, volume_pct=50, block=True)


def play_file_sync(path, volume_pct=100):
    """Play an existing audio file synchronously (blocks until done)."""
    _play_file(path, volume_pct=volume_pct, block=True)


def samples_to_wav(samples: np.ndarray, sample_rate: int) -> str:
    """Convert float32 samples to a WAV temp file. Returns path."""
    pcm = (samples * 32767).astype(np.int16)
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def play_sync(samples: np.ndarray, sample_rate: int):
    """Generate WAV and play synchronously (blocks until done)."""
    path = samples_to_wav(samples, sample_rate)
    try:
        _play_file(path, block=True)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def play_async(samples: np.ndarray, sample_rate: int) -> str:
    """Generate WAV and play asynchronously. Returns temp path (caller cleans up)."""
    path = samples_to_wav(samples, sample_rate)
    _play_file(path, block=False)
    return path


def stop_playback():
    """Stop any currently playing audio."""
    with _procs_lock:
        live = list(_procs)
        _procs.clear()
    for proc in live:
        if proc.poll() is None:
            proc.terminate()
    for proc in live:
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
