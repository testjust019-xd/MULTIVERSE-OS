FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04
ENV DEBIAN_FRONTEND=noninteractive MV_DATA=/data
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip xvfb ffmpeg pulseaudio x11-utils mesa-vulkan-drivers libvulkan1 \
    wine64 qemu-system-x86 \
  && rm -rf /var/lib/apt/lists/*
RUN pip3 install --no-cache-dir fastapi "uvicorn[standard]" evdev
WORKDIR /app
COPY . /app
# Les moteurs (pcsx2, duckstation, rpcs3, dolphin, xemu...) s'installent via AppImage/paquets dans /opt et /usr/local/bin.
EXPOSE 8000
# Manette virtuelle : lancer avec --device /dev/uinput (ou --privileged)
CMD ["uvicorn", "agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
