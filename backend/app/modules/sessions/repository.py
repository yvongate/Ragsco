"""Accès SQL du module sessions (seul écrivain de `sessions` et `messages`).

Chaque fonction exige l'identifiant du propriétaire et l'applique dans la même requête SQL
(`WHERE id = :id AND proprietaire_id = :proprietaire`) : une Session d'autrui est indiscernable d'une Session inconnue.
"""

import datetime
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from psycopg import AsyncConnection

from app.ports.pipeline_reponse import SourceProduite, SourceWebProduite


async def creer_session(connexion: AsyncConnection, proprietaire_id: uuid.UUID) -> dict:
    curseur = await connexion.execute(
        "INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id, titre, cree_le",
        (proprietaire_id,),
    )
    return await curseur.fetchone()


async def toucher_session(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID, titre: str
) -> bool:
    """Pose le titre s'il manque et met `maj_le` à jour ; faux si la Session n'est pas celle de l'appelant."""
    curseur = await connexion.execute(
        "UPDATE sessions SET titre = COALESCE(titre, %s), maj_le = now() "
        "WHERE id = %s AND proprietaire_id = %s",
        (titre, session_id, proprietaire_id),
    )
    return curseur.rowcount == 1


SQL_INSERER_QUESTION = (
    "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
    "SELECT id, 'utilisateur', %s, 'ok', %s FROM sessions WHERE id = %s AND proprietaire_id = %s "
    "ON CONFLICT (session_id, client_message_id) WHERE client_message_id IS NOT NULL DO NOTHING "
    "RETURNING id"
)
SQL_INSERER_ENONCE = (  # story 9.4 : même requête, avec la colonne de la migration 0028
    "INSERT INTO messages (session_id, role, contenu, statut, client_message_id, est_enonce) "
    "SELECT id, 'utilisateur', %s, 'ok', %s, true FROM sessions WHERE id = %s AND proprietaire_id = %s "
    "ON CONFLICT (session_id, client_message_id) WHERE client_message_id IS NOT NULL DO NOTHING "
    "RETURNING id"
)
SQL_INSERER_QUIZ = (  # story 9.6 : même requête, avec la colonne de la migration 0029
    "INSERT INTO messages (session_id, role, contenu, statut, client_message_id, est_quiz) "
    "SELECT id, 'utilisateur', %s, 'ok', %s, true FROM sessions WHERE id = %s AND proprietaire_id = %s "
    "ON CONFLICT (session_id, client_message_id) WHERE client_message_id IS NOT NULL DO NOTHING "
    "RETURNING id"
)


async def inserer_message_utilisateur(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    client_message_id: uuid.UUID,
    contenu: str,
    est_enonce: bool = False,
    est_quiz: bool = False,
) -> uuid.UUID | None:
    """Question `ok` ; None si ce `client_message_id` existe déjà dans la Session (aucune ligne créée). `est_enonce` (story
    9.4, interrupteur actif seulement) : la colonne de la migration 0028 n'est nommée que lorsqu'il est vrai. `est_quiz` (story
    9.6) : même règle pour la colonne de la migration 0029 ; un message n'est jamais à la fois un énoncé et une demande de quiz."""
    requete = SQL_INSERER_ENONCE if est_enonce else SQL_INSERER_QUESTION
    curseur = await connexion.execute(
        SQL_INSERER_QUIZ if est_quiz else requete,
        (contenu, client_message_id, session_id, proprietaire_id),
    )
    ligne = await curseur.fetchone()
    return ligne["id"] if ligne else None


async def inserer_message_assistant(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    message_utilisateur_id: uuid.UUID,
) -> uuid.UUID | None:
    """Réponse `en_generation` liée à sa question ; None si la question n'est pas dans une Session de l'appelant."""
    curseur = await connexion.execute(
        "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
        "SELECT m.session_id, 'assistant', 'en_generation', m.id FROM messages m "
        "JOIN sessions s ON s.id = m.session_id "
        "WHERE m.id = %s AND m.session_id = %s AND m.role = 'utilisateur' AND s.proprietaire_id = %s "
        "RETURNING id",
        (message_utilisateur_id, session_id, proprietaire_id),
    )
    ligne = await curseur.fetchone()
    return ligne["id"] if ligne else None


@dataclass(frozen=True)
class Finalisation:
    """Résultat d'une finalisation : `ecrit` (la Réponse était `en_generation` et du propriétaire) et `premiere_reponse_ok` (story 6.1).
    Vrai dans un test de vérité si et seulement si `ecrit`."""

    ecrit: bool
    premiere_reponse_ok: bool = False

    def __bool__(self) -> bool:
        return self.ecrit


async def finaliser_message_assistant(
    connexion: AsyncConnection,
    message_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    statut: str,
    contenu: str,
    decision: str | None = None,
    issue: str | None = None,
    web_non_consulte: bool = False,
    motif_retrait: str | None = None,
    sujet_sensible: bool = False,
) -> Finalisation:
    """`UPDATE … WHERE statut = 'en_generation'` (jamais d'upsert) ; faux si déjà finalisé ou d'autrui. `decision` et
    `issue` (story 3.7), `web_non_consulte` (story 3.11), `motif_retrait` (story 5.6, migration 0022 ; nul sauf pour le
    statut `retiree`) et `sujet_sensible` (story 5.5, migration 0023 ; vrai seulement pour le statut `ok`) s'écrivent avec le
    texte et le statut, dans la même requête.

    Story 6.1 : le résultat porte aussi `premiere_reponse_ok` (statut `ok` écrit ET aucune autre Réponse `ok` n'existe pour le même
    message utilisateur, masquée ou non : une régénération ou un renvoi ultérieur ne compte donc jamais), calculé dans la même
    transaction, après l'UPDATE qui verrouille la ligne de la Session (deux finalisations d'une même question s'exécutent l'une
    après l'autre)."""
    # Story 4.1 : `maj_le` de la Session est mis à jour dans la même instruction (la Réponse finalisée remonte la Session).
    curseur = await connexion.execute(
        "WITH finalise AS ("
        "UPDATE messages m SET statut = %s, contenu = %s, decision = %s, issue = %s, web_non_consulte = %s, "
        "motif_retrait = %s, sujet_sensible = %s FROM sessions s "
        "WHERE m.id = %s AND m.role = 'assistant' AND m.statut = 'en_generation' "
        "AND s.id = m.session_id AND s.proprietaire_id = %s RETURNING m.session_id) "
        "UPDATE sessions SET maj_le = now() WHERE id IN (SELECT session_id FROM finalise) AND proprietaire_id = %s",
        (statut, contenu, decision, issue, web_non_consulte, motif_retrait, sujet_sensible, message_id, proprietaire_id, proprietaire_id),
    )
    if curseur.rowcount != 1:
        return Finalisation(False, False)
    if statut != "ok":
        return Finalisation(True, False)
    suite = await connexion.execute(
        "SELECT NOT EXISTS (SELECT 1 FROM messages n JOIN sessions s ON s.id = n.session_id "
        "JOIN messages o ON o.message_utilisateur_id = n.message_utilisateur_id "
        "AND o.id <> n.id AND o.role = 'assistant' AND o.statut = 'ok' "
        "WHERE n.id = %s AND s.proprietaire_id = %s) AS premiere",
        (message_id, proprietaire_id),
    )
    return Finalisation(True, bool((await suite.fetchone())["premiere"]))


