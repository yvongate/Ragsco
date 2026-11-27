"""Vision au moment de la réponse (2026-11-22) : choix et chargement des images des pages retenues.

Seules les pages dont le passage `visuel` est retenu ont une image, sauf si un passage de la page a été écarté dans la requête
(`exclues`). Le lecteur câblé par `main` (`documents.service.lire_image_pour_reponse`) fait UNE requête par image pour refuser
une page portant un passage en quarantaine ou d'un Document non actif. L'image porte le numéro `[n]` de ce passage, pour que citations et
sources restent inchangées. Le chargement est en meilleur effort : image absente, illisible, trop lente ou lecteur en panne,
on continue sans elle ; jamais de panne ni de retrait à cause d'une image. Aucun octet ni chemin n'est journalisé.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from collections.abc import Set as AbstractSet

from app.ports.llm_client import ImagePage
from app.ports.retriever import PassageTrouve

journal = logging.getLogger("app.chat")

# Lecteur d'image : (document, page) -> octets bruts (peut lever). Câblé par `main` sur le port `FileStorage`.
LecteurImage = Callable[[uuid.UUID, int], Awaitable[bytes]]

DELAI_IMAGES_SECONDES = 3.0  # délai GLOBAL du chargement (en parallèle) : au-delà, la réponse part sans images


def est_webp(contenu: bytes) -> bool:
    return len(contenu) >= 12 and contenu[:4] == b"RIFF" and contenu[8:12] == b"WEBP"


def choisir_pages(
    passages: Sequence[PassageTrouve],
    maximum: int,
    exclues: AbstractSet[tuple[uuid.UUID, int]] = frozenset(),
) -> list[tuple[int, uuid.UUID, int]]:
    """`(numéro du passage, document, page)` des passages `visuel` retenus, dans l'ordre des passages, une seule fois par page,
    `maximum` au plus (0 : aucune). `exclues` : pages `(document, page)` dont un passage a été écarté dans cette requête
    (instruction déguisée, story 5.9) : l'image montrerait ce texte, elle n'est jamais jointe."""
    choisies: list[tuple[int, uuid.UUID, int]] = []
    vues: set[tuple[uuid.UUID, int]] = set()
    for numero, passage in enumerate(passages, start=1):
        if len(choisies) >= maximum:
            break
        cle = (passage.document_id, passage.page)
        if passage.modalite != "visuel" or cle in vues or cle in exclues:
            continue
        vues.add(cle)
        choisies.append((numero, passage.document_id, passage.page))
    return choisies


async def charger_images(
    lecteur: LecteurImage | None,
    pages: Sequence[tuple[int, uuid.UUID, int]],
    delai: float = DELAI_IMAGES_SECONDES,
) -> list[ImagePage]:
    """Images WebP des `pages`, chargées en parallèle sous un délai global ; celles qui échouent sont ignorées."""
    if lecteur is None or not pages:
        return []

    async def une(numero: int, document_id: uuid.UUID, page: int) -> ImagePage | None:
        try:
            contenu = await lecteur(document_id, page)
        except Exception as exc:  # absente, refusée, réseau : on continue sans elle
            journal.warning("Image de page ignorée pour la réponse : %s", type(exc).__name__)
            return None
        if not est_webp(contenu):
            journal.warning("Image de page ignorée pour la réponse : contenu non WebP")
            return None
        return ImagePage(numero, contenu)

    taches = [asyncio.ensure_future(une(*p)) for p in pages]
    try:
        termines, en_retard = await asyncio.wait(taches, timeout=delai)
    finally:
        # Délai dépassé OU appelant annulé (client déconnecté) : aucune lecture ne survit à la question.
        restantes = [t for t in taches if not t.done()]
        for tache in restantes:
            tache.cancel()
        if restantes:
            await asyncio.gather(*restantes, return_exceptions=True)
    if en_retard:
        journal.warning("Images de pages en retard ignorées : %s", len(en_retard))
    resultats = {id(t): t.result() for t in termines if not t.cancelled() and t.exception() is None}
    return [image for t in taches if (image := resultats.get(id(t))) is not None]
