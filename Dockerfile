FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements*.txt fontes.json* ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-voz.txt
COPY omatorrent omatorrent
ENV OMAT_CONFIG_DIR=/config OMAT_DOWNLOADS=/data PYTHONUNBUFFERED=1
RUN mkdir /config /data && chown 1000:1000 /config /data
USER 1000:1000
VOLUME ["/config", "/data"]
CMD ["python", "-m", "omatorrent"]