async def session_a_une_question(connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID) -> bool:
    """La Session contient-elle déjà un message `utilisateur` ? (story 6.1 : `session_creee` ne compte que la Session qui reçoit sa
    première question ; à appeler Session verrouillée, avant l'insertion de la question.)"""
    curseur = await connexion.execute(
        "SELECT EXISTS (SELECT 1 FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE m.session_id = %s AND s.proprietaire_id = %s AND m.role = 'utilisateur') AS existe",
        (session_id, proprietaire_id),
    )
    return bool((await curseur.fetchone())["existe"])


SQL_LISTE_SESSIONS = (
    "SELECT s.id, s.titre, s.cree_le, s.maj_le FROM sessions s "
    "WHERE s.proprietaire_id = %(proprietaire)s "
    "AND (%(maj)s::timestamptz IS NULL OR (s.maj_le, s.id) < (%(maj)s::timestamptz, %(id)s::uuid)) "
    "AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id AND m.role = 'utilisateur') "
    "ORDER BY s.maj_le DESC, s.id DESC LIMIT %(limite)s"
)


async def lister_sessions(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    limite: int,
    apres: tuple[datetime.datetime, uuid.UUID] | None,
) -> list[dict]:
    """Sessions du propriétaire (filtre dans la requête, AR-19) ayant au moins une question, de la plus récente à la plus
    ancienne par `(maj_le, id)` décroissants ; pagination par clé `(maj_le, id) < apres` (index de la migration 0017).
    Renvoie jusqu'à `limite` lignes (l'appelant demande `limite + 1` pour savoir s'il y a une suite)."""
    curseur = await connexion.execute(
        SQL_LISTE_SESSIONS,
        {
            "proprietaire": proprietaire_id,
            "maj": apres[0] if apres else None,
            "id": apres[1] if apres else None,
            "limite": limite,
        },
    )
    return await curseur.fetchall()


# Story 4.6 : recherche plein texte (titre et contenu) et sous-chaîne (titre), TOUJOURS bornée au propriétaire dans la même
# requête (table `sessions` ET jointure sur `messages`, jamais de filtrage après coup). Les index GIN de la migration 0019
# couvrent le plein texte ; `%(motif)s` est le motif LIKE déjà échappé (`%`, `_`, `\`).
SQL_RECHERCHE_SESSIONS = (
    "WITH candidates AS ("
    "SELECT s.id FROM sessions s WHERE s.proprietaire_id = %(proprietaire)s "
    "AND to_tsvector('french', unaccent_immuable(coalesce(s.titre, ''))) @@ websearch_to_tsquery('french', unaccent_immuable(%(q)s)) "
    "UNION "
    "SELECT s.id FROM sessions s WHERE s.proprietaire_id = %(proprietaire)s "
    "AND lower(unaccent_immuable(coalesce(s.titre, ''))) LIKE lower(unaccent_immuable(%(motif)s)) ESCAPE '\\' "
    "UNION "
    "SELECT m.session_id FROM messages m JOIN sessions s ON s.id = m.session_id "
    "WHERE s.proprietaire_id = %(proprietaire)s AND m.role IN ('utilisateur', 'assistant') AND m.statut = 'ok' "
    "AND NOT m.masquee AND to_tsvector('french', unaccent_immuable(m.contenu)) @@ websearch_to_tsquery('french', unaccent_immuable(%(q)s))"
    ") "
    "SELECT s.id, s.titre, s.cree_le, s.maj_le FROM sessions s "
    "WHERE s.proprietaire_id = %(proprietaire)s "
    "AND s.id IN (SELECT id FROM candidates) "
    "AND (%(maj)s::timestamptz IS NULL OR (s.maj_le, s.id) < (%(maj)s::timestamptz, %(id)s::uuid)) "
    "AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id AND m.role = 'utilisateur') "
    "ORDER BY s.maj_le DESC, s.id DESC LIMIT %(limite)s"
)


async def rechercher_sessions(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    texte: str,
    motif: str,
    limite: int,
    apres: tuple[datetime.datetime, uuid.UUID] | None,
) -> list[dict]:
    """Sessions du propriétaire dont le titre ou un message `ok` non masqué correspond (même tri et même clé de pagination
    que `lister_sessions`). `texte` et `motif` ne sont jamais journalisés."""
    # Garde-fou de coût (transaction de la requête seulement) : une recherche qui dépasse 5 s est annulée (503 habituel).
    await connexion.execute("SET LOCAL statement_timeout = 5000")
    curseur = await connexion.execute(
        SQL_RECHERCHE_SESSIONS,
        {
            "q": texte,
            "motif": motif,
            "proprietaire": proprietaire_id,
            "maj": apres[0] if apres else None,
            "id": apres[1] if apres else None,
            "limite": limite,
        },
    )
    return await curseur.fetchall()


SQL_RENOMMER_SESSION = (
    "WITH maj AS (UPDATE sessions SET titre = %(titre)s WHERE id = %(id)s AND proprietaire_id = %(proprietaire)s "
    "AND titre IS DISTINCT FROM %(titre)s RETURNING id, titre, cree_le, maj_le) "
    "SELECT id, titre, cree_le, maj_le FROM maj "
    "UNION ALL "
    "SELECT id, titre, cree_le, maj_le FROM sessions WHERE id = %(id)s AND proprietaire_id = %(proprietaire)s "
    "AND NOT EXISTS (SELECT 1 FROM maj)"
)


