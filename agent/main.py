"""Agent hote MULTIVERSE.

Deux modes (variable MV_MODE) :
  selfhost (defaut) : pas de compte, pas de quota. Pour ton propre serveur.
  public            : comptes, offres free/premium, quotas, priorite premium, fichiers prives.
"""
import asyncio, json, os, re, secrets, shutil, subprocess, threading, time, uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from . import quotas, sandbox
from .accounts import TOKEN_TTL, Accounts
from .keymap import to_xkey
from .profiles import prepare

try:
    from .gamepad import VirtualPad
except ImportError:  # evdev absent
    VirtualPad = None

ROOT = Path(__file__).resolve().parent.parent
CATALOG = json.loads((ROOT / "engines" / "catalog.json").read_text())["systems"]
DATA = Path(os.environ.get("MV_DATA", "/data"))
PUBLIC = os.environ.get("MV_MODE", "selfhost") == "public"
OPEN_REGISTRATION = os.environ.get("MV_OPEN_REGISTRATION", "1") == "1"
CFG = quotas.load(ROOT / "quotas.json")
if os.environ.get("MV_MAX_SESSIONS"):
    CFG["max_sessions"] = int(os.environ["MV_MAX_SESSIONS"])
if os.environ.get("MV_CAPACITY"):
    CFG["capacity"] = int(os.environ["MV_CAPACITY"])
elif not PUBLIC:
    CFG["capacity"] = 10**6   # auto-heberge : seul le nombre max de sessions s'applique, pas de budget de charge
MAX_SESSIONS = CFG["max_sessions"]

# Isolation des sessions : toujours en mode public ; en auto-heberge seulement si MV_ISOLATE=1
ISOLATE = PUBLIC or os.environ.get("MV_ISOLATE") == "1"
ISOLATION = sandbox.probe() if ISOLATE else None
ALLOW_PARTIAL = os.environ.get("MV_ALLOW_PARTIAL_ISOLATION") == "1"
ALLOW_NONE = os.environ.get("MV_ALLOW_UNISOLATED") == "1"


def isolation_error() -> str | None:
    """None = on peut lancer des sessions ; sinon, le message a montrer (securite : echec ferme)."""
    if not ISOLATE or ISOLATION == "bwrap" or ALLOW_NONE:
        return None
    if ISOLATION in ("unshare", "unshare-user") and ALLOW_PARTIAL:
        return None
    return ("Isolation indisponible sur ce serveur : les sessions sont desactivees par securite. "
            "Installe bubblewrap (voir README) ou, a tes risques, MV_ALLOW_PARTIAL_ISOLATION=1.")

LOCAL_USER = {"id": 0, "username": "local", "role": "admin", "tier": "premium", "disabled": 0}
LOCK = threading.RLock()
sessions: dict[str, dict] = {}
ended: dict[str, str] = {}            # sid -> raison de fin (pour informer le joueur)
_free_displays = list(range(100, 100 + MAX_SESSIONS))
_attempts: dict[str, list[float]] = {}


def _secret() -> bytes:
    if os.environ.get("MV_SECRET"):
        return os.environ["MV_SECRET"].encode()
    f = DATA / "secret.key"
    if f.exists():
        return f.read_bytes()
    DATA.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    f.write_bytes(key)
    os.chmod(f, 0o600)
    return key


ACCOUNTS = Accounts(DATA / "accounts.db", _secret()) if PUBLIC else None


# --- utilitaires ---------------------------------------------------------------
def has_kvm() -> bool:
    return os.path.exists("/dev/kvm")


def engine_binary(system: dict) -> str | None:
    cmd = system.get("cmd") or []
    return shutil.which(cmd[0]) if cmd else None


