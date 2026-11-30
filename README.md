# MULTIVERSE

Plateforme open source de virtualisation, d'emulation et de cloud gaming, pilotee depuis une interface web unifiee.
Windows 7 a 11, Linux, Android, PlayStation, Xbox, Nintendo : chaque environnement s'utilise comme une vraie machine
(ecran, audio, clavier, souris, manette).

## Principe
- **Vrai menu des consoles** : BIOS/firmware fournis par l'utilisateur (`/data/firmware/<systeme>/`). Le moteur demarre le BIOS, donc on obtient le vrai menu (PS2, PS1, XMB PS3, IPL GameCube, Wii Menu, dashboard Xbox).
- **Deux types de moteurs** : `container` (consoles, Android, Wine, tourne sur RunPod) et `vm` (Windows/Linux complets, necessite `/dev/kvm`).
- **Agent hote** : lance le moteur dans un ecran virtuel (Xvfb), diffuse en MJPEG, recoit manette/clavier par WebSocket.
- Rien n'est embarque : ni BIOS, ni firmware, ni ISO, ni jeux.

## Demarrage
```bash
docker build -f docker/Dockerfile -t multiverse .
docker run --gpus all --device /dev/uinput -p 8000:8000 -v /data:/data multiverse
# ouvrir http://<ip>:8000
```

## Structure
- `engines/catalog.json` : systemes, moteurs, commandes de lancement (a verifier selon les versions)
- `agent/main.py` : API de sessions, flux video, entrees
- `web/index.html` : interface unifiee
- `docker/Dockerfile` : image de base

## Fait
- Manette virtuelle (uinput), clavier, souris, molette
- Audio (Ogg/Opus, PulseAudio prive par session)
- Sauvegardes par utilisateur : `/data/users/<user>/<systeme>/` (variable `MV_SAVES` donnee au moteur)
- Limite de sessions, verification des BIOS/firmwares manquants, `/api/status`
- Script d'installation des moteurs : `scripts/install-engines.sh` + `engines/sources.env`
- Profils par moteur (`agent/profiles.py`) : config isolee par utilisateur, BIOS/firmware et saves branches, vrai menu au demarrage, firmware PS3 installe une fois, disque qcow2 par utilisateur pour les VM

## A faire
1. Valider les cles de config de `agent/profiles.py` sur les vraies versions des moteurs (premier test)
2. WebRTC a la place du MJPEG (latence), encodage GPU (NVENC)
3. Comptes, authentification, quotas par utilisateur
4. Telechargement/gestion des moteurs depuis l'interface
5. Installation du firmware PS3 au premier lancement, ISO Windows et disques de VM
6. Multi-machines (plusieurs agents derriere une seule interface)