async def renommer_session(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID, titre: str
) -> dict | None:
    """Story 4.5 : pose le titre de la Session du propriétaire SANS toucher `maj_le` ; aucune écriture si le titre est déjà
    celui-ci. `None` si la Session n'est pas celle de l'appelant (404 côté service)."""
    curseur = await connexion.execute(
        SQL_RENOMMER_SESSION, {"titre": titre, "id": session_id, "proprietaire": proprietaire_id}
    )
    ligne = await curseur.fetchone()
    if ligne is not None and ligne["titre"] != titre:
        # Renommage concurrent vers le même titre : l'UPDATE a attendu l'autre transaction, puis n'a rien écrit ; la relecture de
        # la même instruction est celle d'avant l'attente. Une nouvelle requête renvoie la valeur réelle.
        curseur = await connexion.execute(
            "SELECT id, titre, cree_le, maj_le FROM sessions WHERE id = %s AND proprietaire_id = %s",
            (session_id, proprietaire_id),
        )
        ligne = await curseur.fetchone()
    return ligne


async def supprimer_session(connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID) -> bool:
    """Story 4.7 : `DELETE FROM sessions WHERE id AND proprietaire_id` ; vrai si la ligne existait pour cet appelant. Les
    messages (tous statuts), les Sources citées et le résumé (colonnes de la ligne) disparaissent par les cascades ; les
    Extraits et images de page (propriétés des Documents) ne sont pas touchés."""
    curseur = await connexion.execute(
        "DELETE FROM sessions WHERE id = %s AND proprietaire_id = %s", (session_id, proprietaire_id)
    )
    return curseur.rowcount == 1


async def supprimer_sessions_du_proprietaire(connexion: AsyncConnection, proprietaire_id: uuid.UUID) -> int:
    """Story 4.8 : `DELETE FROM sessions WHERE proprietaire_id` (jamais sans ce filtre) ; renvoie le nombre de Sessions
    supprimées, sessions vides comprises. Une seule instruction : tout ou rien."""
    curseur = await connexion.execute("DELETE FROM sessions WHERE proprietaire_id = %s", (proprietaire_id,))
    return curseur.rowcount


def _sans_nul(texte: str) -> str:
    return texte.replace("\x00", "")  # Postgres refuse le caractère nul dans un `text` (nom_document, page_ou_section, titre)


async def inserer_sources(
    connexion: AsyncConnection,
    message_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    sources: Sequence[SourceProduite],
) -> int:
    """Écrit les Sources de cours d'une réponse `ok` ou `retiree` (story 5.6 : conservées, jamais renvoyées) DÉJÀ finalisée par la même transaction ; renvoie le nombre de lignes
    créées. Le message doit être une réponse `ok` d'une Session du propriétaire (jointure dans l'INSERT), sinon aucune
    ligne n'est créée. Le texte de l'Extrait n'est jamais écrit : seulement son intervalle."""
    ecrites = 0
    for source in sources:
        curseur = await connexion.execute(
            "INSERT INTO sources_citees (message_id, ordre, type, nom_document, page_ou_section, passage_id, "
            "document_id, extrait_debut, extrait_fin) "
            # Course avec la suppression d'un Document (story 3.14) : si le Document n'est plus `actif` (transaction 1 passée,
            # passages peut-être déjà purgés par la transaction 2), la Source est écrite SANS référence (déjà « document
            # supprimé ») au lieu de violer la clé étrangère du passage ; nom et page restent figés.
            "SELECT m.id, %s, %s, %s, %s, CASE WHEN d.id IS NOT NULL THEN %s::uuid END, d.id, %s, %s "
            "FROM messages m JOIN sessions s ON s.id = m.session_id "
            "LEFT JOIN documents d ON d.id = %s::uuid AND d.etat = 'actif' "
            "WHERE m.id = %s AND m.role = 'assistant' AND m.statut IN ('ok', 'retiree') AND s.proprietaire_id = %s",
            (
                source.ordre,
                source.type,
                _sans_nul(source.nom_document),
                _sans_nul(source.page_ou_section),
                source.passage_id,
                source.extrait_debut,
                source.extrait_fin,
                source.document_id,
                message_id,
                proprietaire_id,
            ),
        )
        ecrites += curseur.rowcount
    return ecrites


async def inserer_sources_web(
    connexion: AsyncConnection,
    message_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    sources: Sequence[SourceWebProduite],
) -> int:
    """Écrit les Sources web d'une réponse `ok` DÉJÀ finalisée par la même transaction (story 3.11) ; renvoie le nombre de
    lignes créées. Mêmes garanties que `inserer_sources` (jointure propriétaire, message `ok`). Titre, URL, domaine et
    extrait sont les valeurs figées du service de recherche ; `passage_id` et `document_id` restent NULL."""
    ecrites = 0
    for source in sources:
        curseur = await connexion.execute(
            "INSERT INTO sources_citees (message_id, ordre, type, titre, url, domaine, extrait_web, extrait_web_partiel) "
            "SELECT m.id, %s, 'web', %s, %s, %s, %s, %s FROM messages m JOIN sessions s ON s.id = m.session_id "
            "WHERE m.id = %s AND m.role = 'assistant' AND m.statut IN ('ok', 'retiree') AND s.proprietaire_id = %s",
            (
                source.ordre,
                _sans_nul(source.titre),
                _sans_nul(source.url),
                _sans_nul(source.domaine),
                _sans_nul(source.extrait_web),
                source.extrait_web_partiel,
                message_id,
                proprietaire_id,
            ),
        )
        ecrites += curseur.rowcount
    return ecrites


async def purger_citations_document(connexion: AsyncConnection, document_id: uuid.UUID) -> int:
    """Story 3.14 : met `passage_id` et `document_id` à NULL sur TOUTES les citations du Document (messages `retiree` ou
    masqués compris), en conservant la ligne, `ordre`, `nom_document` et `page_ou_section`. Idempotente ; renvoie le nombre
    de lignes modifiées. Aucune ligne n'est supprimée et aucun autre module n'écrit `sources_citees`."""
    curseur = await connexion.execute(
        "UPDATE sources_citees SET passage_id = NULL, document_id = NULL WHERE document_id = %s", (document_id,)
    )
    return curseur.rowcount