def safe(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", name)[:32] or "default"


def dir_size(p: Path) -> int:
    """Espace reellement occupe sur disque (st_blocks, donc correct pour les fichiers sparse)."""
    total = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_blocks * 512
            except OSError:
                pass
    return total


def unlimited(u: dict) -> bool:
    return (not PUBLIC) or u["role"] == "admin"


def user_dir(u: dict) -> Path:
    return DATA / "users" / safe(u["username"])


def fw_dir(u: dict, system_id: str) -> Path:
    """Public : BIOS/firmware/ISO PRIVES par utilisateur. Auto-heberge : /data/firmware/<systeme>."""
    return user_dir(u) / "firmware" / system_id if PUBLIC else DATA / "firmware" / system_id


def missing_files(fw: Path, needs: list[str]) -> list[str]:
    if not {"bios", "firmware", "nand", "hdd", "keys", "iso"} & set(needs):
        return []
    return [] if fw.is_dir() and any(fw.iterdir()) else [str(fw)]


def throttle(key: str, limit: int, window: int, record: bool = True) -> None:
    now = time.time()
    hits = [t for t in _attempts.get(key, []) if now - t < window]
    if len(hits) >= limit:
        raise HTTPException(429, "Trop de tentatives, reessaie dans quelques minutes")
    if record:
        hits.append(now)
    _attempts[key] = hits


# --- authentification ----------------------------------------------------------
def user_from(cookies, headers):
    if not PUBLIC:
        return LOCAL_USER
    token = cookies.get("mv_token")
    auth = headers.get("authorization", "")
    if not token and auth.startswith("Bearer "):
        token = auth[7:]
    return ACCOUNTS.user_from_token(token) if token else None


def current_user(request: Request) -> dict:
    u = user_from(request.cookies, request.headers)
    if not u:
        raise HTTPException(401, "Connexion requise")
    return u


def admin_only(u: dict = Depends(current_user)) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Reserve aux administrateurs")
    return u


class Creds(BaseModel):
    username: str
    password: str


class UserPatch(BaseModel):
    tier: str | None = None
    role: str | None = None
    disabled: bool | None = None


def login_response(request: Request, user: dict) -> JSONResponse:
    resp = JSONResponse(me_payload(user))
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie("mv_token", ACCOUNTS.make_token(user["id"]), max_age=TOKEN_TTL,
                    httponly=True, samesite="lax", secure=secure)
    return resp


def view(s: dict) -> dict:
    return {k: s[k] for k in ("sid", "uid", "tier", "started", "last_input", "unlimited", "weight")}


def me_payload(u: dict | None) -> dict:
    out = {"mode": "public" if PUBLIC else "selfhost", "open_registration": OPEN_REGISTRATION, "user": None}
    if not u:
        return out
    unl = unlimited(u)
    used = ACCOUNTS.used_today(u["id"]) if PUBLIC else 0
    lim = None if unl else quotas.tier_limits(CFG, u["tier"])
    out.update(user={"username": u["username"], "role": u["role"], "tier": u["tier"]},
               limits=lim, used_today_s=round(used), unlimited=unl)
    return out


# --- cycle de vie des sessions -------------------------------------------------
def stop_session(sid: str, reason: str = "Session terminee") -> bool:
    with LOCK:
        sess = sessions.pop(sid, None)
        if not sess:
            return False
        ended[sid] = reason
        for old in list(ended)[:-200]:
            ended.pop(old, None)
        _free_displays.append(sess["num"])
    if PUBLIC:
        ACCOUNTS.add_usage(sess["uid"], time.time() - sess["last_tick"])
    for p in (sess["engine"], sess["audio"]["proc"], sess["xvfb"]):
        try:
            p.terminate()
            p.wait(timeout=3)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    if sess.get("pad"):
        sess["pad"].close()
    shutil.rmtree(f"/tmp/mv-pulse-{sid}", ignore_errors=True)
    Path(f"/tmp/mv-xauth-{sid}").unlink(missing_ok=True)
    return True


def check_sessions() -> None:
    """Surveillance (toutes les 10 s) : moteur plante, duree, inactivite, temps de jeu du jour."""
    now = time.time()
    for sess in list(sessions.values()):
        sid = sess["sid"]
        if sess["engine"].poll() is not None:
            stop_session(sid, "Le moteur s'est arrete")
            continue
        if PUBLIC:
            ACCOUNTS.add_usage(sess["uid"], now - sess["last_tick"])
        sess["last_tick"] = now
        reason = quotas.expired(CFG, view(sess), now)
        if not reason and PUBLIC and not sess["unlimited"]:
            if ACCOUNTS.used_today(sess["uid"]) >= quotas.tier_limits(CFG, sess["tier"])["daily_min"] * 60:
                reason = "Ton temps de jeu du jour est epuise"
        if reason:
            stop_session(sid, reason)


async def watchdog():
    while True:
        await asyncio.sleep(10)
        try:
            await asyncio.to_thread(check_sessions)
        except Exception as exc:
            print(f"[multiverse] watchdog: {exc}")


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(watchdog())
    yield
    task.cancel()
    for sid in list(sessions):
        await asyncio.to_thread(stop_session, sid, "Arret du serveur")


app = FastAPI(title="MULTIVERSE agent", lifespan=lifespan)


def start_audio(sid: str, env: dict) -> dict:
    """PulseAudio prive par session avec une sortie virtuelle (null sink)."""
    rt = Path(f"/tmp/mv-pulse-{sid}")
    rt.mkdir(exist_ok=True)
    sock = rt / "native"
    proc = subprocess.Popen([
        "pulseaudio", "-n", "--exit-idle-time=-1", "--daemonize=no",
        f"--load=module-native-protocol-unix socket={sock}",
        "--load=module-null-sink sink_name=mv"], env={**env, "PULSE_RUNTIME_PATH": str(rt)})
    return {"proc": proc, "server": f"unix:{sock}"}


def get_session(sid: str, u: dict) -> dict:
    sess = sessions.get(sid)
    if not sess or (sess["uid"] != u["id"] and u["role"] != "admin"):
        raise HTTPException(404, "Session introuvable")
    return sess


# --- comptes -------------------------------------------------------------------
@app.get("/api/me")
def me(request: Request):
    return me_payload(user_from(request.cookies, request.headers))


@app.post("/api/register")
def register(creds: Creds, request: Request):
    if not PUBLIC:
        raise HTTPException(404)
    throttle("register", 30, 3600)
    try:
        user = ACCOUNTS.register(creds.username, creds.password, OPEN_REGISTRATION)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return login_response(request, user)


@app.post("/api/login")
def login(creds: Creds, request: Request):
    if not PUBLIC:
        raise HTTPException(404)
    key = "login:" + creds.username.strip().lower()
    throttle(key, 5, 300, record=False)       # 5 echecs / 5 min par compte
    user = ACCOUNTS.verify(creds.username, creds.password)
    if not user:
        throttle(key, 5, 300)
        raise HTTPException(401, "Nom ou mot de passe incorrect")
    return login_response(request, user)


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("mv_token")
    return resp


# --- administration ------------------------------------------------------------
@app.get("/api/admin/users")
def admin_users(_: dict = Depends(admin_only)):
    if not PUBLIC:
        return []
    return [{**x, "used_today_s": round(ACCOUNTS.used_today(x["id"]))} for x in ACCOUNTS.list_users()]


@app.post("/api/admin/users/{uid}")
def admin_patch(uid: int, patch: UserPatch, admin: dict = Depends(admin_only)):
    if not PUBLIC:
        raise HTTPException(404)
    if uid == admin["id"] and (patch.disabled or patch.role == "user"):
        raise HTTPException(400, "Tu ne peux pas te retirer toi-meme l'acces admin")
    try:
        user = ACCOUNTS.update_user(uid, patch.tier, patch.role, patch.disabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not user:
        raise HTTPException(404)
    if patch.disabled:
        for s in [s for s in sessions.values() if s["uid"] == uid]:
            stop_session(s["sid"], "Compte desactive")
    return user


@app.get("/api/admin/sessions")
def admin_sessions(_: dict = Depends(admin_only)):
    now = time.time()
    return [{"sid": s["sid"], "user": s["username"], "tier": s["tier"], "system": s["system"],
             "minutes": round((now - s["started"]) / 60)} for s in sessions.values()]


# --- systemes et sessions ------------------------------------------------------
@app.get("/api/systems")
def systems(u: dict = Depends(current_user)):
    out = []
    for sid, s in CATALOG.items():
        binary = engine_binary(s)
        configured = bool(s.get("cmd")) and not s.get("catalog_only", False)
        kvm_ok = s["kind"] != "vm" or has_kvm()
        ok = configured and binary is not None and kvm_ok
        reason = None
        if s.get("catalog_only"):
            reason = "Moteur non integre a l'agent"
        elif not s.get("cmd"):
            reason = "Commande de lancement non configuree"
        elif not binary:
            reason = f"Binaire absent : {s['cmd'][0]}"
        elif not kvm_ok:
            reason = "KVM indisponible (/dev/kvm absent)"
        out.append({"id": sid, **s, "available": ok, "engine_installed": binary is not None,
                    "availability_reason": reason, "missing": missing_files(fw_dir(u, sid), s["needs"])})
    return out


@app.get("/api/status")
def status():
    load = sum(x["weight"] for x in sessions.values())
    return {"mode": "public" if PUBLIC else "selfhost", "sessions": len(sessions), "max": MAX_SESSIONS,
            "load": load, "capacity": None if CFG["capacity"] >= 10**6 else CFG["capacity"],
            "isolation": ISOLATION if ISOLATE else "off", "isolation_ok": isolation_error() is None,
            "kvm": has_kvm(), "free_disk_gb": round(shutil.disk_usage(DATA if DATA.exists() else "/").free / 1e9, 1)}


@app.post("/api/sessions/{system_id}")
def start(system_id: str, game: str | None = Query(None), u: dict = Depends(current_user)):
    s = CATALOG.get(system_id)
    if not s:
        raise HTTPException(404, "Systeme inconnu")
    if s.get("catalog_only"):
        raise HTTPException(501, "Cette plateforme est referencee mais son moteur n'est pas encore integre")
    if not s.get("cmd"):
        raise HTTPException(501, "Commande de lancement non configuree")
    if not engine_binary(s):
        raise HTTPException(503, f"Moteur non installe : {s['cmd'][0]}. Lance scripts/install-engines.sh")
    if s["kind"] == "vm" and not has_kvm():
        raise HTTPException(409, "KVM indisponible sur cette machine")
    unl = unlimited(u)
    err = isolation_error()
    if err:
        raise HTTPException(503, err)
    weight = quotas.weight_of(CFG, system_id)
    with LOCK:
        decision = quotas.admit(CFG, [view(x) for x in sessions.values()], u["id"], u["tier"],
                                ACCOUNTS.used_today(u["id"]) if PUBLIC else 0, unl, weight)
        if not decision.ok:
            raise HTTPException(decision.status, decision.reason)
        if not _free_displays and not decision.evict:
            raise HTTPException(503, "Machine pleine, reessaie plus tard")
        udir, fw = user_dir(u), fw_dir(u, system_id)
        if PUBLIC and not unl and udir.exists() \
                and dir_size(udir) >= quotas.tier_limits(CFG, u["tier"])["disk_gb"] * 1e9:
            raise HTTPException(413, "Espace disque plein : supprime des fichiers ou passe en premium")
        miss = missing_files(fw, s["needs"])
        if miss:
            raise HTTPException(412, "Fichiers requis manquants (BIOS/firmware/ISO) : envoie-les d'abord")
        if s.get("needs_game"):  # ex. PS4 : pas de menu, on lance un jeu precis
            if not game or not SEGMENT_RE.fullmatch(game) or game.startswith("."):
                raise HTTPException(400, "Choisis un jeu a lancer")
            if not (fw / "games" / game / "eboot.bin").is_file():
                raise HTTPException(412, "Jeu introuvable : envoie le dossier du jeu (avec eboot.bin) dans games/")
        for old in decision.evict:  # on ne coupe quelqu'un qu'une fois certain que la session va demarrer
            stop_session(old, "Session interrompue : place prioritaire pour un compte premium")

        prof = quotas.profile(CFG, u["tier"], unl)
        w, h = (int(x) for x in prof["resolution"].split("x"))
        sid = uuid.uuid4().hex[:8]
        num = _free_displays.pop(0)
        display = f":{num}"
        saves = udir / system_id                      # saves, cartes memoire, states
        xauth = Path(f"/tmp/mv-xauth-{sid}")
        procs: list = []                              # processus a arreter si le lancement echoue
        try:
            saves.mkdir(parents=True, exist_ok=True)
            sandbox.write_xauthority(xauth, secrets.token_bytes(16))   # cookie X11 propre a la session
            base_env = {**os.environ, "DISPLAY": display, "XAUTHORITY": str(xauth), "MV_FIRMWARE": str(fw),
                        "MV_SAVES": str(saves), "MV_VM_DISK_GB": str(prof["vm_disk_gb"])}
            base_env.pop("MV_SECRET", None)           # le secret ne doit jamais atteindre un moteur
            xvfb = subprocess.Popen(["Xvfb", display, "-screen", "0", f"{prof['resolution']}x24",
                                     "-auth", str(xauth), "-nolisten", "tcp"])
            procs.append(xvfb)
            audio = start_audio(sid, base_env)
            procs.append(audio["proc"])
            env = {**base_env, "PULSE_SERVER": audio["server"]}
            xsock, psock = Path(f"/tmp/.X11-unix/X{num}"), Path(f"/tmp/mv-pulse-{sid}/native")
            for _ in range(50):                       # l'ecran et le son doivent exister avant le moteur
                if xsock.exists() and psock.exists():
                    break
                time.sleep(0.1)
            keep = [str(xsock), str(psock.parent), str(xauth)]
            if not str(fw).startswith(str(udir)):     # auto-heberge : firmware partage hors du dossier joueur
                keep.append(str(fw))

            def wrap(c: list[str]) -> list[str]:
                return sandbox.wrap(ISOLATION, c, data_dir=DATA, user_dir=udir, keep=keep) if ISOLATE else c

            cmd = s["cmd"]
            try:  # config du moteur : BIOS/firmware, saves et vrai menu de la console
                cmd, env = prepare(system_id, saves, fw, s["cmd"], env, wrap, game)
            except Exception as exc:
                print(f"[multiverse] profil {system_id} non applique: {exc}")
            pad = None
            if VirtualPad:  # la manette doit exister AVANT le moteur
                try:
                    pad = VirtualPad(f"MULTIVERSE Pad {sid}")
                except Exception as exc:
                    print(f"[multiverse] manette virtuelle indisponible: {exc}")
            nice = prof["nice"]
            engine = subprocess.Popen(wrap(cmd), env=env, preexec_fn=(lambda: os.nice(nice)) if nice else None)
        except Exception as exc:
            for p in procs:
                try:
                    p.terminate()
                except Exception:
                    pass
            _free_displays.append(num)
            shutil.rmtree(f"/tmp/mv-pulse-{sid}", ignore_errors=True)
            xauth.unlink(missing_ok=True)
            if isinstance(exc, HTTPException):
                raise
            print(f"[multiverse] demarrage de {system_id} impossible: {exc!r}")
            raise HTTPException(500, "Impossible de demarrer la session")
        now = time.time()
        sessions[sid] = {"sid": sid, "system": system_id, "uid": u["id"], "username": u["username"],
                         "tier": u["tier"], "unlimited": unl, "weight": weight, "num": num, "display": display,
                         "res": prof["resolution"], "fps": prof["fps"], "w": w, "h": h, "env": env,
                         "xvfb": xvfb, "audio": audio, "engine": engine, "pad": pad,
                         "started": now, "last_input": now, "last_tick": now}
    return {"session": sid, "stream": f"/api/sessions/{sid}/stream",
            "audio": f"/api/sessions/{sid}/audio", "input": f"/ws/{sid}"}


@app.get("/api/sessions/{sid}/info")
def session_info(sid: str, u: dict = Depends(current_user)):
    sess = sessions.get(sid)
    if not sess:
        return {"alive": False, "reason": ended.get(sid, "Session terminee")}
    get_session(sid, u)
    used = ACCOUNTS.used_today(sess["uid"]) if PUBLIC else 0
    rem = quotas.remaining_seconds(CFG, view(sess), used, time.time())
    return {"alive": True, "remaining_s": None if rem is None else round(rem),
            "resolution": sess["res"], "fps": sess["fps"]}


@app.get("/api/sessions/{sid}/stream")
async def stream(sid: str, u: dict = Depends(current_user)):
    sess = get_session(sid, u)
    ff = await asyncio.create_subprocess_exec(
        "ffmpeg", "-loglevel", "error", "-f", "x11grab", "-framerate", sess["fps"],
        "-video_size", sess["res"], "-i", sess["display"], "-f", "mpjpeg", "-q:v", "6", "-",
        stdout=asyncio.subprocess.PIPE, env=sess["env"])

    async def gen():
        try:
            while chunk := await ff.stdout.read(65536):
                yield chunk
        finally:
            ff.kill()

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace;boundary=ffmpeg")


@app.get("/api/sessions/{sid}/audio")
async def audio(sid: str, u: dict = Depends(current_user)):
    sess = get_session(sid, u)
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
    origin = ws.headers.get("origin")
    if PUBLIC and origin and urlparse(origin).netloc != ws.headers.get("host"):
        await ws.close(code=1008)                      # refuse les connexions venant d'un autre site
        return
    u = user_from(ws.cookies, ws.headers)
    sess = sessions.get(sid)
    if not u or not sess or (sess["uid"] != u["id"] and u["role"] != "admin"):
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        while True:
            m = json.loads(await ws.receive_text())
            t = m.get("type")
            if t == "pad" and sess["pad"]:
                buttons, axes = m.get("buttons", []), m.get("axes", [])
                sess["pad"].update(buttons, axes)
                if any(b > 0.5 for b in buttons) or any(abs(a) > 0.3 for a in axes):
                    sess["last_input"] = time.time()   # une manette au repos n'est pas de l'activite
            elif t == "key":
                k = to_xkey(m.get("code", ""))
                if k:
                    xdo(sess, "keydown" if m.get("down") else "keyup", k)
                    sess["last_input"] = time.time()
            elif t == "mouse":
                xdo(sess, "mousemove", str(int(m["x"] * sess["w"])), str(int(m["y"] * sess["h"])))
                sess["last_input"] = time.time()
            elif t == "click":
                xdo(sess, "mousedown" if m.get("down") else "mouseup", str(m.get("button", 0) + 1))
                sess["last_input"] = time.time()
            elif t == "wheel":
                xdo(sess, "click", "5" if m.get("dy", 0) > 0 else "4")
                sess["last_input"] = time.time()
    except Exception:
        pass


@app.delete("/api/sessions/{sid}")
def stop(sid: str, u: dict = Depends(current_user)):
    get_session(sid, u)
    stop_session(sid, "Session arretee")
    return JSONResponse({"stopped": sid})


# --- fichiers prives (BIOS, firmware, ISO, dossiers de jeux) --------------------
SEGMENT_RE = re.compile(r"[\w.() -]{1,120}")
_size_cache: dict[str, tuple[float, int]] = {}


def _rel_path(system_id: str, rel: str) -> str:
    """Chemin relatif valide : sous-dossiers autorises (jusqu'a 6 niveaux), jamais de '..' ni de fichier cache."""
    if system_id not in CATALOG:
        raise HTTPException(404, "Systeme inconnu")
    parts = rel.split("/")
    if len(parts) > 6 or any(not SEGMENT_RE.fullmatch(p) or p.startswith(".") or ".." in p for p in parts):
        raise HTTPException(400, "Chemin de fichier invalide")
    return rel


def _target(u: dict, system_id: str, rel: str) -> tuple[Path, Path]:
    base = fw_dir(u, system_id)
    target = base.joinpath(*rel.split("/"))
    if not target.resolve().is_relative_to(base.resolve()):
        raise HTTPException(400, "Chemin de fichier invalide")
    return base, target


async def used_bytes(u: dict) -> int:
    """Espace utilise par le joueur, mis en cache 60 s (un jeu = des milliers d'envois successifs)."""
    hit = _size_cache.get(u["username"])
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    n = await asyncio.to_thread(dir_size, user_dir(u))
    _size_cache[u["username"]] = (time.time(), n)
    return n


@app.get("/api/files/{system_id}")
def list_files(system_id: str, u: dict = Depends(current_user)):
    _rel_path(system_id, "x")
    d = fw_dir(u, system_id)
    if not d.is_dir():
        return []
    out = []
    for f in sorted(d.iterdir()):
        if f.name.endswith(".part"):
            continue
        if f.is_file():
            out.append({"name": f.name, "size": f.stat().st_size, "dir": False})
        elif f.is_dir():
            n = size = 0
            for root, _, names in os.walk(f):
                for name in names:
                    n += 1
                    size += os.lstat(os.path.join(root, name)).st_size
            out.append({"name": f.name, "size": size, "files": n, "dir": True})
    return out


@app.get("/api/games/{system_id}")
def list_games(system_id: str, u: dict = Depends(current_user)):
    """Jeux lancables directement (systemes sans menu, ex. PS4) : games/<nom>/eboot.bin."""
    _rel_path(system_id, "x")
    g = fw_dir(u, system_id) / "games"
    if not g.is_dir():
        return []
    return sorted(d.name for d in g.iterdir() if d.is_dir() and (d / "eboot.bin").is_file())


@app.put("/api/files/{system_id}/{filename:path}")
async def upload(system_id: str, filename: str, request: Request, u: dict = Depends(current_user)):
    _rel_path(system_id, filename)
    base, final = _target(u, system_id, filename)
    final.parent.mkdir(parents=True, exist_ok=True)
    budget, used = None, 0
    if PUBLIC and not unlimited(u):
        used = await used_bytes(u)
        budget = int(quotas.tier_limits(CFG, u["tier"])["disk_gb"] * 1e9) - used
        if budget <= 0:
            raise HTTPException(413, "Espace disque plein")
    tmp, written = final.with_name(final.name + ".part"), 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                written += len(chunk)
                if budget is not None and written > budget:
                    raise HTTPException(413, "Espace disque insuffisant pour ce fichier")
                f.write(chunk)
        os.replace(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if u["username"] in _size_cache:
        _size_cache[u["username"]] = (_size_cache[u["username"]][0], used + written)
    return {"name": filename, "size": written}


@app.delete("/api/files/{system_id}/{filename:path}")
def delete_file(system_id: str, filename: str, u: dict = Depends(current_user)):
    _rel_path(system_id, filename)
    _, target = _target(u, system_id, filename)
    if target.is_dir():
        shutil.rmtree(target)           # supprime un dossier de jeu entier
    elif target.is_file():
        target.unlink()
    else:
        raise HTTPException(404)
    _size_cache.pop(u["username"], None)
    return {"deleted": filename}


@app.get("/api/saves")
def list_saves(u: dict = Depends(current_user)):
    base = user_dir(u)
    if not base.is_dir():
        return []
    return [{"system": d.name, "files": sum(1 for f in d.rglob("*") if f.is_file())}
            for d in sorted(base.iterdir()) if d.is_dir() and d.name != "firmware"]


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")
