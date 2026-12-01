FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04
ENV DEBIAN_FRONTEND=noninteractive MV_DATA=/data
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip xvfb xdotool ffmpeg pulseaudio x11-utils mesa-vulkan-drivers libvulkan1 \
    wine64 qemu-system-x86 bubblewrap util-linux \
  && rm -rf /var/lib/apt/lists/*
RUN pip3 install --no-cache-dir fastapi "uvicorn[standard]" evdev
WORKDIR /app
COPY . /app
# Installe les moteurs disponibles et affiche ceux qui restent a configurer.
RUN bash scripts/install-engines.sh && rm -rf /var/lib/apt/lists/*
EXPOSE 8000
# Manette virtuelle : lancer avec --device /dev/uinput (ou --privileged)
CMD ["uvicorn", "agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
