"""Regles d'acces : quotas par offre (free / premium), places reservees et priorite.
Logique pure (sans FastAPI) pour rester facile a tester. Ignoree en mode auto-heberge."""
import json
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT = {
    "max_sessions": 8,
    "capacity": 8,            # points de charge de la machine (voir "weights")
    "premium_reserved": 2,    # points reserves au premium (les comptes free ne peuvent pas les utiliser)
    # Cout d'une session selon le systeme : une PS3 pese 4 fois plus qu'une PS1.
    # A CALIBRER apres tes tests sur ton pod (CPU/GPU reels).
    "weights": {"default": 2, "nes": 1, "snes": 1, "gb": 1, "gba": 1, "n64": 1, "ds": 1, "ps1": 1,
                "psp": 2, "ps2": 2, "gc": 2, "wii": 2, "3ds": 2, "vita": 2, "android": 2, "wine": 2,
                "linux": 2, "xbox": 3, "ps3": 4, "x360": 4, "wiiu": 4, "switch": 4, "win": 4, "ps4": 5},
    "tiers": {
        "free": {"max_concurrent": 1, "max_session_min": 60, "idle_min": 10, "daily_min": 120,
                 "disk_gb": 10, "vm_disk_gb": 20, "resolution": "1280x720", "fps": 30, "nice": 10},
        "premium": {"max_concurrent": 2, "max_session_min": 240, "idle_min": 20, "daily_min": 720,
                    "disk_gb": 100, "vm_disk_gb": 64, "resolution": "1920x1080", "fps": 60, "nice": 0},
    },
}


def load(path: Path) -> dict:
    cfg = json.loads(json.dumps(DEFAULT))
    try:
        user = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return cfg
    for k, v in user.items():
        if k in ("tiers", "weights"):
            for name, vals in v.items():
                if k == "tiers":
                    cfg["tiers"].setdefault(name, {}).update(vals)
                else:
                    cfg["weights"][name] = vals
        elif not k.startswith("_"):
            cfg[k] = v
    return cfg


def weight_of(cfg: dict, system_id: str) -> int:
    w = cfg["weights"]
    return int(w.get(system_id, w.get("default", 2)))


def tier_limits(cfg: dict, tier: str) -> dict:
    return cfg["tiers"].get(tier) or cfg["tiers"]["free"]


def profile(cfg: dict, tier: str, unlimited: bool = False) -> dict:
    """Qualite de la session : resolution, images/s, priorite CPU (nice), disque de VM."""
    lim = tier_limits(cfg, "premium" if unlimited else tier)
    return {"resolution": lim["resolution"], "fps": str(lim["fps"]),
            "nice": int(lim["nice"]), "vm_disk_gb": int(lim["vm_disk_gb"])}


@dataclass
class Decision:
    ok: bool
    reason: str = ""
    evict: list = field(default_factory=list)   # sessions gratuites a couper (les plus anciennes d'abord)
    status: int = 200


def admit(cfg: dict, active: list[dict], uid: int, tier: str, used_today_s: float,
          unlimited: bool = False, weight: int = 1) -> Decision:
    """active : [{sid, uid, tier, started, unlimited, weight}, ...] ; weight = cout de la nouvelle session."""
    lim = tier_limits(cfg, tier)
    cap, mx = cfg["capacity"], cfg["max_sessions"]
    load = sum(s.get("weight", 1) for s in active)
    if not unlimited:
        mine = sum(1 for s in active if s["uid"] == uid)
        if mine >= lim["max_concurrent"]:
            return Decision(False, f"Limite atteinte : {lim['max_concurrent']} session(s) a la fois "
                                   f"avec ton offre", status=429)
        if used_today_s >= lim["daily_min"] * 60:
            return Decision(False, "Ton temps de jeu du jour est epuise. Reviens demain "
                                   "ou passe en premium.", status=429)

    def fits(load_: int, count_: int) -> bool:
        return load_ + weight <= cap and count_ + 1 <= mx

    if unlimited or tier == "premium":
        evict, load_, count_ = [], load, len(active)
        evictable = sorted((s for s in active if s["tier"] == "free" and not s["unlimited"]),
                           key=lambda s: s["started"])
        for s in evictable:                # le premium prend la place des sessions gratuites les plus anciennes
            if fits(load_, count_):
                break
            evict.append(s["sid"])
            load_ -= s.get("weight", 1)
            count_ -= 1
        if fits(load_, count_):
            return Decision(True, evict=evict)
        return Decision(False, "Serveur plein, reessaie dans quelques minutes.", status=503)

    free_cap = cap - cfg["premium_reserved"]   # les derniers points sont reserves au premium
    if weight > free_cap:
        return Decision(False, "Ce systeme est trop lourd pour l'offre gratuite sur cette instance : "
                               "il est reserve au premium.", status=403)
    if load + weight > free_cap or len(active) + 1 > mx:
        return Decision(False, "Serveur charge : les dernieres places sont reservees au premium. "
                               "Reessaie dans quelques minutes.", status=503)
    return Decision(True)


def expired(cfg: dict, s: dict, now: float) -> str | None:
    """s : {tier, started, last_input, unlimited}. Retourne la raison de coupure, ou None."""
    if s["unlimited"]:
        return None
    lim = tier_limits(cfg, s["tier"])
    if now - s["started"] > lim["max_session_min"] * 60:
        return "Duree maximale de session atteinte"
    if now - s["last_input"] > lim["idle_min"] * 60:
        return "Session fermee pour inactivite"
    return None


def remaining_seconds(cfg: dict, s: dict, used_today_s: float, now: float) -> float | None:
    """Temps restant avant la prochaine limite (None = illimite)."""
    if s["unlimited"]:
        return None
    lim = tier_limits(cfg, s["tier"])
    return max(0.0, min(lim["max_session_min"] * 60 - (now - s["started"]),
                        lim["daily_min"] * 60 - used_today_s))
