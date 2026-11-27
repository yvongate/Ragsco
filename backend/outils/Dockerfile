# Image des OUTILS DU POSTE DU PORTEUR (stories 8.9 et 8.10) : `python -m app.exploitation sauvegarde|restauration|verifier-restauration`.
# Ce n'est PAS l'image de production (Render) : elle ajoute les clients `pg_dump`/`pg_restore` 17, `age` (chiffrement) et `rclone` (stockage d'objets).
# Construction (depuis la racine du dépôt) :  docker build -f backend/outils/Dockerfile -t ragsco-outils backend
# Utilisation : scripts/outils-sauvegarde.ps1 (voir docs/exploitation/sauvegarde.md). Aucun secret n'est copié dans l'image : tout vient de variables d'environnement
# et de volumes montés au lancement.
FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Debian 13 fournit postgresql-client-17 (compatible avec les serveurs 15 à 17), age et rclone. `pg_dump` doit être de version >= celle du serveur (la commande le vérifie).
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-17 age rclone ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /code
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip uninstall -y pytest
COPY . .
ENTRYPOINT ["python", "-m", "app.exploitation"]
