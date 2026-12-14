"""MCP server with a `speak` tool + web dashboard. Run: ../.venv/bin/python server.py
MCP endpoint: http://localhost:8765/mcp   Dashboard: http://localhost:8765/
"""
import json, queue, re, subprocess, threading, time, uuid
from pathlib import Path
from typing import Literal

import numpy as np
from fastmcp import FastMCP
from pocket_tts import TTSModel
from scipy.io import wavfile
from starlette.responses import FileResponse, HTMLResponse, JSONResponse

HOST, PORT, VOICE, MAX_CHARS = "127.0.0.1", 8765, "alba", 1500
DIR = Path(__file__).parent
AUDIO = DIR / "audio"
HIST = DIR / "history.json"

mcp = FastMCP("speak")
model = TTSModel.load_model()
voice_state = model.get_state_for_audio_prompt(VOICE)

lock = threading.Lock()
_raw_hist = json.loads(HIST.read_text()) if HIST.exists() else []
# drop items stuck mid-flight from a previous run (their queue died with the server)
history = [h for h in _raw_hist if h.get("status", "ready") == "ready"]
Q: queue.Queue = queue.Queue()
S = {"speed": 1.0, "proc": None, "current": None}


def save_history():
    HIST.write_text(json.dumps(history, indent=1))


def update(id_, **fields):
    """Update a history entry in place; False if it was deleted meanwhile."""
    with lock:
        for h in history:
            if h["id"] == id_:
                h.update(fields)
                save_history()
                return True
        return False


def clean(t: str) -> str:
    t = re.sub(r"```.*?```", " ", t, flags=re.S)  # code blocks aren't speakable
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"[`*#>|~\[\]]", "", t).replace("_", " ")
    return re.sub(r"\s+", " ", t).strip()[:MAX_CHARS]


def render(item):
    """Generate audio; play it as it streams in live mode; always save the wav."""
    proc = None
    if item["mode"] == "live":
        proc = subprocess.Popen(
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet",
             "-af", f"atempo={S['speed']}",  # live playback only; saved wav stays 1x
             "-f", "s16le", "-ar", str(model.sample_rate), "-ac", "1", "-i", "-"],
            stdin=subprocess.PIPE)
        S["proc"] = proc
    chunks = []
    for c in model.generate_audio_stream(voice_state, item["text"]):
        pcm = (c.clamp(-1, 1) * 32767).short().numpy()
        chunks.append(pcm)
        if proc:
            try:
                proc.stdin.write(pcm.tobytes())
            except (BrokenPipeError, ValueError):  # Stop pressed: keep generating + saving
                proc = None
    if proc:
        proc.stdin.close()
        proc.wait()
    S["proc"] = None
    audio = np.concatenate(chunks)
    wavfile.write(AUDIO / f"{item['id']}.wav", model.sample_rate, audio)
    if not update(item["id"], duration=round(len(audio) / model.sample_rate, 1), status="ready"):
        (AUDIO / f"{item['id']}.wav").unlink(missing_ok=True)  # deleted while generating


def worker():
    while True:
        item = Q.get()
        S["current"] = item["title"]
        update(item["id"], status="working")
        try:
            render(item)
        except Exception as e:  # ponytail: log only, one bad item must not kill the worker
            print("render failed:", e, flush=True)
            update(item["id"], status="failed")
        S["current"] = None


def queue_item(text: str, title: str, mode: str) -> dict | None:
    """Clean the text and enqueue it; None when nothing speakable is left."""
    text = clean(text)
    if not text:
        return None
    item = {"id": uuid.uuid4().hex[:8], "title": title.strip()[:80] or "Untitled",
            "text": text, "mode": mode, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "queued", "duration": None}
    with lock:  # appear on the dashboard right away, not only after playback
        history.insert(0, item)
        save_history()
    Q.put(item)
    return item


@mcp.tool
def speak(text: str, title: str, mode: Literal["live", "save"] = "live") -> str:
    """Speak text out loud to the user through their speakers (or save it as audio).

    `mode`: "live" (default) plays it out loud and also saves it to the user's
    history. "save" stays silent and only saves it. Calls are queued and play one
    after another, so you can call this several times in a row.

    Write `text` the way a friend explains something to another friend: casual,
    warm, short sentences, easy to pronounce. Plain spoken words only: no markdown,
    no bullet lists, no code, no URLs, no symbols; spell out numbers and
    abbreviations the way you'd say them. Keep it brief (a few sentences).
    `title` is a short label (3-6 words) shown in the user's history.
    Returns immediately; the audio is queued and plays in the background.
    """
    item = queue_item(text, title, mode)
    if item is None:
        return "Nothing speakable in the text, not queued."
    return f"Queued ({mode} mode), {Q.qsize()} waiting."


@mcp.custom_route("/", methods=["GET"])
async def dashboard(request):
    return HTMLResponse((DIR / "dashboard.html").read_text())


@mcp.custom_route("/api/state", methods=["GET"])
async def state(request):
    with lock:
        return JSONResponse({"speed": S["speed"], "current": S["current"],
                             "pending": [f"{i['title']} ({i['mode']})" for i in list(Q.queue)],
                             "history": history})


@mcp.custom_route("/api/add", methods=["POST"])
async def add(request):
    """Add a clip typed in the dashboard. Saved silently; the page plays it itself."""
    try:
        body = await request.json()
    except (ValueError, TypeError):
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    text = str(body.get("text") or "")
    title = str(body.get("title") or "").strip()
    if not title:  # label it from its own first words
        title = " ".join(text.split()[:8])
    item = queue_item(text, title, "save")
    if item is None:
        return JSONResponse({"error": "nothing speakable to say"}, status_code=400)
    return JSONResponse(item)


@mcp.custom_route("/api/speed", methods=["POST"])
async def set_speed(request):
    try:
        speed = float((await request.json()).get("speed"))
    except (TypeError, ValueError):
        speed = 0
    if not 0.5 <= speed <= 2.0:  # atempo's supported range
        return JSONResponse({"error": "speed must be between 0.5 and 2.0"}, status_code=400)
    S["speed"] = speed  # applies from the next item; the current one keeps its speed
    return JSONResponse({"speed": speed})


@mcp.custom_route("/api/stop", methods=["POST"])
async def stop(request):
    if S["proc"]:  # kills playback only; the item still finishes generating and saves
        S["proc"].kill()
    return JSONResponse({"ok": True})


@mcp.custom_route("/api/history/{id}", methods=["DELETE"])
async def delete(request):
    id_ = request.path_params["id"]
    with lock:
        history[:] = [h for h in history if h["id"] != id_]
        save_history()
    (AUDIO / f"{re.sub(r'[^0-9a-f]', '', id_)}.wav").unlink(missing_ok=True)
    return JSONResponse({"ok": True})


@mcp.custom_route("/audio/{id}.wav", methods=["GET"])
async def audio(request):
    f = AUDIO / f"{re.sub(r'[^0-9a-f]', '', request.path_params['id'])}.wav"
    return FileResponse(f) if f.exists() else JSONResponse({"error": "not found"}, status_code=404)


if __name__ == "__main__":
    threading.Thread(target=worker, daemon=True).start()
    mcp.run(transport="http", host=HOST, port=PORT)
