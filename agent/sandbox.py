"""Isolation des sessions (obligatoire en mode public).

Trois couches :
  1. Ecran X11 protege par cookie (MIT-MAGIC-COOKIE) : une session ne peut pas voir ni piloter l'ecran d'une autre.
  2. Reseau coupe : un moteur ou une VM n'a aucun acces Internet (pas de minage, pas d'attaque depuis ton IP).
  3. Systeme de fichiers cache (bubblewrap) : le moteur ne voit que le dossier de SON joueur ; /data (comptes,
     secret de signature, fichiers des autres joueurs) et /tmp (sockets des autres sessions) lui sont invisibles.

Methodes (de la plus a la moins protectrice) :
  "bwrap"         reseau + fichiers + processus isoles   -> requis par defaut en mode public
  "unshare"       reseau seul                            -> /data reste lisible : MV_ALLOW_PARTIAL_ISOLATION=1
  "unshare-user"  reseau seul (via user namespace)       -> idem
  None            rien                                   -> sessions publiques refusees (MV_ALLOW_UNISOLATED=1 pour forcer)
"""
import shutil
import struct
import subprocess
from pathlib import Path

FAMILY_WILD = 0xFFFF   # l'entree vaut pour n'importe quelle machine/nom d'hote


def _ok(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def probe() -> str | None:
    """Teste ce que cette machine autorise REELLEMENT (un conteneur RunPod peut interdire les namespaces)."""
    if shutil.which("bwrap") and _ok(["bwrap", "--unshare-net", "--ro-bind", "/", "/", "true"]):
        return "bwrap"
    if shutil.which("unshare"):
        if _ok(["unshare", "--net", "true"]):
            return "unshare"
        if _ok(["unshare", "--user", "--map-root-user", "--net", "true"]):
            return "unshare-user"
    return None


def write_xauthority(path: Path, cookie: bytes) -> None:
    """Ecrit un fichier .Xauthority (format binaire X11) contenant UN cookie MIT-MAGIC-COOKIE-1.
    Famille 'wild' + numero vide : valable pour n'importe quel affichage, donc le meme fichier sert
    au serveur Xvfb (-auth) et aux clients (XAUTHORITY)."""
    def field(b: bytes) -> bytes:
        return struct.pack(">H", len(b)) + b
    entry = struct.pack(">H", FAMILY_WILD) + field(b"") + field(b"") + field(b"MIT-MAGIC-COOKIE-1") + field(cookie)
    path.write_bytes(entry)
    path.chmod(0o600)


def wrap(method: str | None, cmd: list[str], *, data_dir: Path, user_dir: Path, keep: list[str]) -> list[str]:
    """Enveloppe la commande d'un moteur dans le bac a sable.
    keep : chemins (sockets X, dossier audio, .Xauthority) de CETTE session a laisser visibles."""
    if method == "bwrap":
        args = ["bwrap", "--unshare-net", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--new-session",
                "--ro-bind", "/", "/", "--dev-bind", "/dev", "/dev", "--proc", "/proc",
                "--tmpfs", str(data_dir),                      # cache comptes, secret et dossiers des autres joueurs
                "--bind", str(user_dir), str(user_dir),        # ...sauf le dossier du joueur
                "--tmpfs", "/tmp"]                             # cache les sockets des autres sessions
        for p in keep:
            args += ["--bind", p, p]
        return args + ["--", *cmd]
    if method == "unshare":
        return ["unshare", "--net", *cmd]
    if method == "unshare-user":
        return ["unshare", "--user", "--map-root-user", "--net", *cmd]
    return cmd
