# An example, not a supported image: see docs/DOCKER.md for how to run it and what to watch out for.
#   docker build -t marker-clusters .
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# Installing as root is fine inside the image: no warning about it
ENV PIP_ROOT_USER_ACTION=ignore
# PyTorch's CPU build. For an NVIDIA card use .../whl/cu126 instead and run the container with --gpus all
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --uid 1000 --create-home mc && mkdir -p cache backups && chown mc cache backups
USER mc
# Downloaded models and compiled code are kept with the data, so a new container does not fetch them again
ENV MC_DOCKER=1 MC_LOOP=1 PYTHONUNBUFFERED=1 HF_HOME=/app/cache/hf NUMBA_CACHE_DIR=/app/cache/numba
VOLUME ["/app/cache", "/app/backups"]
EXPOSE 8766
STOPSIGNAL SIGINT
CMD ["sh", "docker-start.sh"]
