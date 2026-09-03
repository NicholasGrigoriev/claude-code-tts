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
# Speak (returns 202 immediately; the clip plays from a queue)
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
| `wait` | `false` | Block until the clip has finished playing (old behaviour) |

**Non-blocking by default.** The request is validated, logged and queued, and the server answers `202 {"status": "queued", "queued": N, "speaking": bool}` within milliseconds. A single worker thread generates and plays clips in arrival order, so two callers speaking at once queue up rather than talking over (or cutting off) each other. With `"wait": true` the response is held until the clip finishes (`200 {"status": "done"}`, or `504` after 120 s).

This matters for Claude Code: because the call returns instantly, Claude can run the `curl` in the **foreground**. Running it as a background task makes Claude Code wake the model again when the task exits (~15 s later, once audio finishes), which produces a pointless extra turn ("TTS delivered…") and fires every `Stop` hook a second time.

### `GET /health`

Returns `{"status": "ready", "speaking": false, "queued": 0}` when the model is loaded. `speaking` is true while a clip is being generated or played; `queued` is the number of clips waiting behind it.

### `GET /history?n=5`

Returns the last `n` `/speak` requests as `[{"timestamp", "text", "voice"}, …]` (newest last, up to 50 kept). The timestamp is the request's arrival time. The Stop hook uses this to avoid speaking twice about the same thing.

### `POST /stop`

Drops every queued clip and cuts off the one playing. Returns `{"status": "stopped", "dropped": N}`.

## Claude Code Integration

There are two approaches to making Claude speak — you can use either or both. They coordinate: the Stop hook is a **safety net** that stays silent whenever something was spoken recently (see [Safety-net behaviour](#safety-net-behaviour)), so enabling both does not make Claude say everything twice.

### Approach 1: Manual (CLAUDE.md instructions)

Add instructions to your `~/.claude/CLAUDE.md` telling Claude when and how to call the TTS server. This gives you full control over the voice personality and behavior.

Add instructions to your `CLAUDE.md` that tell Claude how to call the TTS server, when it should and shouldn't speak, and how to formulate what it says. The key is giving Claude clear criteria to **analyze its own output** and decide whether the result warrants an audio notification — and if so, what specifically to report.

Example instructions to add to your `CLAUDE.md`:

```markdown
## Voice Feedback

A local TTS server runs on `localhost:7951`. Use it to give audio feedback
when appropriate. Call via Bash in the foreground — `/speak` queues the clip
and returns in milliseconds. Never run it with run_in_background: the finished
task would wake you for a pointless extra turn.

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
- Don't narrate what you're about to do, only what's complete or what you need
- Mention concrete results: test counts, file names, error messages — not vague summaries
```

These instructions work because Claude evaluates its own response against the criteria before deciding to call the TTS endpoint. It sees what it just did (edited 12 files, ran tests, hit an error) and applies the rules to decide: is this worth an audio notification, and if so, what's the one-sentence summary?

You can customize the personality and tone by adding style guidance. For example, adding `"Speak in a calm, professional tone"` or `"Be enthusiastic about wins"` changes how Claude formulates the spoken text.

### Approach 2: Autonomous (Stop hook with Haiku)

The `hook_stop.py` script uses Claude Code's [Stop hook](https://docs.anthropic.com/en/docs/claude-code/hooks) to automatically analyze every response and decide whether to speak. Here's how it works:

1. **Trigger:** Claude Code fires the `Stop` hook after every assistant response
2. **Read transcript:** The hook reads the last 6 messages from the session transcript (both user and assistant messages, truncated to 600 chars each)
3. **Ask Haiku:** It spawns a lightweight `claude -p --model haiku` subprocess (the `haiku` alias always resolves to the newest Haiku; override with `LOBSTER_TTS_MODEL=<model>`), passing the conversation excerpt along with a decision prompt that defines when to speak and when to stay silent
4. **Haiku decides:** Haiku analyzes the exchange — was this a significant task completion? An error that needs attention? Or just routine chat? It responds with either a short spoken message or `NO_SPEAK`
5. **Speak or stay silent:** If Haiku returns a message, the hook sends it to the TTS server. If `NO_SPEAK`, nothing happens

The hook also computes how long Claude was working (from transcript timestamps) and uses duration as a key signal: under 1 minute leans towards silence, 3+ minutes strongly leans towards speaking, and 5+ minutes **always** triggers a notification — the user has almost certainly context-switched by then.

The personality of the spoken message is controlled by `prompt.txt` (see [Customizing the voice personality prompt](#customizing-the-voice-personality-prompt)).

This approach requires no `CLAUDE.md` changes — the hook handles everything autonomously. It costs at most one Haiku call per Claude response (fast and cheap), and none at all when the safety net below decides there is nothing to do.

#### Safety-net behaviour

Before spending a Haiku call, the hook asks the server two questions and exits quietly if either says "already handled":

1. `GET /health` — is a clip playing or queued right now?
2. `GET /history?n=1` — was anything spoken in the last `LOBSTER_TTS_DEDUPE_SECS` seconds (default `180`)?

This is what makes Approach 1 and Approach 2 safe to run together: when Claude has already voiced a turn itself, the hook stays silent instead of echoing a second, blander summary 30 seconds later. Only turns Claude left silent get evaluated. Set `LOBSTER_TTS_DEDUPE_SECS=0` to disable the window (the "playing/queued" check still applies).

The history is global across sessions, so a notification from one Claude session will also mute the hook for other sessions during the window. That is the intended trade-off — one voice at a time.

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
