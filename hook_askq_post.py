"""PostToolUse hook for AskUserQuestion: if the tool result carries
afkTimeoutMs, the built-in AFK auto-advance fired (no real answer was
given). Speak a distinct alert and hard-stop the turn via continue:false
instead of letting the model proceed with "best judgment" defaults.

The AFK countdown itself (~60s, "Continue in Ns · any key to stay") is a
hardcoded terminal UI timer with no hook seam — it cannot be paused or
extended from here. This only catches it AFTER it already fired.
"""

import json
import os
import sys
import urllib.request

TTS_URL = "http://localhost:7951/speak"
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "askq_post_debug.log")


def speak(text):
    try:
        data = json.dumps({"text": text}).encode()
        req = urllib.request.Request(
            TTS_URL, data=data, headers={"Content-Type": "application/json"}
        )
        urllib.request.urlopen(req, timeout=10)
    except Exception:
        pass


def extract_afk_timeout(tool_response):
    if not isinstance(tool_response, dict):
        return None
    if "afkTimeoutMs" in tool_response:
        return tool_response["afkTimeoutMs"]
    data = tool_response.get("data")
    if isinstance(data, dict) and "afkTimeoutMs" in data:
        return data["afkTimeoutMs"]
    return None


def main():
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw)
    except Exception:
        return

    # First-fire verification: this hook's afkTimeoutMs location is a
    # best guess reverse-engineered from the binary, not doc-confirmed.
    # Logging the raw payload lets us verify the real shape once it fires.
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(raw + "\n")
    except Exception:
        pass

    afk_ms = extract_afk_timeout(payload.get("tool_response"))
    if afk_ms is None:
        return  # a real answer was given — nothing to do

    speak("Question timed out with no response. Stopping here.")
    print(json.dumps({
        "continue": False,
        "stopReason": (
            f"AskUserQuestion timed out after {afk_ms}ms with no response "
            "— halting instead of proceeding with defaults."
        ),
    }))


if __name__ == "__main__":
    main()
