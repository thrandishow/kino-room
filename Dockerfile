FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY kino/ ./kino/
COPY web/ ./web/
COPY static/ ./static/

# Large temporary videos use the container filesystem, not a RAM-backed tmpfs.
USER 10001:10001
EXPOSE 8765
CMD ["python", "-m", "uvicorn", "kino.main:app", "--host", "0.0.0.0", "--port", "8765", "--workers", "1", "--ws", "websockets-sansio", "--ws-max-size", "16384", "--no-access-log", "--timeout-graceful-shutdown", "15"]