async def lister_sources(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    message_id: uuid.UUID | None = None,
) -> list[dict]:
    """Sources des réponses `ok` de la Session du propriétaire, par message puis `ordre` (tous les messages de la
    Session, ou un seul). LA SEULE lecture de `sources_citees` : jointure `messages` -> `sessions` sur `proprietaire_id`
    dans la requête ; une source d'autrui n'est jamais renvoyée. Les messages `retiree` (et tout statut autre que `ok`)
    n'ont aucune Source lisible : elles restent en base, masquées."""
    curseur = await connexion.execute(
        "SELECT sc.id, sc.message_id, sc.ordre, sc.type, sc.nom_document, sc.page_ou_section, sc.passage_id, "
        "sc.document_id, sc.extrait_debut, sc.extrait_fin, sc.titre, sc.url, sc.domaine, sc.extrait_web, sc.extrait_web_partiel "
        "FROM sources_citees sc JOIN messages m ON m.id = sc.message_id "
        "JOIN sessions s ON s.id = m.session_id "
        "WHERE s.id = %s AND s.proprietaire_id = %s AND m.role = 'assistant' AND m.statut = 'ok' AND NOT m.masquee "
        "AND (%s::uuid IS NULL OR m.id = %s::uuid) "
        "ORDER BY m.cree_le, m.id, sc.ordre",
        (session_id, proprietaire_id, message_id, message_id),
    )
    return await curseur.fetchall()


async def source_pour_image(
    connexion: AsyncConnection, session_id: uuid.UUID, source_id: uuid.UUID, proprietaire_id: uuid.UUID
) -> dict | None:
    """Document et page d'une Source dont l'image peut être servie (story 3.10), en UNE requête filtrée par propriétaire.

    La Source doit appartenir à une réponse `ok` de CETTE Session de l'appelant, porter un `document_id` et une
    `page_ou_section` et pointer un Document `actif` dont l'indexation est `termine` (lecture seule de `documents`, jamais d'écriture). `None` pour toute
    autre situation (Session d'autrui ou inconnue, Source d'une autre Session, message `retiree`, Document supprimé ou en
    suppression) : les causes ne sont pas distinguées. Le numéro de page vient de cette ligne, jamais de la requête."""
    curseur = await connexion.execute(
        "SELECT sc.document_id, sc.page_ou_section, d.nb_pages FROM sources_citees sc "
        "JOIN messages m ON m.id = sc.message_id JOIN sessions s ON s.id = m.session_id "
        "JOIN documents d ON d.id = sc.document_id "
        "JOIN indexation i ON i.document_id = d.id AND i.statut = 'termine' "
        "WHERE sc.id = %s AND s.id = %s AND s.proprietaire_id = %s AND m.role = 'assistant' AND m.statut = 'ok' "
        "AND NOT m.masquee AND sc.type <> 'web' AND sc.document_id IS NOT NULL AND sc.page_ou_section IS NOT NULL AND d.etat = 'actif'",
        (source_id, session_id, proprietaire_id),
    )
    return await curseur.fetchone()


async def statut_message_assistant(
    connexion: AsyncConnection, message_id: uuid.UUID, proprietaire_id: uuid.UUID
) -> str | None:
    """Statut du message assistant du propriétaire ; `None` s'il n'existe plus (Session supprimée) ou est d'autrui."""
    curseur = await connexion.execute(
        "SELECT m.statut FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE m.id = %s AND m.role = 'assistant' AND s.proprietaire_id = %s",
        (message_id, proprietaire_id),
    )
    ligne = await curseur.fetchone()
    return ligne["statut"] if ligne else None


async def reclasser_generations_orphelines(connexion: AsyncConnection, delai_secondes: float) -> tuple[int, list[dict]]:
    """Maintenance globale (seule fonction sans propriétaire) : `en_generation` -> `erreur` au-delà du délai (story 3.13 : même
    statut que le reclassement à 5 minutes d'une Session, une panne « Renvoyer » ; avant elle : `interrompue`). Renvoie le
    nombre de messages reclassés et la liste (toujours vide) des réponses masquées : un message `erreur` ne masque jamais
    l'ancienne réponse, qui reste visible (règle de la story 3.12)."""
    curseur = await connexion.execute(
        "UPDATE messages SET statut = 'erreur' WHERE role = 'assistant' AND statut = 'en_generation' "
        "AND cree_le < now() - make_interval(secs => %s)",
        (delai_secondes,),
    )
    return curseur.rowcount, []


async def reclasser_generations_expirees(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID, delai_secondes: float
) -> int:
    """Story 3.13 : passe en `erreur` les réponses `en_generation` de CETTE Session du propriétaire créées il y a plus de
    `delai_secondes` (5 minutes) : `UPDATE … WHERE statut = 'en_generation' AND cree_le < seuil`, conditionné à la Session de
    l'appelant par la jointure (une Session supprimée ou d'autrui : zéro ligne, jamais d'insertion). Limite exacte : un message
    plus jeune que le seuil reste inchangé. Renvoie le nombre de lignes reclassées."""
    curseur = await connexion.execute(
        "UPDATE messages m SET statut = 'erreur' FROM sessions s "
        "WHERE s.id = %s AND s.proprietaire_id = %s AND m.session_id = s.id AND m.role = 'assistant' "
        "AND m.statut = 'en_generation' AND m.cree_le < clock_timestamp() - make_interval(secs => %s)",
        (session_id, proprietaire_id, delai_secondes),
    )
    return curseur.rowcount


async def compter_generations_en_cours(connexion: AsyncConnection, proprietaire_id: uuid.UUID, delai_secondes: float) -> int:
    """Story 5.2 : nombre de réponses `en_generation` du propriétaire (toutes ses Sessions) créées il y a MOINS de
    `delai_secondes` (délai d'abandon de 5 minutes de l'epic 4) ; une réponse plus ancienne est abandonnée et ne compte pas.
    Lecture seule, bornée au propriétaire par la jointure."""
    curseur = await connexion.execute(
        "SELECT count(*) AS n FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE s.proprietaire_id = %s AND m.role = 'assistant' AND m.statut = 'en_generation' "
        "AND m.cree_le >= clock_timestamp() - make_interval(secs => %s)",
        (proprietaire_id, delai_secondes),
    )
    return (await curseur.fetchone())["n"]


async def verrouiller_flux_du_compte(connexion: AsyncConnection, proprietaire_id: uuid.UUID) -> None:
    """Verrou consultatif de transaction propre au compte : sérialise les créations de réponses `en_generation` d'un même
    propriétaire (toutes Sessions confondues) pour que le contrôle des flux simultanés soit atomique."""
    await connexion.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 5))", (str(proprietaire_id),))


