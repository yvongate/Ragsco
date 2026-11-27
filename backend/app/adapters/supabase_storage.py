"""Adaptateur Supabase Storage du port `FileStorage` (API REST par httpx, bucket privé).

Dépôt : `POST {SUPABASE_URL}/storage/v1/object/{bucket}/{chemin}` sans écrasement (`x-upsert: false`), sauf
pour les images de pages (`ecraser=True`, `x-upsert: true`). Liste : `POST …/object/list/{bucket}` (un préfixe, paginée par `offset`).
Lecture : `GET {SUPABASE_URL}/storage/v1/object/authenticated/{bucket}/{chemin}` (bucket privé), lue en flux
et bornée à `taille_max` octets. Suppression : `DELETE` du même chemin ; un objet absent (404) n'est pas une erreur.
Délai de 10 s par opération. La clé de service n'est envoyée que dans les en-têtes : ni l'URL, ni la
clé, ni la trace d'une exception ne sont jamais journalisées ni renvoyées.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import BinaryIO
from urllib.parse import quote

import httpx

from app.ports.file_storage import ErreurStockage, ObjetIntrouvable, StockageIndisponible

journal = logging.getLogger("app.stockage")

DELAI_SECONDES = 10.0
LIMITES = httpx.Limits(max_connections=20, max_keepalive_connections=10)
TAILLE_BLOC = 64 * 1024
MIO = 1024 * 1024
LISTE_LIMITE = 1000
LISTE_MAX_TOTAL = 100_000  # garde-fou contre une pagination qui ne se termine pas


async def _blocs(contenu: BinaryIO, taille: int) -> AsyncIterator[bytes]:
    restant = taille
    while restant > 0:
        bloc = contenu.read(min(TAILLE_BLOC, restant))
        if not bloc:
            break
        restant -= len(bloc)
        yield bloc


class SupabaseFileStorage:
    """Client httpx partagé (connexions réutilisées) : à fermer avec `fermer()` à l'arrêt."""

    def __init__(
        self,
        supabase_url: str,
        cle_service: str,
        bucket: str = "documents",
        delai: float = DELAI_SECONDES,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = f"{supabase_url.rstrip('/')}/storage/v1/object/{quote(bucket, safe='')}"
        self._base_lecture = (
            f"{supabase_url.rstrip('/')}/storage/v1/object/authenticated/{quote(bucket, safe='')}"
        )
        self._base_liste = f"{supabase_url.rstrip('/')}/storage/v1/object/list/{quote(bucket, safe='')}"
        self._cle = cle_service
        self._delai = delai
        self._http = httpx.AsyncClient(timeout=delai, limits=LIMITES, transport=transport)

    async def fermer(self) -> None:
        await self._http.aclose()

    def delai_depot(self, taille: int) -> float:
        """Délai total d'un dépôt : délai de base + 1 s par Mo annoncé (un PDF de 25 Mo sur lien lent
        doit pouvoir aboutir). Le délai de connexion reste celui de base."""
        return self._delai + taille / MIO

    def _url(self, chemin: str) -> str:
        return f"{self._base}/{quote(chemin.lstrip('/'), safe='/')}"

    def _entetes(self, **plus: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._cle}", "apikey": self._cle, **plus}

    async def deposer(
        self, chemin: str, contenu: BinaryIO, taille: int, type_mime: str, ecraser: bool = False
    ) -> None:
        entetes = self._entetes(
            **{
                "Content-Type": type_mime,
                "Content-Length": str(taille),
                "x-upsert": "true" if ecraser else "false",
            }
        )
        try:
            total = self.delai_depot(taille)
            reponse = await asyncio.wait_for(
                self._http.post(
                    self._url(chemin),
                    headers=entetes,
                    content=_blocs(contenu, taille),
                    timeout=httpx.Timeout(total, connect=self._delai),
                ),
                timeout=total,
            )
        except Exception as exc:  # CancelledError n'est pas interceptée
            journal.warning("Dépôt Storage impossible : %s", type(exc).__name__)
            raise StockageIndisponible("Storage injoignable ou délai dépassé") from None
        if reponse.status_code not in (200, 201):
            journal.error("Dépôt Storage refusé : statut %s", reponse.status_code)
            raise ErreurStockage(f"Dépôt refusé (statut {reponse.status_code})")

    async def telecharger(self, chemin: str, taille_max: int) -> bytes:
        url = f"{self._base_lecture}/{quote(chemin.lstrip('/'), safe='/')}"
        # Délai total proportionnel à la taille maximale (1 s par Mo en plus du délai de base).
        total = self._delai + taille_max / MIO

        async def lire() -> bytes:
            async with self._http.stream(
                "GET", url, headers=self._entetes(), timeout=httpx.Timeout(total, connect=self._delai)
            ) as reponse:
                if reponse.status_code == 404:
                    raise ObjetIntrouvable("Objet absent")
                if reponse.status_code == 400:
                    # Supabase répond parfois 400 « Object not found » pour un objet absent : on lit le
                    # corps ; tout autre 400 est une erreur de stockage, pas une absence.
                    corps = (await reponse.aread())[:2048].decode("utf-8", "replace").lower()
                    if "not found" in corps or "not_found" in corps:
                        raise ObjetIntrouvable("Objet absent")
                if reponse.status_code == 429 or reponse.status_code >= 500:
                    journal.warning("Lecture Storage indisponible : statut %s", reponse.status_code)
                    raise StockageIndisponible(f"Storage indisponible (statut {reponse.status_code})")
                if reponse.status_code != 200:
                    journal.error("Lecture Storage refusée : statut %s", reponse.status_code)
                    raise ErreurStockage(f"Lecture refusée (statut {reponse.status_code})")
                blocs: list[bytes] = []
                lus = 0
                async for bloc in reponse.aiter_bytes(TAILLE_BLOC):
                    lus += len(bloc)
                    if lus > taille_max:
                        raise ErreurStockage("Objet plus gros que la taille maximale attendue")
                    blocs.append(bloc)
                return b"".join(blocs)

        try:
            return await asyncio.wait_for(lire(), timeout=total)
        except ErreurStockage:
            raise
        except Exception as exc:
            journal.warning("Lecture Storage impossible : %s", type(exc).__name__)
            raise StockageIndisponible("Storage injoignable ou délai dépassé") from None

    async def lister(self, prefixe: str) -> list[str]:
        """Objets directement sous `prefixe`, toutes pages confondues (1 000 par requête, `offset` croissant)."""
        prefixe = prefixe.strip("/")
        noms: list[str] = []
        offset = 0
        while True:
            corps = {"prefix": prefixe, "limit": LISTE_LIMITE, "offset": offset}
            try:
                reponse = await asyncio.wait_for(
                    self._http.post(self._base_liste, json=corps, headers=self._entetes()),
                    timeout=self._delai,
                )
            except Exception as exc:
                journal.warning("Liste Storage impossible : %s", type(exc).__name__)
                raise StockageIndisponible("Storage injoignable ou délai dépassé") from None
            if reponse.status_code == 429 or reponse.status_code >= 500:
                raise StockageIndisponible(f"Storage indisponible (statut {reponse.status_code})")
            if reponse.status_code != 200:
                journal.error("Liste Storage refusée : statut %s", reponse.status_code)
                raise ErreurStockage(f"Liste refusée (statut {reponse.status_code})")
            try:
                elements = reponse.json()
                # Un sous-dossier (ex. `pages`) revient avec `id: null` : ce n'est pas un objet. Le supprimer échoue
                # (`400 NoSuchKey`) et bloquait la purge d'un Document (2026-11-22). Seuls les objets sont rendus ; la
                # pagination compte toutes les entrées reçues.
                page = [element["name"] for element in elements if not ("id" in element and element["id"] is None)]
            except Exception:
                raise ErreurStockage("Réponse de liste illisible") from None
            noms.extend(page)
            if len(elements) < LISTE_LIMITE:
                break
            if len(noms) >= LISTE_MAX_TOTAL:
                # Jamais de liste tronquée : une purge croirait le préfixe vide.
                raise ErreurStockage("Liste trop longue : limite atteinte")
            offset += LISTE_LIMITE
        return [f"{prefixe}/{nom}" for nom in noms]

    async def supprimer(self, chemin: str) -> None:
        try:
            reponse = await asyncio.wait_for(
                self._http.delete(self._url(chemin), headers=self._entetes()),
                timeout=self._delai,
            )
        except Exception as exc:
            journal.warning("Suppression Storage impossible : %s", type(exc).__name__)
            raise StockageIndisponible("Storage injoignable ou délai dépassé") from None
        if reponse.status_code in (200, 204, 404):
            return
        if reponse.status_code == 400 and "NoSuchKey" in reponse.text:
            return  # Storage signale un objet absent par `400` + `NoSuchKey` : déjà supprimé, comme un 404
        journal.error("Suppression Storage refusée : statut %s", reponse.status_code)
        raise ErreurStockage(f"Suppression refusée (statut {reponse.status_code})")
