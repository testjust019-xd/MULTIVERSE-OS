# MULTIVERSE

Plateforme open source de virtualisation, d'emulation et de cloud gaming, pilotee depuis une interface web unifiee.
Windows 7 a 11, Linux, Android, PlayStation, Xbox, Nintendo : chaque environnement s'utilise comme une vraie machine
(ecran, audio, clavier, souris, manette).

## Principe
- **Vrai menu des consoles** : BIOS/firmware fournis par l'utilisateur (`/data/firmware/<systeme>/`). Le moteur demarre le BIOS, donc on obtient le vrai menu (PS2, PS1, XMB PS3, IPL GameCube, Wii Menu, dashboard Xbox).
- **Deux types de moteurs** : `container` (consoles, Android, Wine, tourne sur RunPod) et `vm` (Windows/Linux complets, necessite `/dev/kvm`).
- **Agent hote** : lance le moteur dans un ecran virtuel (Xvfb), diffuse en MJPEG, recoit manette/clavier par WebSocket.
- Rien n'est embarque : ni BIOS, ni firmware, ni ISO, ni jeux.

## Catalogue des consoles

Le catalogue central est defini dans `engines/catalog.json`. Il regroupe les familles suivantes :

| Famille | Plateformes |
|---|---|
| Sony | PS1, PS2, PS3, PS4, PS5, PSP, PS Vita |
| Microsoft Xbox | Xbox, Xbox 360, Xbox One, Xbox Series X/S |
| Nintendo | NES, SNES, N64, Game Boy, GBA, DS, 3DS, GameCube, Wii, Wii U, Switch, Switch 2 |

Les champs `status` indiquent la maturite generale : `stable`, `variable`, `available`, `experimental` ou `very_experimental`. Ils ne garantissent jamais la compatibilite de chaque jeu.

**Important :** une entree avec `catalog_only: true` est referencee dans le catalogue mais n'est pas encore executable par l'agent. L'API expose maintenant `available`, `engine_installed` et `availability_reason` pour distinguer un moteur installe d'une simple entree de catalogue. La Nintendo Switch est referencee comme support disponible, avec compatibilite variable selon le moteur et le jeu. PS5, Xbox One/Series et Switch 2 restent des entrees de recherche/compatibilite experimentale, pas des promesses de jeu fonctionnel.

Aucun BIOS, firmware, jeu, cle ou image proprietaire n'est fourni par MULTIVERSE. L'utilisateur doit fournir ses propres fichiers obtenus legalement.

### PS4 (shadPS4, experimental)
- **Pas de menu PS4** : contrairement a la PS2/PS3, il n'existe pas de dashboard PS4 emule. Le moteur lance directement un jeu :
  `shadps4 --fullscreen true -g <games/<nom>/eboot.bin>`. L'interface propose donc un **choix de jeu** parmi ceux envoyes par le joueur.
- **Fichiers du joueur** (dans son espace prive, ou `/data/firmware/ps4/` en auto-heberge) :
  `games/<nom du jeu>/eboot.bin` (+ le reste du dossier du jeu) et `sys_modules/*.sprx` (modules systeme extraits de **sa propre** PS4).
- Le projet shadPS4 est jeune : beaucoup de jeux ne fonctionnent pas ou mal ; consulte sa liste de compatibilite.
- Poids de charge eleve (5 points sur 8 par defaut) : une session PS4 occupe l'essentiel d'une machine.
- Envoi d'un dossier de jeu : `PUT /api/files/ps4/games/<nom>/<chemin du fichier>` (sous-dossiers autorises, 6 niveaux max),
  `GET /api/games/ps4` liste les jeux, `DELETE /api/files/ps4/games/<nom>` supprime un jeu entier.
- Installation du moteur : renseigne `SHADPS4_URL` dans `engines/sources.env` (AppImage officielle) puis `scripts/install-engines.sh`.

## Deux modes
| | `selfhost` (defaut) | `public` |
|---|---|---|
| Pour qui | ton propre serveur | une instance partagee avec d'autres |
| Comptes | non | oui (le 1er compte cree = admin) |
| Quotas | **aucun** | par offre `free` / `premium` (`quotas.json`) |
| BIOS / ISO | `/data/firmware/<systeme>/` | **prives par utilisateur**, envoyes depuis l'interface |

Chacun peut heberger MULTIVERSE sur son propre RunPod en mode `selfhost` : aucune limite ne s'applique.

## Offres de l'instance publique (modifiables dans `quotas.json`)
| | free | premium |
|---|---|---|
| Sessions simultanees | 1 | 2 |
| Duree max d'une session | 60 min | 240 min |
| Fermeture si inactif | 10 min | 20 min |
| Temps de jeu par jour | 120 min | 720 min |
| Disque (saves + fichiers) | 10 Go | 100 Go |
| Qualite | 720p / 30 i/s | 1080p / 60 i/s |
| Priorite CPU | basse | normale |

### Charge de la machine (points)
Une session ne coute pas pareil selon le systeme : la machine a une **capacite en points** (`capacity`, 8 par defaut) et
chaque systeme a un **poids** (`weights`) : PS1 = 1, PS2 = 2, Xbox = 3, **PS3 = 4**, Windows (VM) = 4...
Avec les valeurs par defaut, **deux PS3 = 8/8 = 100 % de la machine**. Ces poids sont des estimations : a calibrer
apres tes tests avec le vrai CPU/GPU de ton pod (RPCS3 est surtout limite par le CPU).

