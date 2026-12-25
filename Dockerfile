# LifePilot server: API + heartbeat + (optional) Telegram door, in one small container.
#   docker compose up -d          (see docs/deploy.md)
FROM python:3.12-slim

# Extras to install: server is required; claude enables the Claude router; apps connects Notion, Todoist
# and others; voice-agent runs talks and calls (Pipecat + Gemini Live); push rings the Android app through Firebase. Add voice
# for local speech-to-text of Telegram voice notes (much bigger image).
ARG EXTRAS="server,chat,google,claude,apps,voice-agent,push"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LIFEPILOT_HOST=0.0.0.0 \
    LIFEPILOT_PORT=8080 \
    LIFEPILOT_DB=/data/lifepilot.db \
    USE_ACTIVITYWATCH=false

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY lifepilot ./lifepilot
RUN pip install --no-cache-dir ".[${EXTRAS}]" \
 && useradd --system --uid 10001 lifepilot \
 && mkdir -p /data \
 && chown lifepilot /data

USER lifepilot
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4)"
CMD ["python", "-m", "lifepilot", "serve"]
