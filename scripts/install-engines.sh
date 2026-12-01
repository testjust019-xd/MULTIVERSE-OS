#!/usr/bin/env bash
# Installe les moteurs disponibles dans les depots Ubuntu et les AppImages configures.
# Les paquets absents du depot de la distribution sont ignores sans bloquer l'installation.
set -Eeuo pipefail
cd "$(dirname "$0")/.."

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Lance ce script en root : sudo bash scripts/install-engines.sh" >&2
  exit 1
fi

echo "== Dependances MULTIVERSE =="
apt-get update
apt-get install -y --no-install-recommends \
  xdotool xvfb ffmpeg pulseaudio x11-utils curl ca-certificates \
  mesa-vulkan-drivers libvulkan1 libfuse2 qemu-system-x86 qemu-utils \
  wine64 bubblewrap util-linux

# Les moteurs facultatifs sont installes seulement si le paquet existe dans les depots actifs.
install_optional_package() {
  local package="$1"
  if apt-cache show "$package" >/dev/null 2>&1; then
    echo "-- Installation $package"
    apt-get install -y --no-install-recommends "$package"
  else
    echo "-- Ignore : paquet $package indisponible dans les depots actifs"
  fi
}

echo "== Moteurs facultatifs =="
for package in dolphin-emu retroarch pcsx2 rpcs3 xemu ppsspp; do
  install_optional_package "$package"
done

# AppImages : URLs officielles a renseigner explicitement dans engines/sources.env.
if [[ -f engines/sources.env ]]; then
  # shellcheck disable=SC1091
  source engines/sources.env
fi

install_appimage() {
  local name="$1" url="$2" binary="$3"
  [[ -n "$url" ]] || { echo "-- $name : URL absente, conserve le paquet systeme s'il existe"; return 0; }
  echo "-- Installation AppImage $name"
  mkdir -p /opt
  curl --fail --location --retry 3 "$url" -o "/opt/$name.AppImage"
  chmod 0755 "/opt/$name.AppImage"
  local extract="/opt/$name.extracted"
  rm -rf "$extract"
  mkdir -p "$extract"
  (cd "$extract" && "/opt/$name.AppImage" --appimage-extract >/dev/null)
  rm -rf "/opt/$name"
  mv "$extract/squashfs-root" "/opt/$name"
  ln -sfn "/opt/$name/AppRun" "/usr/local/bin/$binary"
}

install_appimage pcsx2 "${PCSX2_URL:-}" pcsx2-qt
install_appimage duckstation "${DUCKSTATION_URL:-}" duckstation-qt
install_appimage rpcs3 "${RPCS3_URL:-}" rpcs3
install_appimage xemu "${XEMU_URL:-}" xemu
install_appimage shadps4 "${SHADPS4_URL:-}" shadps4

echo
echo "== Verification des binaires =="
for binary in duckstation-qt pcsx2-qt rpcs3 dolphin-emu xemu shadps4 ppsspp retroarch qemu-system-x86_64; do
  if command -v "$binary" >/dev/null 2>&1; then
    printf 'OK      %s -> %s\n' "$binary" "$(command -v "$binary")"
  else
    printf 'ABSENT  %s\n' "$binary"
  fi
done

echo
echo "Installation terminee. Les BIOS, firmwares, cles et jeux restent a fournir par l'utilisateur."