async def verrouiller_session(connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID) -> bool:
    """Verrou de la ligne de la Session du propriétaire (requête séparée AVANT toute lecture dépendante : en READ COMMITTED un
    `FOR UPDATE` qui attend ne réévalue pas les sous-requêtes). Faux si la Session n'est pas celle de l'appelant."""
    curseur = await connexion.execute(
        "SELECT 1 FROM sessions WHERE id = %s AND proprietaire_id = %s FOR UPDATE", (session_id, proprietaire_id)
    )
    return await curseur.fetchone() is not None


async def session_du_proprietaire(connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID) -> bool:
    """La Session existe-t-elle encore et appartient-elle à l'appelant ? (vérification périodique du flux, story 3.13)."""
    curseur = await connexion.execute(
        "SELECT EXISTS (SELECT 1 FROM sessions WHERE id = %s AND proprietaire_id = %s) AS presente",
        (session_id, proprietaire_id),
    )
    return (await curseur.fetchone())["presente"]


async def envoi_existant(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID, client_message_id: uuid.UUID
) -> dict | None:
    """État d'un envoi par son `client_message_id` dans la Session du propriétaire (story 3.13), en UNE requête. `None` si la
    Session n'est pas celle de l'appelant ; sinon une ligne dont `question_id` est nul quand aucune question ne porte cet
    identifiant dans CETTE Session (l'unicité est par Session : un identifiant d'une autre Session n'est jamais vu).
    Champs : `question_id`, `contenu` (question), puis la réponse visible (non masquée) qui DÉCIDE de l'envoi : une réponse
    `en_generation` d'abord, sinon une réponse `ok` (elle gagne sur une régénération échouée), sinon la plus récente :
    `reponse_id`, `statut`, `reponse_contenu`, `decision`, `issue`, `web_non_consulte`, `sujet_sensible` (nuls sans réponse) ; `dernier` :
    aucun message de la Session n'est postérieur à cette réponse (ou à la question sans réponse). Une seule requête : le
    rejeu est construit sur cette même ligne."""
    curseur = await connexion.execute(
        "SELECT q.id AS question_id, q.contenu, a.id AS reponse_id, a.statut, a.contenu AS reponse_contenu, a.decision, "
        "a.issue, a.web_non_consulte, a.sujet_sensible, "
        "NOT EXISTS (SELECT 1 FROM messages x WHERE x.session_id = s.id AND x.cree_le > COALESCE(a.cree_le, q.cree_le)) AS dernier "
        "FROM sessions s "
        "LEFT JOIN messages q ON q.session_id = s.id AND q.role = 'utilisateur' AND q.client_message_id = %s "
        "LEFT JOIN LATERAL (SELECT r.id, r.statut, r.contenu, r.decision, r.issue, r.web_non_consulte, r.sujet_sensible, r.cree_le FROM messages r "
        "WHERE r.message_utilisateur_id = q.id AND r.role = 'assistant' AND NOT r.masquee "
        "ORDER BY (r.statut = 'en_generation') DESC, (r.statut = 'ok') DESC, r.cree_le DESC, r.id DESC LIMIT 1) a ON true "
        "WHERE s.id = %s AND s.proprietaire_id = %s",
        (client_message_id, session_id, proprietaire_id),
    )
    return await curseur.fetchone()


async def lister_messages(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID
) -> list[dict] | None:
    """Messages de la Session du propriétaire, chronologiques, sans réponse `en_generation` ni réponse `masquee`
    (remplacée par une régénération, story 3.12).

    `None` si la Session n'est pas celle de l'appelant (même résultat qu'une Session inconnue). Le propriétaire
    est appliqué dans la requête (jointure sur `sessions`) ; la lecture d'une Session vide donne une liste vide.
    """
    curseur = await connexion.execute(
        "SELECT s.id AS session_id, m.id, m.role, CASE WHEN m.statut = 'ok' THEN m.evaluation END AS evaluation, m.masquee, m.remplace_message_id, "
        "CASE WHEN m.statut = 'retiree' THEN '' ELSE m.contenu END AS contenu, m.statut, m.cree_le, "
        "CASE WHEN m.statut = 'retiree' THEN NULL ELSE m.decision END AS decision, "
        "CASE WHEN m.statut = 'retiree' THEN NULL ELSE m.issue END AS issue, "
        "CASE WHEN m.statut = 'retiree' THEN false ELSE m.web_non_consulte END AS web_non_consulte, "
        "CASE WHEN m.statut = 'retiree' THEN m.motif_retrait END AS motif_retrait, "
        "CASE WHEN m.statut = 'ok' THEN m.sujet_sensible ELSE false END AS sujet_sensible "
        "FROM sessions s LEFT JOIN messages m ON m.session_id = s.id AND m.statut <> 'en_generation' AND NOT m.masquee "
        "WHERE s.id = %s AND s.proprietaire_id = %s "
        "ORDER BY m.cree_le, (m.role = 'utilisateur') DESC, m.id",
        (session_id, proprietaire_id),
    )
    lignes = await curseur.fetchall()
    if not lignes:
        return None
    return [ligne for ligne in lignes if ligne["id"] is not None]


async def page_messages(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    limite: int,
    avant: tuple[datetime.datetime, int, uuid.UUID] | None = None,
) -> list[dict] | None:
    """Story 4.2 : au plus `limite` messages visibles (ni `en_generation` ni `masquee`) de la Session du propriétaire,
    du PLUS RÉCENT au plus ancien, strictement avant la clé `avant = (cree_le, rang, id)` quand elle est donnée
    (`rang` 0 pour une question, 1 pour une réponse : l'ordre est celui de `lister_messages`, question avant réponse à
    date égale). `None` si la Session n'est pas celle de l'appelant ; liste vide si elle n'a (plus) de message à lire.
    Le propriétaire est appliqué dans la même requête ; la borne `avant` est dans la condition de jointure pour qu'une
    Session de l'appelant sans message plus ancien ne soit jamais prise pour une Session inconnue."""
    curseur = await connexion.execute(
        "SELECT s.id AS session_id, m.id, m.role, CASE WHEN m.statut = 'ok' THEN m.evaluation END AS evaluation, m.masquee, m.remplace_message_id, "
        "CASE WHEN m.statut = 'retiree' THEN '' ELSE m.contenu END AS contenu, m.statut, m.cree_le, "
        "CASE WHEN m.statut = 'retiree' THEN NULL ELSE m.decision END AS decision, "
        "CASE WHEN m.statut = 'retiree' THEN NULL ELSE m.issue END AS issue, "
        "CASE WHEN m.statut = 'retiree' THEN false ELSE m.web_non_consulte END AS web_non_consulte, "
        "CASE WHEN m.statut = 'retiree' THEN m.motif_retrait END AS motif_retrait, "
        "CASE WHEN m.statut = 'ok' THEN m.sujet_sensible ELSE false END AS sujet_sensible "
        "FROM sessions s LEFT JOIN messages m ON m.session_id = s.id AND m.statut <> 'en_generation' AND NOT m.masquee "
        "AND (%(date)s::timestamptz IS NULL OR "
        "(m.cree_le, (m.role <> 'utilisateur')::int, m.id) < (%(date)s::timestamptz, %(rang)s::int, %(id)s::uuid)) "
        "WHERE s.id = %(session)s AND s.proprietaire_id = %(proprietaire)s "
        "ORDER BY m.cree_le DESC NULLS LAST, (m.role <> 'utilisateur')::int DESC, m.id DESC LIMIT %(limite)s",
        {
            "date": avant[0] if avant else None,
            "rang": avant[1] if avant else None,
            "id": avant[2] if avant else None,
            "session": session_id,
            "proprietaire": proprietaire_id,
            "limite": limite,
        },
    )
    lignes = await curseur.fetchall()
    if not lignes:
        return None
    return [ligne for ligne in lignes if ligne["id"] is not None]


