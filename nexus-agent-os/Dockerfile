# NEXUS Agent OS — production image (pure Python stdlib, no pip deps)
FROM python:3.12-slim

# bubblewrap = tenant terminal/python jail in Web Mode (required public)
RUN apt-get update \
 && apt-get install -y --no-install-recommends bubblewrap ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

# Non-root runtime user; tenant data lives in volumes (users/, profiles/)
RUN useradd --system --create-home --uid 10001 nexus

WORKDIR /app
COPY . /app
# Identity art ships as base64 text (GitHub snapshot pushes are UTF-8
# only); decode it back to the real JPEG at image build time.
RUN if [ ! -f assets/identity.jpg ] && [ -f assets/identity.jpg.b64 ]; then \
      python3 -c "import base64,pathlib; p=pathlib.Path('assets/identity.jpg'); p.write_bytes(base64.b64decode(pathlib.Path('assets/identity.jpg.b64').read_text()))"; \
    fi
RUN chown -R nexus:nexus /app

USER nexus
ENV NEXUS_ENV=production \
    NEXUS_HOST=0.0.0.0 \
    PYTHONUNBUFFERED=1
# No NEXUS_PORT here on purpose: run.py falls back to $PORT (injected by
# Render/Cloud Run) and only then to 8765. Setting NEXUS_PORT would
# shadow the platform port and break health checks there.
# NOTE: bind 0.0.0.0 only inside the container network; publish the
# port to loopback on the host and put Caddy/nginx HTTPS in front
# (see docker-compose.yml + DEPLOY.md). Never expose 8765 publicly raw.
EXPOSE 8765
VOLUME ["/app/users", "/app/profiles"]
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD curl -fsS "http://127.0.0.1:${PORT:-8765}/healthz" || exit 1
CMD ["python3", "run.py", "--web"]
