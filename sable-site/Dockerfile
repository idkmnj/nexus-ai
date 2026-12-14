FROM python:3.12-slim
WORKDIR /app
COPY backend ./backend
COPY frontend ./frontend
ENV SABLE_HOST=0.0.0.0 SABLE_REQUIRE_AUTH=1 SABLE_FRONTEND_DIR=/app/frontend SABLE_DATA_DIR=/app/data PYTHONUNBUFFERED=1
EXPOSE 8765
CMD ["python3", "backend/server.py"]
