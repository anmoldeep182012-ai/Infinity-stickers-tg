FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STICKER_TMP_DIR=/tmp/sticker-tmp

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd --system --uid 10001 --create-home stickers \
    && mkdir -p /app/data /app/logs /tmp/sticker-tmp \
    && chown -R stickers:stickers /app /tmp/sticker-tmp

USER stickers
CMD ["python", "bot.py"]