async def derniers_messages_ok(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    limite: int,
    avant_message_id: uuid.UUID | None = None,
) -> list[dict] | None:
    """Les `limite` derniers messages de statut `ok` de la Session du propriétaire, en ordre chronologique.

    Le statut est filtré DANS la requête, avant la limite : les messages `retiree`, `interrompue`, `erreur` et
    `en_generation` ne comptent pas. `None` si la Session n'est pas celle de l'appelant (même résultat qu'une Session
    inconnue). Le propriétaire est appliqué par la jointure sur `sessions`, dans la même requête.

    Story 3.12 : une réponse `masquee` (remplacée par une régénération) ne compte jamais ; `avant_message_id` borne le
    contexte aux messages STRICTEMENT antérieurs à ce message de la même Session (la question régénérée : ni elle ni la
    réponse remplacée n'y figurent).
    """
    # Story 4.4 : le résumé de la Session est lu dans la MÊME instruction que les messages (un seul instantané : jamais lu à deux
    # moments). Il n'est rendu que s'il a une borne et, pour une régénération ou un renvoi (`avant_message_id`), que si cette
    # borne précède la question visée ; sinon `NULL`.
    curseur = await connexion.execute(
        "SELECT s.id AS session_id, d.role, d.contenu, "
        "CASE WHEN s.resume_jusqu_au_message_id IS NOT NULL AND (%s::uuid IS NULL OR "
        "(SELECT b.rang FROM messages b WHERE b.id = s.resume_jusqu_au_message_id) "
        "< (SELECT q.rang FROM messages q WHERE q.id = %s::uuid AND q.session_id = s.id)) THEN s.resume END AS resume "
        "FROM sessions s LEFT JOIN LATERAL ("
        "SELECT m.role, m.contenu, m.cree_le, m.id FROM messages m "
        "WHERE m.session_id = s.id AND m.statut = 'ok' AND m.contenu IS NOT NULL AND NOT m.masquee "
        "AND m.issue IS DISTINCT FROM 'AUCUNE_SOURCE_FIABLE' "
        "AND (%s::uuid IS NULL OR m.cree_le < (SELECT b.cree_le FROM messages b WHERE b.id = %s::uuid AND b.session_id = s.id)) "
        "ORDER BY m.cree_le DESC, (m.role = 'utilisateur') ASC, m.id DESC LIMIT %s"
        ") d ON true WHERE s.id = %s AND s.proprietaire_id = %s "
        "ORDER BY d.cree_le, (d.role = 'utilisateur') DESC, d.id",
        (avant_message_id, avant_message_id, avant_message_id, avant_message_id, limite, session_id, proprietaire_id),
    )
    lignes = await curseur.fetchall()
    if not lignes:
        return None
    resume = lignes[0]["resume"]
    return [{**ligne, "resume": resume} for ligne in lignes if ligne["role"] is not None]


async def derniers_enonces(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    jusqu_au_message_id: uuid.UUID | None = None,
) -> list[dict]:
    """Les deux derniers messages `est_enonce` (story 9.4, migration 0028) de la Session du propriétaire, du plus récent au plus
    ancien ; `jusqu_au_message_id` (question déjà écrite) : jusqu'à ce message INCLUS. Appelée seulement interrupteur actif."""
    curseur = await connexion.execute(
        "SELECT m.id, m.contenu FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE m.session_id = %s AND s.proprietaire_id = %s AND m.est_enonce "
        "AND (%s::uuid IS NULL OR m.rang <= (SELECT q.rang FROM messages q WHERE q.id = %s::uuid AND q.session_id = s.id)) "
        "ORDER BY m.rang DESC LIMIT 2",
        (session_id, proprietaire_id, jusqu_au_message_id, jusqu_au_message_id),
    )
    return await curseur.fetchall()


async def derniers_quiz(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    jusqu_au_message_id: uuid.UUID | None = None,
) -> list[dict]:
    """Les deux derniers messages `est_quiz` (story 9.6, migration 0029) de la Session du propriétaire, du plus récent au plus
    ancien, chacun avec `quiz` : le texte de sa Réponse `ok` non masquée tirée des cours (`NULL` sans elle : panne, retrait,
    arrêt, aveu ou phrase fixe, sans décision). `jusqu_au_message_id` (question déjà écrite) : jusqu'à ce message INCLUS.
    Appelée seulement voie du quiz active."""
    curseur = await connexion.execute(
        "SELECT m.id, ("
        "SELECT r.contenu FROM messages r WHERE r.session_id = m.session_id AND r.message_utilisateur_id = m.id "
        "AND r.role = 'assistant' AND r.statut = 'ok' AND NOT r.masquee AND r.decision = 'cours' AND r.issue = 'ok' "
        "AND r.contenu <> '' ORDER BY r.rang DESC LIMIT 1) AS quiz "
        "FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE m.session_id = %s AND s.proprietaire_id = %s AND m.est_quiz "
        "AND (%s::uuid IS NULL OR m.rang <= (SELECT q.rang FROM messages q WHERE q.id = %s::uuid AND q.session_id = s.id)) "
        "ORDER BY m.rang DESC LIMIT 2",
        (session_id, proprietaire_id, jusqu_au_message_id, jusqu_au_message_id),
    )
    return await curseur.fetchall()


