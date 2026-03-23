"""Stop hook: spawns a lightweight Haiku call to decide if Claude should speak.

Runs after every Claude response. Reads the transcript, asks Haiku to evaluate
whether the output warrants an audio notification, and if so, sends the crafted
message to the TTS server.

Personality is customizable: place a prompt.txt file next to this script to
override the default voice personality. See README for details.

Guarded against recursion via CLAUDE_TTS_HOOK env var.
"""

import json
import os
import subprocess
import sys
import urllib.request

TTS_URL = "http://localhost:7951/speak"

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROMPT_FILE = os.path.join(SCRIPT_DIR, "prompt.txt")

DEFAULT_PERSONALITY = (
    "You are a helpful assistant providing audio status updates."
)

DECISION_PROMPT = """{personality}

Your job: decide if the user should get a SHORT audio notification about what just happened.

## Duration signal:
The assistant worked for approximately {duration}. Use this as a key signal:
- Under 1 minute: likely a quick answer or trivial edit — lean towards NO_SPEAK
- 1-3 minutes: moderate work — use the content-based rules below to decide
- 3-5 minutes: significant work — the user has likely context-switched, strongly lean towards SPEAK
- 5+ minutes: ALWAYS SPEAK — the user has almost certainly stepped away and needs a notification

## SPEAK when:
- A significant multi-step task was just completed (refactoring, migration, feature implementation)
- Something unexpected happened that needs the user's decision (build failure, test regression, blocker)
- A long-running task just finished and the user may have stepped away
- A background agent completed important work
- An error or critical issue was encountered that changes the plan

## DO NOT SPEAK when:
- The exchange is clearly interactive back-and-forth (the user is actively watching and typing)
- The response was a trivial edit, a short answer, or a clarification
- The response is just asking the user a question (they'll read it)
- The response is mid-task status (not a completion or blocker)
- The last assistant message is very short (a few sentences of chat)

Note: Duration rules take priority. If work took 5+ minutes, ALWAYS speak regardless of content rules.

## Last exchange:
{exchange}

## Your response:
If the user should be notified, respond with ONLY the message to speak (1-2 sentences max).
Be SPECIFIC about what happened. No quotes, no prefixes.

If the user should NOT be notified, respond with exactly: NO_SPEAK"""


def load_personality():
    """Load personality from prompt.txt if it exists, otherwise use default."""
    if os.path.exists(PROMPT_FILE):
        try:
            with open(PROMPT_FILE, encoding="utf-8") as f:
                text = f.read().strip()
            if text:
                return text
        except OSError:
            pass
    return DEFAULT_PERSONALITY


def read_last_messages(transcript_path, max_messages=6):
    """Read the last few user/assistant text messages from the transcript tail.

    Returns (messages, duration_seconds) where duration_seconds is the time
    between the last user message and the last assistant message, or None
    if timestamps are unavailable.
    """
    messages = []
    last_user_ts = None
    last_assistant_ts = None

    try:
        with open(transcript_path, encoding="utf-8") as f:
            # Only read the tail for efficiency
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            if f.tell() > 0:
                f.readline()  # skip partial line
            lines = f.readlines()
    except OSError:
        return [], None

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if obj.get("type") not in ("user", "assistant"):
                continue
            msg = obj.get("message", {})
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            content = msg.get("content", "")
            timestamp = obj.get("timestamp")

            if isinstance(content, list):
                parts = []
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        parts.append(block["text"])
                text = "\n".join(parts)
            elif isinstance(content, str):
                text = content
            else:
                continue

            # Skip empty or system/command messages
            text = text.strip()
            if not text or text.startswith("<local-command"):
                continue

            if role == "user" and timestamp:
                last_user_ts = timestamp
            elif role == "assistant" and timestamp:
                last_assistant_ts = timestamp

            messages.append({"role": role, "text": text})
        except (json.JSONDecodeError, KeyError):
            continue

    # Compute duration between last user message and last assistant message
    duration = None
    if last_user_ts and last_assistant_ts:
        try:
            from datetime import datetime

            def parse_ts(ts):
                if isinstance(ts, (int, float)):
                    return datetime.fromtimestamp(ts / 1000 if ts > 1e12 else ts)
                if isinstance(ts, str):
                    # ISO 8601
                    return datetime.fromisoformat(ts.replace("Z", "+00:00"))
                return None

            t_user = parse_ts(last_user_ts)
            t_asst = parse_ts(last_assistant_ts)
            if t_user and t_asst and t_asst > t_user:
                duration = (t_asst - t_user).total_seconds()
        except Exception:
            pass

    return messages[-max_messages:], duration


def check_tts_server():
    """Quick health check — don't bother if TTS is down."""
    try:
        req = urllib.request.Request("http://localhost:7951/health")
        with urllib.request.urlopen(req, timeout=1) as resp:
            return json.loads(resp.read()).get("status") == "ready"
    except Exception:
        return False


def main():
    # Guard against recursion from our own claude -p subprocess
    if os.environ.get("CLAUDE_TTS_HOOK"):
        return

    # Read hook input from stdin
    try:
        hook_input = json.loads(sys.stdin.read())
    except Exception:
        return

    transcript_path = hook_input.get("transcript_path")
    if not transcript_path or not os.path.exists(transcript_path):
        return

    # Skip if TTS server isn't running
    if not check_tts_server():
        return

    messages, duration_secs = read_last_messages(transcript_path)
    if not messages:
        return

    # Format duration for the prompt
    if duration_secs is not None:
        mins = int(duration_secs // 60)
        secs = int(duration_secs % 60)
        if mins > 0:
            duration_str = f"{mins} minute{'s' if mins != 1 else ''} {secs} seconds"
        else:
            duration_str = f"{secs} seconds"
    else:
        duration_str = "unknown (timestamps unavailable)"

    # Build the exchange context (truncate long messages)
    exchange = "\n".join(
        f"{'User' if m['role'] == 'user' else 'Assistant'}: "
        f"{m['text'][:600]}"
        for m in messages
    )

    personality = load_personality()
    prompt = DECISION_PROMPT.format(
        personality=personality, duration=duration_str, exchange=exchange
    )

    # Call Haiku — cheap, fast, no tools, no session persistence
    try:
        env = {**os.environ, "CLAUDE_TTS_HOOK": "1"}
        result = subprocess.run(
            ["claude", "-p", "--model", "haiku", "--no-session-persistence", prompt],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        response = result.stdout.strip()
    except Exception:
        return

    if not response or "NO_SPEAK" in response:
        return

    # Send to TTS server
    try:
        data = json.dumps({"text": response}).encode()
        req = urllib.request.Request(
            TTS_URL,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=30)
    except Exception:
        pass


if __name__ == "__main__":
    main()