**Quand la machine est chargee :** `premium_reserved` points sont reserves au premium (un compte gratuit ne peut pas
les utiliser, et un systeme trop lourd pour la part gratuite lui est refuse). Si tout est plein, un compte premium prend la
place des sessions gratuites les plus anciennes, autant que necessaire (les joueurs sont prevenus). Un admin n'a aucun quota.
En auto-heberge, aucun budget de charge (seulement `MV_MAX_SESSIONS`), sauf si tu definis `MV_CAPACITY`.

## Demarrage
```bash
docker build -f docker/Dockerfile -t multiverse .
# auto-heberge (defaut)
docker run --gpus all --device /dev/uinput -p 8000:8000 -v /data:/data multiverse
# instance publique
docker run --gpus all --device /dev/uinput -p 8000:8000 -v /data:/data \
  -e MV_MODE=public -e MV_SECRET="$(openssl rand -hex 32)" multiverse
# ouvrir http://<ip>:8000  (en public : toujours derriere HTTPS, le proxy RunPod le fournit)
```
Variables : `MV_MODE`, `MV_SECRET`, `MV_OPEN_REGISTRATION` (0 = inscriptions fermees), `MV_MAX_SESSIONS`, `MV_CAPACITY`, `MV_DATA`,
`MV_ISOLATE=1` (isolation aussi en auto-heberge), `MV_ALLOW_PARTIAL_ISOLATION=1`, `MV_ALLOW_UNISOLATED=1` (voir Securite).

## Securite (mode public)
- Mots de passe haches (scrypt), jetons signes (HMAC) en cookie `HttpOnly` + `SameSite=Lax`, anti force brute par compte.
- Chaque session n'est accessible qu'a son proprietaire (ou a un admin) ; WebSocket verifiee (origine + compte).
- Le secret n'est jamais transmis aux moteurs.
- **Isolation des sessions** (`agent/sandbox.py`), testee au demarrage de l'agent (`/api/status` -> `isolation`) :
  1. **Ecran X11 a cookie** : une session ne peut pas voir ni piloter l'ecran d'une autre.
  2. **Reseau coupe** : aucun acces Internet depuis un moteur ou une VM (pas de minage, pas d'attaque depuis ton IP).
  3. **Fichiers caches** (bubblewrap) : le moteur ne voit que le dossier de son joueur, pas `/data` (comptes, secret, autres joueurs).
  Les sessions publiques exigent `bwrap`. Sans lui, **elles sont refusees** (echec ferme). Un fallback reseau seul existe
  (`MV_ALLOW_PARTIAL_ISOLATION=1`) mais laisse `/data` lisible : a eviter en public.
  Si ton hebergeur interdit les namespaces (a verifier sur RunPod), l'isolation par bwrap sera indisponible : il faudra alors
  une isolation par utilisateur systeme (uid) ou un hote different pour les sessions publiques.
- Un firmware envoye par un joueur est installe dans le bac a sable aussi.

## Structure
- `engines/catalog.json` : systemes, moteurs, commandes de lancement (a verifier selon les versions)
- `agent/main.py` : API, sessions, flux video/audio, entrees, fichiers prives
- `agent/accounts.py`, `agent/quotas.py` : comptes et regles d'acces (offres, priorite)
- `quotas.json` : limites des offres free/premium
- `web/index.html` : interface unifiee
- `docker/Dockerfile` : image de base

## Fait
- Manette virtuelle (uinput), clavier, souris, molette
- Audio (Ogg/Opus, PulseAudio prive par session)
- Sauvegardes par utilisateur : `/data/users/<user>/<systeme>/` (variable `MV_SAVES` donnee au moteur)
- Limite de sessions, verification des BIOS/firmwares manquants, `/api/status`
- Installation des moteurs disponibles pendant le build Docker via `scripts/install-engines.sh` ; les moteurs optionnels absents des depots sont ignores et signales.
- Diagnostic reel par systeme via `GET /api/systems` (`available`, `engine_installed`, `availability_reason`). Un lancement refuse proprement les moteurs non installes ou encore experimentaux (`catalog_only`).
- Profils par moteur (`agent/profiles.py`) : config isolee par utilisateur, BIOS/firmware et saves branches, vrai menu au demarrage, firmware PS3 installe une fois, disque qcow2 par utilisateur pour les VM

## A faire
1. Integrer progressivement les moteurs encore marques `catalog_only` et valider leurs commandes/options sur les versions installees.
2. **Valider l'isolation sur ton pod** (`GET /api/status` doit afficher `"isolation": "bwrap"`) : bwrap n'a pas pu etre teste ici
   (les moteurs doivent aussi fonctionner sans reseau ni lecture de `/data`)
3. Valider les cles de config de `agent/profiles.py` sur les vraies versions des moteurs (premier test)
4. WebRTC a la place du MJPEG (latence), encodage GPU (NVENC)
5. Arret automatique du pod quand personne n'est connecte (economie RunPod) et paiement du premium
6. Telechargement/gestion des moteurs depuis l'interface, firmware PS3 au premier lancement depuis l'UI
7. Multi-machines (plusieurs agents derriere une seule interface)
