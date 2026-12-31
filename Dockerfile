FROM node:24-bookworm-slim AS node-runtime
FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 REELDROP_CLOUD=1 PORT=10000
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 reeldrop
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py discovery.py media_profiles.py sample.mp4 sunset.mp4 ./
COPY cloud_media_tool.py /opt/reeldrop-media/ffmpeg
COPY cloud_media_tool.py /opt/reeldrop-media/ffprobe
RUN chmod 755 /opt/reeldrop-media/ffmpeg /opt/reeldrop-media/ffprobe
ENV REELDROP_MEDIA_TOOLS=/opt/reeldrop-media
USER reeldrop
EXPOSE 10000
CMD ["python", "-B", "app.py"]
