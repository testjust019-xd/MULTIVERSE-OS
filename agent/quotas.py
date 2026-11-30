"""Regles d'acces : quotas par offre (free / premium), places reservees et priorite.
Logique pure (sans FastAPI) pour rester facile a tester. Ignoree en mode auto-heberge."""
import json
from dataclasses import dataclass
from pathlib import Path

DEFAULT = {
    "max_sessions": 4,
    "premium_reserved": 1,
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
        if k == "tiers":
            for name, vals in v.items():
                cfg["tiers"].setdefault(name, {}).update(vals)
        elif not k.startswith("_"):
            cfg[k] = v
    return cfg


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
    evict: str | None = None   # id d'une session gratuite a couper pour faire de la place
    status: int = 200


def admit(cfg: dict, active: list[dict], uid: int, tier: str, used_today_s: float,
          unlimited: bool = False) -> Decision:
    """active : [{sid, uid, tier, started, unlimited}, ...]"""
    lim = tier_limits(cfg, tier)
    total, mx = len(active), cfg["max_sessions"]
    if not unlimited:
        mine = sum(1 for s in active if s["uid"] == uid)
        if mine >= lim["max_concurrent"]:
            return Decision(False, f"Limite atteinte : {lim['max_concurrent']} session(s) a la fois "
                                   f"avec ton offre", status=429)
        if used_today_s >= lim["daily_min"] * 60:
            return Decision(False, "Ton temps de jeu du jour est epuise. Reviens demain "
                                   "ou passe en premium.", status=429)
    evictable = [s for s in active if s["tier"] == "free" and not s["unlimited"]]
    if unlimited or tier == "premium":
        if total >= mx:
            if evictable:  # le premium prend la place de la session gratuite la plus ancienne
                return Decision(True, evict=min(evictable, key=lambda s: s["started"])["sid"])
            return Decision(False, "Serveur plein, reessaie dans quelques minutes.", status=503)
        return Decision(True)
    cap = mx - cfg["premium_reserved"]  # les derniere places sont reservees au premium
    if total >= mx or len(evictable) >= cap:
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
