"""WAV generation and playback utility for Kokoro TTS."""

import ctypes
import os
import tempfile
import wave

import numpy as np
import winsound

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CHIME_PATH = os.path.join(_SCRIPT_DIR, "chime_ent.mp3")

_winmm = ctypes.windll.winmm
_mci_buf = ctypes.create_unicode_buffer(256)
_mci_counter = 0


def _mci_play(path, volume=500):
    """Play any audio file (WAV, MP3, etc.) via Windows MCI. Blocks until done.

    volume: 0-1000 (MCI scale). Default 500 = half volume.
    """
    global _mci_counter
    _mci_counter += 1
    alias = f"tts{_mci_counter}"
    _winmm.mciSendStringW(f'open "{path}" type mpegvideo alias {alias}', _mci_buf, 256, 0)
    _winmm.mciSendStringW(f"setaudio {alias} volume to {volume}", _mci_buf, 256, 0)
    _winmm.mciSendStringW(f"play {alias} wait", _mci_buf, 256, 0)
    _winmm.mciSendStringW(f"close {alias}", _mci_buf, 256, 0)


def play_chime():
    """Play the communicator chime. Blocks until done."""
    if os.path.exists(CHIME_PATH):
        _mci_play(CHIME_PATH)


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
        winsound.PlaySound(path, winsound.SND_FILENAME)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def play_async(samples: np.ndarray, sample_rate: int) -> str:
    """Generate WAV and play asynchronously. Returns temp path (caller cleans up)."""
    path = samples_to_wav(samples, sample_rate)
    winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
    return path


def stop_playback():
    """Stop any currently playing audio."""
    winsound.PlaySound(None, winsound.SND_PURGE)
