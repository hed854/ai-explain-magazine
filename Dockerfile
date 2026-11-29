FROM python:3.13-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    AEM_DATA_DIR=/data \
    AEM_AUTHORS_DIR=/app/prompts/authors \
    AEM_FORMATS_DIR=/app/prompts/formats \
    AEM_LOG_LEVEL=INFO

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY aem ./aem
COPY data/authors ./prompts/authors
COPY data/formats ./prompts/formats

RUN mkdir -p /data

VOLUME ["/data"]

ENTRYPOINT ["python", "-m", "aem"]
