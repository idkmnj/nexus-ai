# NEXUS Agent OS — Hugging Face Docker Space (port 7860)
FROM python:3.12-slim

# bubblewrap = tenant terminal/python jail in Web Mode (best effort on HF;
# if user namespaces are blocked in the Space, terminal falls back weaker —
# see HF-DEPLOY.md honest limits)
RUN apt-get update \
 && apt-get install -y --no-install-recommends bubblewrap ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

# HF Spaces run containers as UID 1000; create that user explicitly.
RUN useradd -m -u 1000 user
WORKDIR /app
COPY --chown=user:user . /app
RUN chmod +x /app/entrypoint.sh && mkdir -p /app/users /app/profiles \
 && chown -R user:user /app
USER user

ENV NEXUS_ENV=production \
    NEXUS_HOST=0.0.0.0 \
    NEXUS_PORT=7860 \
    PORT=7860 \
    NEXUS_BLOCK_PRIVATE_URLS=1 \
    PYTHONUNBUFFERED=1
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD curl -fsS http://127.0.0.1:7860/healthz || exit 1
CMD ["/app/entrypoint.sh"]
