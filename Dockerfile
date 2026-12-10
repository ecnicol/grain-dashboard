# Grain Dashboard: one image, used by both the web app and the background scheduler.
# Your data, config.yaml and secrets.yaml live in /data (a NAS folder), never in the image.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 DATA_DIR=/data TZ=America/New_York

# Tesseract reads bid pictures (Heritage)
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tzdata curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .

VOLUME /data
EXPOSE 8501
HEALTHCHECK --interval=60s --timeout=5s CMD curl -fs http://127.0.0.1:8501/_stcore/health || exit 1
CMD ["streamlit", "run", "Home.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
