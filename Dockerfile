FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

RUN apt-get update \
 && apt-get install -y --no-install-recommends git tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -u 1000 -m contexte \
 && mkdir /data && chown contexte:contexte /data

WORKDIR /srv
COPY requirements.txt .
# Hachages vérifiés : un fichier modifié ou substitué sur PyPI fait échouer la construction.
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY app ./app

ARG VERSION=""
USER contexte
ENV DATA_DIR=/data PYTHONUNBUFFERED=1 TZ=Europe/Paris APP_VERSION=$VERSION
VOLUME /data
