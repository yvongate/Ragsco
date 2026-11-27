# Image du backend : production (Render) ET développement (docker-compose.yml, qui ajoute `--reload`, les volumes et pytest).
FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /code
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# pytest sert aux tests locaux seulement : absent de l'image de production (AVEC_TESTS=1 le conserve ; fixé par docker-compose.yml).
ARG AVEC_TESTS=0
RUN if [ "$AVEC_TESTS" != "1" ]; then pip uninstall -y pytest; fi
COPY . .
# Utilisateur sans privilège : le code n'a rien à écrire (ni octets compilés, ni fichiers locaux ; Storage et Postgres sont distants).
RUN useradd --system --no-create-home --shell /usr/sbin/nologin --uid 10001 ragsco
USER ragsco
# Render fournit PORT (10000 par défaut) et exige l'écoute sur 0.0.0.0 ; 8000 hors de Render. Pas de journal d'accès (jamais d'adresse IP en clair),
# et `--no-proxy-headers` : l'adresse du client est lue par l'application elle-même (PROXY_RANG_IP, X-Forwarded-For), jamais réécrite par uvicorn.
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --no-proxy-headers"]
