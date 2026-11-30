"""Agent hote MULTIVERSE : lance un moteur dans un ecran virtuel (Xvfb),
diffuse video (MJPEG) + audio (Ogg/Opus) et recoit manette/clavier/souris par WebSocket."""
import asyncio, json, os, re, shutil, subprocess, uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, WebSocket
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

try:
    from .gamepad import VirtualPad
except ImportError:  # evdev absent
    VirtualPad = None
from .keymap import to_xkey
from .profiles import prepare

ROOT = Path(__file__).resolve().parent.parent
CATALOG = json.loads((ROOT / "engines" / "catalog.json").read_text())["systems"]
DATA = Path(os.environ.get("MV_DATA", "/data"))
RES = os.environ.get("MV_RES", "1280x720")
W, H = (int(x) for x in RES.split("x"))
FPS = os.environ.get("MV_FPS", "30")
MAX_SESSIONS = int(os.environ.get("MV_MAX_SESSIONS", "4"))

app = FastAPI(title="MULTIVERSE agent")
sessions: dict[str, dict] = {}
_free_displays = list(range(100, 100 + MAX_SESSIONS))


def has_kvm() -> bool:
    return os.path.exists("/dev/kvm")


def safe(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", name)[:32] or "default"


def missing_files(system_id: str, needs: list[str]) -> list[str]:
    """Fichiers fournis par l'utilisateur : /data/firmware/<systeme>/ doit etre non vide."""
    if not {"bios", "firmware", "nand", "hdd", "keys", "iso"} & set(needs):
        return []
    d = DATA / "firmware" / system_id
    return [] if d.is_dir() and any(d.iterdir()) else [f"{d} (vide ou absent)"]


@app.get("/api/systems")
def systems():
    out = []
    for sid, s in CATALOG.items():
        ok = (has_kvm() if s["kind"] == "vm" else True) and bool(s["cmd"])
        out.append({"id": sid, **s, "available": ok, "missing": missing_files(sid, s["needs"])})
    return out


@app.get("/api/status")
def status():
    return {"sessions": len(sessions), "max": MAX_SESSIONS, "kvm": has_kvm(),
            "free_disk_gb": round(shutil.disk_usage(DATA if DATA.exists() else "/").free / 1e9, 1)}


def start_audio(sid: str, env: dict) -> dict:
    """PulseAudio prive par session avec une sortie virtuelle (null sink)."""
    rt = Path(f"/tmp/mv-pulse-{sid}")
    rt.mkdir(exist_ok=True)
    sock = rt / "native"
    p = subprocess.Popen([
        "pulseaudio", "-n", "--exit-idle-time=-1", "--daemonize=no",
        f"--load=module-native-protocol-unix socket={sock}",
        "--load=module-null-sink sink_name=mv"], env={**env, "PULSE_RUNTIME_PATH": str(rt)})
    return {"proc": p, "server": f"unix:{sock}"}


@app.post("/api/sessions/{system_id}")
def start(system_id: str, user: str = Query("default")):
    s = CATALOG.get(system_id)
    if not s or not s["cmd"]:
        raise HTTPException(404, "Systeme inconnu ou non configure")
    if s["kind"] == "vm" and not has_kvm():
        raise HTTPException(409, "KVM indisponible sur cette machine")
    if len(sessions) >= MAX_SESSIONS or not _free_displays:
        raise HTTPException(429, "Machine pleine, reessaie plus tard")
    miss = missing_files(system_id, s["needs"])
    if miss:
        raise HTTPException(412, "Fichiers requis manquants : " + ", ".join(miss))

    user = safe(user)
    sid = uuid.uuid4().hex[:8]
    num = _free_displays.pop(0)
    display = f":{num}"
    saves = DATA / "users" / user / system_id          # saves, cartes memoire, states
    saves.mkdir(parents=True, exist_ok=True)
    base_env = {**os.environ, "DISPLAY": display,
                "MV_FIRMWARE": str(DATA / "firmware" / system_id), "MV_SAVES": str(saves)}

    xvfb = subprocess.Popen(["Xvfb", display, "-screen", "0", f"{RES}x24"])
    audio = start_audio(sid, base_env)
    env = {**base_env, "PULSE_SERVER": audio["server"]}
    try:  # config du moteur : BIOS/firmware, saves et vrai menu de la console
        cmd, env = prepare(system_id, saves, DATA / "firmware" / system_id, s["cmd"], env)
    except Exception as exc:
        print(f"[multiverse] profil {system_id} non applique: {exc}")
        cmd = s["cmd"]
    pad = None
    if VirtualPad:  # la manette doit exister AVANT le moteur
        try:
            pad = VirtualPad(f"MULTIVERSE Pad {sid}")
        except Exception as exc:
            print(f"[multiverse] manette virtuelle indisponible: {exc}")
    engine = subprocess.Popen(cmd, env=env)
    sessions[sid] = {"system": system_id, "user": user, "num": num, "display": display,
                     "env": env, "xvfb": xvfb, "audio": audio, "engine": engine, "pad": pad}
    return {"session": sid, "stream": f"/api/sessions/{sid}/stream",
            "audio": f"/api/sessions/{sid}/audio", "input": f"/ws/{sid}"}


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


@app.get("/api/sessions/{sid}/audio")
async def audio(sid: str):
    sess = sessions.get(sid)
    if not sess:
        raise HTTPException(404)
    ff = await asyncio.create_subprocess_exec(
        "ffmpeg", "-loglevel", "error", "-f", "pulse", "-i", "mv.monitor",
        "-c:a", "libopus", "-b:a", "96k", "-application", "lowdelay", "-f", "ogg", "-",
        stdout=asyncio.subprocess.PIPE, env=sess["env"])

    async def gen():
        try:
            while chunk := await ff.stdout.read(4096):
                yield chunk
        finally:
            ff.kill()

    return StreamingResponse(gen(), media_type="audio/ogg")


def xdo(sess: dict, *args: str) -> None:
    subprocess.Popen(["xdotool", *args], env=sess["env"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@app.websocket("/ws/{sid}")
async def inputs(ws: WebSocket, sid: str):
    """Messages : pad {buttons,axes} | key {down,code} | mouse {x,y} (0..1) | click {down,button} | wheel {dy}."""
    await ws.accept()
    sess = sessions.get(sid)
    if not sess:
        await ws.close()
        return
    try:
        while True:
            m = json.loads(await ws.receive_text())
            t = m.get("type")
            if t == "pad" and sess["pad"]:
                sess["pad"].update(m.get("buttons", []), m.get("axes", []))
            elif t == "key":
                k = to_xkey(m.get("code", ""))
                if k:
                    xdo(sess, "keydown" if m.get("down") else "keyup", k)
            elif t == "mouse":
                xdo(sess, "mousemove", str(int(m["x"] * W)), str(int(m["y"] * H)))
            elif t == "click":
                xdo(sess, "mousedown" if m.get("down") else "mouseup", str(m.get("button", 0) + 1))
            elif t == "wheel":
                xdo(sess, "click", "5" if m.get("dy", 0) > 0 else "4")
    except Exception:
        pass


@app.delete("/api/sessions/{sid}")
def stop(sid: str):
    sess = sessions.pop(sid, None)
    if not sess:
        raise HTTPException(404)
    for p in (sess["engine"], sess["audio"]["proc"], sess["xvfb"]):
        p.terminate()
    if sess.get("pad"):
        sess["pad"].close()
    shutil.rmtree(f"/tmp/mv-pulse-{sid}", ignore_errors=True)
    _free_displays.append(sess["num"])
    return JSONResponse({"stopped": sid})


@app.get("/api/saves/{user}")
def list_saves(user: str):
    base = DATA / "users" / safe(user)
    if not base.is_dir():
        return []
    return [{"system": d.name, "files": sum(1 for f in d.rglob("*") if f.is_file())}
            for d in sorted(base.iterdir()) if d.is_dir()]


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")
