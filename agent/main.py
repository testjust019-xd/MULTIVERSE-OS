"""Agent hote MULTIVERSE : lance un moteur dans un ecran virtuel (Xvfb),
diffuse l'image en MJPEG et recoit la manette/clavier par WebSocket."""
import asyncio, json, os, subprocess, uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

try:
    from .gamepad import VirtualPad
except ImportError:  # lancement hors package ou evdev absent
    VirtualPad = None

ROOT = Path(__file__).resolve().parent.parent
CATALOG = json.loads((ROOT / "engines" / "catalog.json").read_text())["systems"]
DATA = Path(os.environ.get("MV_DATA", "/data"))
RES = os.environ.get("MV_RES", "1280x720")
FPS = os.environ.get("MV_FPS", "30")

app = FastAPI(title="MULTIVERSE agent")
sessions: dict[str, dict] = {}


def has_kvm() -> bool:
    return os.path.exists("/dev/kvm")


@app.get("/api/systems")
def systems():
    out = []
    for sid, s in CATALOG.items():
        ok = has_kvm() if s["kind"] == "vm" else True
        out.append({"id": sid, **s, "available": ok and bool(s["cmd"])})
    return out


@app.post("/api/sessions/{system_id}")
def start(system_id: str):
    s = CATALOG.get(system_id)
    if not s or not s["cmd"]:
        raise HTTPException(404, "Systeme inconnu ou non configure")
    if s["kind"] == "vm" and not has_kvm():
        raise HTTPException(409, "KVM indisponible sur cette machine")
    sid = uuid.uuid4().hex[:8]
    display = f":{100 + len(sessions)}"
    env = {**os.environ, "DISPLAY": display, "MV_FIRMWARE": str(DATA / "firmware" / system_id)}
    xvfb = subprocess.Popen(["Xvfb", display, "-screen", "0", f"{RES}x24"])
    # La manette doit exister AVANT le moteur pour etre detectee au demarrage.
    pad = None
    if VirtualPad:
        try:
            pad = VirtualPad(f"MULTIVERSE Pad {sid}")
        except Exception as exc:  # /dev/uinput indisponible
            print(f"[multiverse] manette virtuelle indisponible: {exc}")
    engine = subprocess.Popen(s["cmd"], env=env)
    sessions[sid] = {"system": system_id, "display": display, "xvfb": xvfb,
                     "engine": engine, "pad": pad}
    return {"session": sid, "stream": f"/api/sessions/{sid}/stream", "input": f"/ws/{sid}"}


@app.get("/api/sessions/{sid}/stream")
async def stream(sid: str):
    sess = sessions.get(sid)
    if not sess:
        raise HTTPException(404)
    ff = await asyncio.create_subprocess_exec(
        "ffmpeg", "-loglevel", "error", "-f", "x11grab", "-framerate", FPS,
        "-video_size", RES, "-i", sess["display"], "-f", "mpjpeg", "-q:v", "6", "-",
        stdout=asyncio.subprocess.PIPE)

    async def gen():
        try:
            while chunk := await ff.stdout.read(65536):
                yield chunk
        finally:
            ff.kill()

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace;boundary=ffmpeg")


@app.websocket("/ws/{sid}")
async def inputs(ws: WebSocket, sid: str):
    """Recoit {"type":"pad","buttons":[...],"axes":[...]} ; a brancher sur uinput (python-evdev)."""
    await ws.accept()
    sess = sessions.get(sid)
    pad = sess["pad"] if sess else None
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            if msg.get("type") == "pad" and pad:
                pad.update(msg.get("buttons", []), msg.get("axes", []))
            # TODO: clavier/souris (xdotool ou uinput) pour Windows/Linux/Android
    except Exception:
        pass


@app.delete("/api/sessions/{sid}")
def stop(sid: str):
    sess = sessions.pop(sid, None)
    if not sess:
        raise HTTPException(404)
    sess["engine"].terminate()
    sess["xvfb"].terminate()
    if sess.get("pad"):
        sess["pad"].close()
    return JSONResponse({"stopped": sid})


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")