async def message_assistant_pour_action(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    verrouiller: bool = False,
) -> dict | None:
    """Message de la Session du propriétaire visé par une action (régénérer, évaluer, story 3.12), en UNE requête filtrée par
    propriétaire. `None` si la Session n'est pas celle de l'appelant ; sinon une ligne dont `id` est nul quand le message
    n'existe pas dans CETTE Session (message d'une autre Session ou inconnu). Champs : `role`, `statut`, `masquee`,
    `question_id`, `question` (contenu de la question liée), `dernier` (aucun message plus récent dans la Session, ordre
    de `lister_messages`) et `regeneration_en_cours` (une réponse `en_generation` remplace ce message). `verrouiller` pose un
    verrou sur la ligne de la Session dans une requête SÉPARÉE, AVANT la lecture : en READ COMMITTED, un `FOR UPDATE` qui
    attend réévalue seulement la ligne verrouillée, pas les sous-requêtes (`dernier`, `regeneration_en_cours`) lues dans le
    snapshot d'avant l'attente. Deux régénérations simultanées s'exécutent donc l'une après l'autre sur des données fraîches."""
    if verrouiller:
        verrou = await connexion.execute(
            "SELECT 1 FROM sessions WHERE id = %s AND proprietaire_id = %s FOR UPDATE", (session_id, proprietaire_id)
        )
        if await verrou.fetchone() is None:
            return None
    curseur = await connexion.execute(
        "SELECT m.id, m.role, m.statut, m.masquee, m.message_utilisateur_id AS question_id, q.contenu AS question, "
        "NOT EXISTS (SELECT 1 FROM messages x WHERE x.session_id = s.id "
        "AND (x.cree_le, (x.role = 'assistant'), x.id) > (m.cree_le, (m.role = 'assistant'), m.id)) AS dernier, "
        "EXISTS (SELECT 1 FROM messages r WHERE r.remplace_message_id = m.id AND r.statut = 'en_generation') "
        "AS regeneration_en_cours "
        "FROM sessions s LEFT JOIN messages m ON m.id = %s AND m.session_id = s.id "
        "LEFT JOIN messages q ON q.id = m.message_utilisateur_id "
        "WHERE s.id = %s AND s.proprietaire_id = %s",
        (message_id, session_id, proprietaire_id),
    )
    return await curseur.fetchone()


async def toucher_session_regeneree(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID
) -> bool:
    """Met `maj_le` à jour (sans toucher au titre) ; faux si la Session n'est pas celle de l'appelant."""
    curseur = await connexion.execute(
        "UPDATE sessions SET maj_le = now() WHERE id = %s AND proprietaire_id = %s",
        (session_id, proprietaire_id),
    )
    return curseur.rowcount == 1


async def inserer_message_assistant_regenere(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    remplace_message_id: uuid.UUID,
) -> uuid.UUID | None:
    """Nouvelle réponse `en_generation` liée par `remplace_message_id` à la réponse remplacée ET à la MÊME question
    (`message_utilisateur_id` copié de l'ancienne) ; aucune ligne de question. `None` si l'ancienne n'est pas une réponse
    d'une Session de l'appelant."""
    curseur = await connexion.execute(
        "INSERT INTO messages (session_id, role, statut, message_utilisateur_id, remplace_message_id) "
        "SELECT m.session_id, 'assistant', 'en_generation', m.message_utilisateur_id, m.id FROM messages m "
        "JOIN sessions s ON s.id = m.session_id "
        "WHERE m.id = %s AND m.session_id = %s AND m.role = 'assistant' AND s.proprietaire_id = %s "
        "RETURNING id",
        (remplace_message_id, session_id, proprietaire_id),
    )
    ligne = await curseur.fetchone()
    return ligne["id"] if ligne else None


async def masquer_reponses_remplacees(
    connexion: AsyncConnection, message_id: uuid.UUID, proprietaire_id: uuid.UUID
) -> list[dict]:
    """À appeler APRÈS la finalisation (`ok`, `retiree` ou `interrompue`) d'une réponse régénérée, dans la même transaction :
    passe en `masquee = true` les autres réponses visibles de la même question, antérieures à celle-ci (la réponse
    remplacée et, après une régénération en `erreur`, ses prédécesseurs) ; jamais de suppression. Renvoie les lignes (`id`, `session_id`)
    masquées (liste vide pour une réponse qui n'en remplace aucune). Le trigger de la migration 0015 refuse tout masquage
    sans réponse de remplacement finalisée."""
    curseur = await connexion.execute(
        "UPDATE messages o SET masquee = true FROM messages n JOIN sessions s ON s.id = n.session_id "
        "WHERE n.id = %s AND s.proprietaire_id = %s AND n.role = 'assistant' AND n.remplace_message_id IS NOT NULL "
        "AND n.statut IN ('ok', 'retiree', 'interrompue') "
        "AND o.session_id = n.session_id AND o.message_utilisateur_id = n.message_utilisateur_id AND o.id <> n.id "
        "AND o.role = 'assistant' AND NOT o.masquee AND o.statut <> 'en_generation' AND o.cree_le < n.cree_le "
        "RETURNING o.id, o.session_id, o.statut",
        (message_id, proprietaire_id),
    )
    return await curseur.fetchall()


async def ecrire_evaluation(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    evaluation: str | None,
) -> bool:
    """Écrit `evaluation` (`positive`, `negative` ou NULL) sur une réponse `ok` et NON masquée de la Session du
    propriétaire (une réponse `retiree`, `interrompue` ou `erreur` n'a pas de pouces) ; faux si aucune ligne ne correspond. Idempotent (même valeur = même résultat)."""
    curseur = await connexion.execute(
        "UPDATE messages m SET evaluation = %s FROM sessions s "
        "WHERE m.id = %s AND m.session_id = %s AND m.role = 'assistant' AND m.statut = 'ok' "
        "AND NOT m.masquee AND s.id = m.session_id AND s.proprietaire_id = %s",
        (evaluation, message_id, session_id, proprietaire_id),
    )
    return curseur.rowcount == 1


# --------------------------------------------------------------------------- résumé glissant (stories 4.3 et 4.4)
#
# Le résumé vit dans la ligne de la Session (`resume`, `resume_jusqu_au_message_id`, `version_resume`) ; il n'est lu par aucune
# route. Les seules écritures sont des `UPDATE sessions … WHERE id = … AND proprietaire_id = …` : le code du résumé ne crée
# jamais de ligne de Session.

