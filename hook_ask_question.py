"""PreToolUse hook for AskUserQuestion: alerts immediately when Claude has a
question, before the ~60s AFK auto-advance timer can silently expire.

Unlike hook_stop.py, this does NOT call an LLM to judge whether to speak —
it always speaks, picking one of a few short phrases at random. Runs async
so it never delays the question dialog from appearing.
"""

import json
import random
import sys
import urllib.request

TTS_URL = "http://localhost:7951/speak"

PHRASES = [
    "Claude has a question for you.",
    "Got a question waiting for you.",
    "Need your input over here.",
    "Quick question when you get a second.",
    "Heads up, Claude's waiting on an answer.",
]


def check_tts_server():
    try:
        req = urllib.request.Request("http://localhost:7951/health")
        with urllib.request.urlopen(req, timeout=1) as resp:
            return json.loads(resp.read()).get("status") == "ready"
    except Exception:
        return False


def main():
    # Drain stdin (hook input JSON) even though we don't need its contents.
    try:
        sys.stdin.read()
    except Exception:
        pass

    if not check_tts_server():
        return

    text = random.choice(PHRASES)
    try:
        data = json.dumps({"text": text}).encode()
        req = urllib.request.Request(
            TTS_URL,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=10)
    except Exception:
        pass


if __name__ == "__main__":
    main()
