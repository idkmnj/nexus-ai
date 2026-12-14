FROM python:3.12-slim
WORKDIR /app
COPY backend ./backend
COPY frontend ./frontend
# GitHub tools: manifests/licenses/installer only -- binaries are local-only
# (cloud multi-user exec is disabled; run tools/install_github_tools.py locally)
COPY tools ./tools
# Cloud mode: login required, private/loopback outbound targets blocked
# (SSRF guard), rate limits keyed by real client IP behind Railway proxy.
# No API keys are planted; each user enters their own key in their session.
ENV SABLE_HOST=0.0.0.0 SABLE_REQUIRE_AUTH=1 SABLE_TRUST_PROXY=1 \
    SABLE_FRONTEND_DIR=/app/frontend SABLE_DATA_DIR=/app/data \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd --system --home /app sable && mkdir -p /app/data \
    && chown -R sable /app
USER sable
EXPOSE 8765
CMD ["python3", "backend/server.py"]
