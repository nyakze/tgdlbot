FROM node:current-slim AS node

FROM python:3.11-slim

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

# Node (current release) for solving YouTube JS challenges
COPY --from=node /usr/local/bin/node /usr/local/bin/node

WORKDIR /app

ENV DATA_DIR="/app/data"
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY main.py strings.py tunnel.py settings.py storage.py formatting.py media.py stats.py status.py ./

# The bot runs as a non-root user — set via `user:` in docker-compose.yml
# (BOT_UID/BOT_GID in .env should match the owner of ./data on the host).

CMD ["python", "main.py"]