SQL_LIRE_POUR_RESUME = (
    "WITH s AS ("
    "SELECT s.id, s.resume, s.resume_jusqu_au_message_id AS borne, s.version_resume AS version, COALESCE(b.rang, 0) AS borne_rang "
    "FROM sessions s LEFT JOIN messages b ON b.id = s.resume_jusqu_au_message_id "
    "WHERE s.id = %(session)s AND s.proprietaire_id = %(proprietaire)s), "
    "nr AS ("
    "SELECT m.id, m.rang, m.role, m.contenu, row_number() OVER (ORDER BY m.rang) AS n, count(*) OVER () AS total "
    "FROM messages m JOIN s ON m.session_id = s.id "
    "WHERE m.statut = 'ok' AND NOT m.masquee AND m.contenu IS NOT NULL AND m.issue IS DISTINCT FROM 'AUCUNE_SOURCE_FIABLE' "
    "AND m.rang > s.borne_rang) "
    "SELECT s.resume, s.borne, s.version, (SELECT count(*) FROM nr) AS total, nr.id, nr.rang, nr.role, nr.contenu "
    "FROM s LEFT JOIN nr ON nr.n <= LEAST(%(lot)s, nr.total - %(fenetre)s) "
    "ORDER BY nr.rang"
)


async def lire_pour_resume(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID, fenetre: int, lot: int
) -> dict | None:
    """Lecture UNIQUE (une seule instruction, un seul instantané) de l'état du résumé d'une Session du propriétaire : `resume`,
    `borne` (dernier message absorbé), `version` (`v`), `total` (nombre de messages « non résumés » : `ok`, non masqués, de rang
    supérieur à la borne, sans aveu `AUCUNE_SOURCE_FIABLE`, comme le contexte) et `messages`, les plus anciens non résumés d'abord,
    au plus `lot`, SANS les `fenetre` derniers (fournis tels quels au contexte). `lot` = 0 : comptage seul. `None` si la Session
    n'est pas celle de l'appelant (supprimée, inconnue, d'autrui)."""
    curseur = await connexion.execute(
        SQL_LIRE_POUR_RESUME,
        {"session": session_id, "proprietaire": proprietaire_id, "fenetre": fenetre, "lot": lot},
    )
    lignes = await curseur.fetchall()
    if not lignes:
        return None
    premiere = lignes[0]
    return {
        "resume": premiere["resume"] if premiere["borne"] is not None else None,
        "borne": premiere["borne"],
        "version": premiere["version"],
        "total": premiere["total"],
        "messages": [
            {"id": l["id"], "rang": l["rang"], "role": l["role"], "contenu": l["contenu"]} for l in lignes if l["id"] is not None
        ],
    }


async def ecrire_resume(
    connexion: AsyncConnection,
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    resume: str,
    dernier_message_id: uuid.UUID,
    version: int,
    absorbes: Sequence[uuid.UUID],
) -> bool:
    """Écriture CONDITIONNELLE du résumé : vrai si la ligne a été modifiée, faux (rien écrit) sinon. Déroulé dans la transaction
    de l'appelant : (1) la ligne de la Session du propriétaire est verrouillée (lecture seule ; absente : faux) ; (2) les
    messages absorbés sont relus avec un instantané neuf et doivent être TOUS encore `ok` et non masqués (un message retiré entre
    la lecture et l'écriture, par une transaction qui tient ce même verrou, interdit l'écriture) ; (3) la seule écriture :
    `UPDATE sessions SET resume, resume_jusqu_au_message_id, version_resume = :v + 1 WHERE id AND proprietaire_id AND
    version_resume = :v`. Une version changée (autre résumé, invalidation) ou une Session supprimée : zéro ligne."""
    verrou = await connexion.execute(
        "SELECT 1 FROM sessions WHERE id = %s AND proprietaire_id = %s FOR UPDATE", (session_id, proprietaire_id)
    )
    if await verrou.fetchone() is None:
        return False
    restants = await connexion.execute(
        "SELECT count(*) AS n FROM messages WHERE session_id = %s AND id = ANY(%s) AND statut = 'ok' AND NOT masquee",
        (session_id, list(absorbes)),
    )
    if (await restants.fetchone())["n"] != len(set(absorbes)):
        return False
    curseur = await connexion.execute(
        "UPDATE sessions SET resume = %(resume)s, resume_jusqu_au_message_id = %(dernier)s, version_resume = %(v)s + 1 "
        "WHERE id = %(id)s AND proprietaire_id = %(proprietaire)s AND version_resume = %(v)s",
        {"resume": resume, "dernier": dernier_message_id, "v": version, "id": session_id, "proprietaire": proprietaire_id},
    )
    return curseur.rowcount == 1


async def messages_couverts_par_resume(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID, message_ids: Sequence[uuid.UUID]
) -> bool:
    """Vrai si l'un des `message_ids` (de cette Session), de statut `ok` AU MOMENT DE L'APPEL, a un rang inférieur ou égal à
    celui de la borne du résumé courant ; faux sans résumé (borne nulle). Seul un message `ok` peut avoir été absorbé (une
    réponse `erreur`, `retiree`, `interrompue` ou `en_generation` n'entre jamais dans un résumé). Lecture filtrée par propriétaire."""
    curseur = await connexion.execute(
        "SELECT EXISTS (SELECT 1 FROM sessions s JOIN messages b ON b.id = s.resume_jusqu_au_message_id "
        "JOIN messages m ON m.session_id = s.id AND m.id = ANY(%s) AND m.statut = 'ok' AND m.rang <= b.rang "
        "WHERE s.id = %s AND s.proprietaire_id = %s) AS couvert",
        (list(message_ids), session_id, proprietaire_id),
    )
    return (await curseur.fetchone())["couvert"]


async def invalider_resume(connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID) -> bool:
    """`UPDATE sessions SET resume = NULL, resume_jusqu_au_message_id = NULL, version_resume = version_resume + 1 WHERE id AND
    proprietaire_id` ; vrai si la Session existe pour cet appelant. La version avance même sans résumé courant : un résumé en
    cours de production avec l'ancienne version ne s'écrira jamais."""
    curseur = await connexion.execute(
        "UPDATE sessions SET resume = NULL, resume_jusqu_au_message_id = NULL, version_resume = version_resume + 1 "
        "WHERE id = %s AND proprietaire_id = %s",
        (session_id, proprietaire_id),
    )
    return curseur.rowcount == 1
