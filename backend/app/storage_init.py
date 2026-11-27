"""Initialisation explicite du bucket privé : `python -m app.storage_init`.

Crée le bucket privé `documents` de façon idempotente (aucune création au démarrage de l'application,
jamais lancé par les tests). Un bucket existant public est repassé en privé. La clé de service n'est
jamais affichée.
"""

import sys

import httpx

from app.core.config import charger_configuration

DELAI_SECONDES = 10.0
# Limite de taille de fichier posée à la création du bucket (story 8.5) : 25 Mo, comme TAILLE_MAX_FICHIER_OCTETS ; un bucket déjà créé à la main
# garde son réglage (la commande `python -m app.exploitation stockage` le contrôle).
LIMITE_TAILLE_BUCKET_OCTETS = 25 * 1024 * 1024


def _bucket_absent(reponse: httpx.Response) -> bool:
    """404, ou 400 « bucket not found » (Storage répond de l'une ou l'autre façon)."""
    if reponse.status_code == 404:
        return True
    return reponse.status_code == 400 and "not found" in reponse.text.lower()


def initialiser_bucket(
    supabase_url: str,
    cle_service: str,
    bucket: str,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Renvoie « cree », « existant » ou « rendu_prive » ; lève RuntimeError en cas d'échec."""
    base = f"{supabase_url.rstrip('/')}/storage/v1/bucket"
    entetes = {"Authorization": f"Bearer {cle_service}", "apikey": cle_service}
    with httpx.Client(timeout=DELAI_SECONDES, transport=transport) as http:
        try:
            lecture = http.get(f"{base}/{bucket}", headers=entetes)
            if lecture.status_code == 200:
                try:
                    public = lecture.json().get("public")
                except (ValueError, AttributeError):
                    raise RuntimeError("Réponse de Storage illisible (JSON attendu)") from None
                if public is not True:
                    return "existant"
                maj = http.put(
                    f"{base}/{bucket}", headers=entetes, json={"public": False}
                )
                if maj.status_code != 200:
                    raise RuntimeError(f"Mise à jour du bucket refusée (statut {maj.status_code})")
                return "rendu_prive"
            elif not _bucket_absent(lecture):
                raise RuntimeError(f"Lecture du bucket refusée (statut {lecture.status_code})")
            creation = http.post(
                base, headers=entetes,
                json={"id": bucket, "name": bucket, "public": False, "file_size_limit": LIMITE_TAILLE_BUCKET_OCTETS},
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Storage injoignable ({type(exc).__name__})") from None
        if creation.status_code in (200, 201):
            return "cree"
        raise RuntimeError(f"Création du bucket refusée (statut {creation.status_code})")


def main() -> int:
    settings = charger_configuration()
    try:
        etat = initialiser_bucket(
            settings.supabase_url, settings.supabase_service_key, settings.bucket_documents
        )
    except RuntimeError as exc:
        print(f"Échec de l'initialisation du stockage : {exc}", file=sys.stderr)
        return 1
    messages = {
        "cree": "Bucket privé créé : {}",
        "existant": "Bucket privé déjà présent : {}",
        "rendu_prive": "Bucket existant repassé en privé : {}",
    }
    print(messages[etat].format(settings.bucket_documents))
    return 0


if __name__ == "__main__":
    sys.exit(main())
