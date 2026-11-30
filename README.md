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

## Feuille de route
1. ~~Manette virtuelle uinput~~ (fait) ; clavier/souris pour VM et Android
2. Audio (PulseAudio -> Opus/WebRTC) et remplacement du MJPEG par WebRTC
3. Sauvegardes par utilisateur (cartes memoire, saves, states)
4. Gestion des ressources et file d'attente de sessions
5. Moteurs telechargeables/configurables, comptes, multi-machines
