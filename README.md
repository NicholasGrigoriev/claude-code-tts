# Claude-TTS

Local text-to-speech voice feedback for [Claude Code](https://docs.anthropic.com/en/docs/claude-code). Uses [Kokoro-ONNX](https://github.com/thewh1teagle/kokoro-onnx) for fast, offline speech synthesis with a persistent HTTP server that keeps the model warm between requests.

Claude decides **when** to speak and **what** to say — either through instructions in your `CLAUDE.md`, or automatically via a lightweight Haiku-based decision hook that evaluates each response.

## Setup

```bash
# Clone the repository
git clone https://github.com/NicholasGrigoriev/claude-code-tts.git
cd claude-code-tts

# Install dependencies (requires uv — https://docs.astral.sh/uv/)
uv sync

# Download models (~338MB) and verify with test audio
uv run python setup.py
```

## Usage

### Server (recommended)

The server loads the model once and keeps it in memory for instant responses:

```bash
# Start in foreground
uv run python server.py

# Or start as background process (idempotent — safe to call repeatedly)
uv run python server.py --ensure-running
```

Send requests:

```bash
# Speak
curl -X POST http://localhost:7951/speak \
  -H "Content-Type: application/json" \
  -d '{"text": "The migration is complete, all tests pass."}'

# Health check
curl http://localhost:7951/health

# Stop current playback
curl -X POST http://localhost:7951/stop
```

### CLI (cold start)

For one-off use without the server. Model loads fresh each time (~3-5s):

```bash
uv run python speak.py "Hello, world"
uv run python speak.py "Hello" bm_lewis   # specify voice
```

## API

### `POST /speak`

| Field | Default | Description |
|-------|---------|-------------|
| `text` | *(required)* | Text to speak |
| `voice` | `bm_lewis` | Kokoro voice ID (see [Voices](#voices)) |
| `chime` | `true` | Play a chime before and after speech |
| `chime_delay` | `0.4` | Seconds between opening chime and speech |
| `chime_end_delay` | `0.2` | Seconds between speech and closing chime |

### `GET /health`

Returns `{"status": "ready"}` when the model is loaded.

### `POST /stop`

Cancels current playback immediately.

## Claude Code Integration

There are two approaches to making Claude speak — you can use either or both.

### Approach 1: Manual (CLAUDE.md instructions)

Add instructions to your `~/.claude/CLAUDE.md` telling Claude when and how to call the TTS server. This gives you full control over the voice personality and behavior.

Example instructions to add to your `CLAUDE.md`:

```markdown
## Voice Feedback

A local TTS server runs on `localhost:7951`. Use it to give audio feedback
when appropriate. Call via Bash (run_in_background):

    curl -s -X POST http://localhost:7951/speak -H "Content-Type: application/json" -d '{"text": "your message here"}'

**When to speak:**
- After completing a significant task (not trivial edits — real work that took multiple steps)
- When you need the user's attention and they may have stepped away
- When a background agent finishes important work
- When something unexpected happens that needs a decision

**When NOT to speak:**
- Mid-conversation when the user is clearly engaged and watching
- After trivial changes (fixing a typo, adding a line)
- When you just answered a question — the text response is enough
- Repeatedly in quick succession — one voice message per logical milestone

**How to speak:**
- Keep it to one short sentence, two max
- Be specific about what happened: "The API refactoring is done, all tests pass" not "I'm done"
```

You can customize the personality, tone, and speaking rules to match your preferences.

### Approach 2: Autonomous (Stop hook with Haiku)

The `hook_stop.py` script runs automatically after every Claude response. It reads the conversation transcript, sends the last few messages to Claude Haiku (fast and cheap), and Haiku decides whether the response warrants an audio notification. If yes, it crafts a short spoken message and sends it to the TTS server.

This approach requires no `CLAUDE.md` changes — the hook handles everything autonomously.

### Auto-start server on session start

Add a `SessionStart` hook to `~/.claude/settings.json` so the TTS server starts automatically whenever you open Claude Code:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "*",
        "hooks": [
          {
            "type": "command",
            "command": "python /path/to/claude-tts/server.py --ensure-running",
            "timeout": 15
          }
        ]
      }
    ]
  }
}
```

Replace `/path/to/claude-tts` with the actual path to your clone.

### Enable the autonomous Stop hook

To enable automatic voice decisions, add a `Stop` hook to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "Stop": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "python /path/to/claude-tts/hook_stop.py",
            "timeout": 30,
            "async": true
          }
        ]
      }
    ]
  }
}
```

The `async: true` flag ensures the hook doesn't block Claude's response. The hook is guarded against recursion — it won't trigger on its own Haiku subprocess.

### Full settings.json example

Here is a complete example with both hooks enabled:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "*",
        "hooks": [
          {
            "type": "command",
            "command": "python /path/to/claude-tts/server.py --ensure-running",
            "timeout": 15
          }
        ]
      }
    ],
    "Stop": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "python /path/to/claude-tts/hook_stop.py",
            "timeout": 30,
            "async": true
          }
        ]
      }
    ]
  }
}
```

### Customizing the voice personality prompt

The autonomous hook uses a default neutral prompt. To customize the personality of voice notifications, create a `prompt.txt` file in the project directory:

```bash
# Example: give it a personality
cat > /path/to/claude-tts/prompt.txt << 'EOF'
You are a cheerful assistant who speaks with enthusiasm.
Use short, energetic phrases when reporting status updates.
EOF
```

The `prompt.txt` file should contain a short personality description (1-3 sentences). It gets injected into the decision prompt that Haiku uses to craft spoken messages. If the file doesn't exist, a generic neutral prompt is used.

Example personalities:

```
# Dry and professional
You are a concise technical assistant. Report status in brief, factual statements.

# Enthusiastic
You are an upbeat assistant who celebrates wins and stays encouraging through setbacks.

# British wit (the original)
You are a British theoretical physicist turned software engineer. You speak with dry wit,
British colloquialisms, and drop natural sci-fi references.
```

## Voices

Voice IDs follow [Kokoro's naming convention](https://github.com/thewh1teagle/kokoro-onnx). The prefix determines language:

| Prefix | Language |
|--------|----------|
| `a` | American English |
| `b` | British English |
| `e` | Spanish |
| `f` | French |
| `h` | Hindi |
| `i` | Italian |
| `j` | Japanese |
| `p` | Brazilian Portuguese |
| `z` | Mandarin |

Default: `bm_lewis` (British male).

## Requirements

- Windows (uses `winsound` and Windows MCI for audio playback)
- Python >= 3.10
- [uv](https://docs.astral.sh/uv/) package manager
- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) CLI (for hook integration)
