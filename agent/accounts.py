"""Comptes, jetons signes et usage quotidien. Bibliotheque standard uniquement
(sqlite3 + scrypt + HMAC), donc rien de plus a installer."""
import base64, hashlib, hmac, json, os, re, sqlite3, threading, time
from contextlib import closing
from pathlib import Path

USERNAME_RE = re.compile(r"^[a-z0-9_-]{3,20}$")
TIERS = ("free", "premium")
ROLES = ("user", "admin")
TOKEN_TTL = 7 * 86400
_PUBLIC_COLS = "id, username, role, tier, disabled, created"


def _day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def _check(password: str, stored: str) -> bool:
    try:
        _, salt, expected = stored.split("$")
        h = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(h.hex(), expected)


class Accounts:
    def __init__(self, db_path: Path, secret: bytes):
        self.db = str(db_path)
        self.secret = secret
        self.lock = threading.Lock()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._run("""CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user', tier TEXT NOT NULL DEFAULT 'free',
            disabled INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL)""")
        self._run("""CREATE TABLE IF NOT EXISTS usage(
            user_id INTEGER NOT NULL, day TEXT NOT NULL, seconds REAL NOT NULL DEFAULT 0,
            PRIMARY KEY(user_id, day))""")

    def _run(self, sql, args=(), one=False, many=False):
        with self.lock, closing(sqlite3.connect(self.db, timeout=10)) as c:
            c.row_factory = sqlite3.Row
            cur = c.execute(sql, args)
            c.commit()
            if one:
                r = cur.fetchone()
                return dict(r) if r else None
            if many:
                return [dict(r) for r in cur.fetchall()]
            return cur.lastrowid

    # --- comptes -----------------------------------------------------------
    def get(self, uid: int):
        return self._run(f"SELECT {_PUBLIC_COLS} FROM users WHERE id=?", (uid,), one=True)

    def register(self, username: str, password: str, open_registration: bool = True) -> dict:
        username = (username or "").strip().lower()
        if not USERNAME_RE.match(username):
            raise ValueError("Nom invalide : 3 a 20 caracteres (a-z, 0-9, - et _)")
        if not 8 <= len(password or "") <= 200:
            raise ValueError("Mot de passe : 8 caracteres minimum")
        first = self._run("SELECT COUNT(*) AS n FROM users", one=True)["n"] == 0
        if not first and not open_registration:
            raise ValueError("Les inscriptions sont fermees")
        role, tier = ("admin", "premium") if first else ("user", "free")  # le 1er compte est l'admin
        try:
            uid = self._run("INSERT INTO users(username, pw_hash, role, tier, created) VALUES(?,?,?,?,?)",
                            (username, _hash(password), role, tier, time.time()))
        except sqlite3.IntegrityError:
            raise ValueError("Ce nom est deja pris") from None
        return self.get(uid)

    def verify(self, username: str, password: str):
        row = self._run("SELECT id, pw_hash, disabled FROM users WHERE username=?",
                        ((username or "").strip().lower(),), one=True)
        # on hache meme si le compte n'existe pas (temps de reponse constant)
        ok = _check(password or "", row["pw_hash"] if row else _hash("x"))
        if not row or not ok or row["disabled"]:
            return None
        return self.get(row["id"])

    def list_users(self) -> list[dict]:
        return self._run(f"SELECT {_PUBLIC_COLS} FROM users ORDER BY id", many=True)

    def update_user(self, uid: int, tier=None, role=None, disabled=None) -> dict | None:
        if tier is not None:
            if tier not in TIERS:
                raise ValueError("Offre inconnue")
            self._run("UPDATE users SET tier=? WHERE id=?", (tier, uid))
        if role is not None:
            if role not in ROLES:
                raise ValueError("Role inconnu")
            self._run("UPDATE users SET role=? WHERE id=?", (role, uid))
        if disabled is not None:
            self._run("UPDATE users SET disabled=? WHERE id=?", (1 if disabled else 0, uid))
        return self.get(uid)

    # --- jetons ------------------------------------------------------------
    def _sign(self, body: str) -> str:
        return hmac.new(self.secret, body.encode(), hashlib.sha256).hexdigest()

    def make_token(self, uid: int) -> str:
        payload = json.dumps({"u": uid, "e": int(time.time()) + TOKEN_TTL}).encode()
        body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
        return f"{body}.{self._sign(body)}"

    def user_from_token(self, token: str):
        try:
            body, sig = token.split(".")
            if not hmac.compare_digest(sig, self._sign(body)):
                return None
            data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            if data["e"] < time.time():
                return None
            user = self.get(int(data["u"]))
        except Exception:
            return None
        return user if user and not user["disabled"] else None

    # --- usage -------------------------------------------------------------
    def add_usage(self, uid: int, seconds: float) -> None:
        if seconds <= 0:
            return
        self._run("""INSERT INTO usage(user_id, day, seconds) VALUES(?,?,?)
                     ON CONFLICT(user_id, day) DO UPDATE SET seconds = seconds + excluded.seconds""",
                  (uid, _day(), seconds))

    def used_today(self, uid: int) -> float:
        row = self._run("SELECT seconds FROM usage WHERE user_id=? AND day=?", (uid, _day()), one=True)
        return row["seconds"] if row else 0.0
