FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && groupadd -g 10001 app && useradd -u 10001 -g app -M app && mkdir /state && chown app:app /state
COPY common common
COPY backend backend
# Git checkout may have umask 077; keep code root-owned but readable by the runtime UID.
RUN chmod -R a+rX /app/common /app/backend
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "64", "--ws-max-size", "16384", "--no-access-log"]
