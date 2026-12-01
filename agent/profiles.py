"""Profils de configuration par moteur.

Avant chaque lancement, prepare() :
  - isole la config de chaque utilisateur (HOME / XDG_* dans son dossier de saves),
  - ecrit une config minimale qui pointe vers le BIOS/firmware et les saves,
  - fait demarrer le vrai menu de la console (fast boot desactive).

IMPORTANT : les cles de config ci-dessous sont des gabarits ecrits d'apres les formats connus de
chaque moteur. Elles sont a valider au premier test (les noms changent parfois entre versions).
Une config existante n'est jamais ecrasee : le joueur peut la modifier depuis le moteur.
"""
import subprocess
from pathlib import Path


def _first(d: Path, *patterns: str) -> Path | None:
    for pat in patterns:
        found = sorted(d.glob(pat))
        if found:
            return found[0]
    return None


def _write_once(path: Path, text: str) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _ps2(home: Path, saves: Path, fw: Path, cmd: list[str]):
    bios = _first(fw, "*.bin", "*.BIN")
    mc, st = saves / "memcards", saves / "states"
    mc.mkdir(exist_ok=True)
    st.mkdir(exist_ok=True)
    _write_once(home / ".config/PCSX2/inis/PCSX2.ini", f"""[UI]
SetupWizardIncomplete = false
StartFullscreen = true
[Folders]
Bios = {fw}
MemoryCards = {mc}
Savestates = {st}
[Filenames]
BIOS = {bios.name if bios else ''}
[EmuCore]
EnableFastBoot = false
""")
    return cmd


def _ps1(home: Path, saves: Path, fw: Path, cmd: list[str]):
    mc = saves / "memcards"
    mc.mkdir(exist_ok=True)
    _write_once(home / ".local/share/duckstation/settings.ini", f"""[Main]
SetupWizardIncomplete = false
StartFullscreen = true
[BIOS]
SearchDirectory = {fw}
PatchFastBoot = false
[MemoryCards]
Directory = {mc}
""")
    return cmd


def _dolphin(home: Path, saves: Path, fw: Path, cmd: list[str], wii: bool):
    user = saves / "dolphin"
    (user / "Config").mkdir(parents=True, exist_ok=True)
    _write_once(user / "Config/Dolphin.ini", "[Core]\nSkipIPL = False\n[Interface]\nConfirmStop = False\n")
    if wii:  # NAND Wii fournie par l'utilisateur
        nand = fw / "nand"
        if nand.is_dir() and not (user / "Wii").exists():
            (user / "Wii").symlink_to(nand, target_is_directory=True)
    else:    # IPL GameCube : fw/<REGION>/IPL.bin (USA, EUR, JAP)
        for region in ("USA", "EUR", "JAP"):
            src = fw / region / "IPL.bin"
            dst = user / "GC" / region / "IPL.bin"
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.symlink_to(src)
    return [*cmd, "-u", str(user)]


def _ps3(home: Path, saves: Path, fw: Path, cmd: list[str], env: dict, wrap):
    pup = _first(fw, "PS3UPDAT.PUP", "*.PUP", "*.pup")
    marker = home / ".mv_fw_installed"
    if pup and not marker.exists():
        # Installation unique du firmware, dans la config de CET utilisateur.
        r = subprocess.run(wrap([cmd[0], "--installfw", str(pup)]), timeout=900,
                           env=env, capture_output=True)
        if r.returncode == 0:
            marker.write_text(pup.name)
        else:
            print(f"[multiverse] installation firmware PS3 echouee: {r.stderr[-300:]!r}")
    return cmd


def _ps4(home: Path, saves: Path, fw: Path, cmd: list[str], game: str | None):
    """shadPS4 : il n'existe PAS de menu PS4 emule, le moteur lance directement un jeu.
    Syntaxe documentee par le projet : shadPS4 --fullscreen true -g <dossier CUSAxxxxx | chemin de l'eboot.bin>.
    Les modules systeme (sys_modules) doivent venir d'une PS4 que l'utilisateur possede ; on les relie au
    dossier de donnees du moteur (emplacement a valider au premier test selon la version)."""
    if not game:
        raise ValueError("aucun jeu choisi")
    eboot = fw / "games" / game / "eboot.bin"
    if not eboot.is_file():
        raise ValueError(f"eboot.bin introuvable pour {game}")
    mods = fw / "sys_modules"
    link = home / ".local/share/shadPS4/sys_modules"
    if mods.is_dir() and not link.exists():
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(mods, target_is_directory=True)
    return [*cmd, "-g", str(eboot)]


def _xbox(home: Path, saves: Path, fw: Path, cmd: list[str]):
    boot = _first(fw, "mcpx*.bin", "*mcpx*.bin", "*boot*.bin")
    flash = _first(fw, "bios*.bin", "*flash*.bin", "Complex*.bin", "*.bin")
    hdd = _first(fw, "*.qcow2", "*.img")
    _write_once(home / ".local/share/xemu/xemu/xemu.toml", f"""[general]
show_welcome = false
[sys.files]
bootrom_path = '{boot or ''}'
flashrom_path = '{flash or ''}'
hdd_path = '{hdd or ''}'
[display.window]
fullscreen_on_startup = true
""")
    return cmd


def _vm(system_id: str, saves: Path, fw: Path, cmd: list[str], env: dict):
    """VM Windows/Linux : un disque qcow2 PAR utilisateur (taille selon l'offre : MV_VM_DISK_GB), cree a partir de l'ISO fournie."""
    iso = _first(fw, "*.iso", "*.ISO")
    disk = saves / "disk.qcow2"
    if not disk.exists():
        subprocess.run(["qemu-img", "create", "-f", "qcow2", str(disk), f"{env.get('MV_VM_DISK_GB', '64')}G"], check=True)
    args = [*cmd, "-drive", f"file={disk},if=virtio", "-vga", "std", "-display", "gtk",
            "-device", "qemu-xhci", "-device", "usb-tablet", "-boot", "order=cd,once=d" if iso else "order=c"]
    if iso:
        args += ["-cdrom", str(iso)]
    return args


def prepare(system_id: str, saves: Path, fw: Path, cmd: list[str], env: dict,
            wrap=lambda c: c, game: str | None = None) -> tuple[list[str], dict]:
    """Retourne (commande finale, environnement final) pour ce systeme et cet utilisateur."""
    home = saves / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {**env, "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
           "XDG_DATA_HOME": str(home / ".local/share"), "XDG_CACHE_HOME": str(home / ".cache")}
    fw.mkdir(parents=True, exist_ok=True)
    if system_id == "ps2":
        cmd = _ps2(home, saves, fw, cmd)
    elif system_id == "ps1":
        cmd = _ps1(home, saves, fw, cmd)
    elif system_id in ("gc", "wii"):
        cmd = _dolphin(home, saves, fw, cmd, wii=system_id == "wii")
    elif system_id == "ps3":
        cmd = _ps3(home, saves, fw, cmd, env, wrap)
    elif system_id == "ps4":
        cmd = _ps4(home, saves, fw, cmd, game)
    elif system_id == "xbox":
        cmd = _xbox(home, saves, fw, cmd)
    elif system_id in ("win", "linux"):
        cmd = _vm(system_id, saves, fw, cmd, env)
    return cmd, env
