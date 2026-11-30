#!/usr/bin/env bash
# Installe les moteurs MULTIVERSE. A lancer dans l'image/le pod (root).
# Les moteurs sans paquet apt sont installes depuis des AppImage dont tu renseignes
# l'URL dans engines/sources.env (verifie chaque URL : les liens changent a chaque version).
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== Paquets apt =="
apt-get update
apt-get install -y --no-install-recommends \
  xdotool xvfb ffmpeg pulseaudio wine64 qemu-system-x86 qemu-utils \
  dolphin-emu retroarch curl ca-certificates libfuse2 || \
  echo "Certains paquets apt manquent sur cette distribution : verifie a la main."

# shellcheck disable=SC1091
[ -f engines/sources.env ] && source engines/sources.env

install_appimage() {  # nom  url  binaire-cible
  local name="$1" url="$2" bin="$3"
  if [ -z "$url" ]; then echo "-- $name : URL absente dans engines/sources.env, ignore"; return; fi
  echo "-- $name"
  curl -fL "$url" -o "/opt/$name.AppImage"
  chmod +x "/opt/$name.AppImage"
  # Les AppImage ont besoin de FUSE ; en conteneur on les extrait.
  (cd /opt && "./$name.AppImage" --appimage-extract >/dev/null && rm -rf "/opt/$name" && mv squashfs-root "/opt/$name")
  ln -sf "/opt/$name/AppRun" "/usr/local/bin/$bin"
}

echo "== AppImage =="
install_appimage pcsx2        "${PCSX2_URL:-}"        pcsx2-qt
install_appimage duckstation  "${DUCKSTATION_URL:-}"  duckstation-qt
install_appimage rpcs3        "${RPCS3_URL:-}"        rpcs3
install_appimage xemu         "${XEMU_URL:-}"         xemu

echo "== Android (Waydroid) =="
echo "Waydroid exige un noyau avec binder : a installer a part sur un hote compatible."

echo "Termine. Pose les BIOS/firmwares dans /data/firmware/<systeme>/ (ps2, ps3, xbox...)."
