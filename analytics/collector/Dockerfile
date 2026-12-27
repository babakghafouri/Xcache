FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY collector/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && groupadd -g 10001 app && useradd -u 10001 -g app -M app && mkdir /state && chown app:app /state
COPY common common
COPY collector collector
# Git checkout may have umask 077; keep code root-owned but readable by the runtime UID.
RUN chmod -R a+rX /app/common /app/collector
USER 10001:10001
CMD ["python", "-m", "collector.parser"]
