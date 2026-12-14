# speak-mcp

An MCP server that speaks text out loud, plus a small web dashboard to queue,
listen to, and replay clips. Everything runs locally: no cloud TTS API, no keys.

- MCP endpoint: `http://localhost:8765/mcp`
- Dashboard: `http://localhost:8765/`

## Model

| What | Value | Where it comes from |
|---|---|---|
| Engine | [Kyutai PocketTTS](https://github.com/kyutai-labs/pocket-tts) `4.0.1` | `from pocket_tts import TTSModel` |
| Model config | `english` — the library default, which is `english_2026-10` | `TTSModel.load_model()` is called with no arguments |
| Weights | `hf://kyutai/pocket-tts/languages/english_2026-10/model.safetensors` | `pocket_tts/config/english_2026-10.yaml` |
| Architecture | Flow-matching language model + Mimi neural codec | PocketTTS internals |
| Sample rate | 24,000 Hz, mono | model config |
| Device | CPU only — weights are explicitly moved to `cpu`, there is no CUDA or MPS path | `pocket_tts/models/tts_model.py` |
| Quantization | Off (`quantize=False`) | default |

The model is loaded once at startup and kept in memory. Audio is generated as a
stream, so playback starts before the whole clip is rendered.

Because `load_model()` takes no arguments, the language/model is the library
default rather than a value pinned by this project. A `pocket-tts` upgrade can
therefore change the model silently; pass `language="english_2026-10"` to
`TTSModel.load_model()` if you want it pinned.

## Voice

| What | Value |
|---|---|
| Active voice | `alba` (`server.py`: `HOST, PORT, VOICE, MAX_CHARS = "127.0.0.1", 8765, "alba", 1500`) |
| Voice prompt | `hf://kyutai/tts-voices/alba-mackenna/casual.wav` |
| Cloning | None — PocketTTS conditions on a reference audio prompt, it does not clone |

Other voices shipped with the installed `pocket-tts`: `cosette`, `marius`,
`javert`, `jean`, `anna`, `vera`, `giovanni`, `lola`, `juergen`, `rafael`, `daan`.
Change `VOICE` in `server.py` to switch. Any local wav or mp3 path also works as
a prompt.

## Setup

Requires Python 3.10+, and `ffmpeg` on the PATH (`ffplay` is used for live
playback).

```bash
python -m venv ../.venv
../.venv/bin/pip install pocket-tts fastmcp scipy numpy
```

Weights are downloaded from Hugging Face on first run and cached locally.

## Run

```bash
./start_server.sh                      # background, exits early if 8765 is busy
../.venv/bin/python server.py          # foreground
```

Register it with Claude Code:

```bash
claude mcp add --transport http speak http://localhost:8765/mcp
```

## Tool

`speak(text, title, mode="live")`

- `mode="live"` plays through the speakers and saves the clip.
- `mode="save"` stays silent and only saves.
- Calls are queued and play one after another; the tool returns immediately.
- Text is cleaned before synthesis: code blocks, URLs, and markdown syntax are
  stripped, then truncated to 1500 characters.

## HTTP API

| Route | Method | Purpose |
|---|---|---|
| `/` | GET | Dashboard |
| `/api/state` | GET | Speed, current item, pending queue, history |
| `/api/add` | POST | Queue text typed in the dashboard (`save` mode) |
| `/api/speed` | POST | Playback speed, 0.5–2.0, applies from the next item |
| `/api/stop` | POST | Kill playback; the clip still finishes generating and saves |
| `/api/history/{id}` | DELETE | Remove a clip and its wav |
| `/audio/{id}.wav` | GET | Stream a saved clip |

## Files

| Path | Tracked | Purpose |
|---|---|---|
| `server.py` | yes | MCP server, render worker, dashboard routes |
| `dashboard.html` | yes | Single-page UI |
| `start_server.sh` | yes | Background launcher |
| `audio/` | no | Generated wavs, one per clip |
| `history.json` | no | Clip metadata, rewritten on every change |
| `server.log` | no | stdout/stderr of the server |