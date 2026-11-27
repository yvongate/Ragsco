"""Citations de la réponse (story 3.8) : marqueurs `[n]` et Extrait. Fonctions pures, sans entrée-sortie.

Marqueurs. Les passages fournis au prompt sont numérotés de 1 à N (N <= 5) ; ce numéro est l'`ordre` enregistré.
`traiter_marqueurs` reconnaît `[1]`, `[1][2]`, `[1, 2]`, `[1,2]`, `[ 1 ]`, `[1;2]` mais seulement si tous les éléments sont
des entiers de 1 à 99 sans zéro initial ; `[0]`, `[2024]`, `[a, b]` restent intacts. Ni compté ni retiré non plus : un
groupe suivi de `(` ou `:` (Markdown), collé à un identifiant (`tab[1]`) ou situé dans un bloc de code ou un code en ligne.
Dans un groupe de citation, les numéros sans passage (ou sans Extrait possible) sont retirés du texte avec l'espace qui
les précède ; les valides sont réécrits sous la forme canonique `[1]`, `[1][3]`. Les chiffres non ASCII sont laissés
intacts (non reconnus). Une plage `[1-3]` n'est pas un marqueur. L'analyse est linéaire (aucun retour arrière imbriqué).

Extrait. `calculer_extrait` choisit une fenêtre contiguë de 400 caractères au plus du texte du passage, alignée sur des
limites de phrase (point, `!`, `?`, `…`, saut de ligne) quand c'est possible, d'après le recouvrement lexical (mots
distincts de la question présents dans la fenêtre ; casse, accents et mots vides ignorés, NFKD). Un passage de 400
caractères ou moins est pris entier. Une phrase de plus de 400 caractères est coupée à une limite de mot. Seule la partie
du passage que le modèle a vue (plafond du prompt, compté à partir du premier caractère non blanc comme `blocs_de_donnees`
qui retire les blancs de bord puis tronque) est candidate. Une fenêtre prise dans une phrase trop longue ne déborde pas
sur la phrase suivante. Le recouvrement est calculé sur le texte ORIGINAL du passage (non neutralisé ni normalisé en NFKC
comme dans le prompt) : les décalages éventuels dus à la neutralisation (rare) sont ignorés, les offsets restent exacts
sur l'original. Le résultat est un intervalle `(début, fin)`, jamais un texte.

Sources web (story 3.11). Les résultats web du prompt sont numérotés à la SUITE des passages (N+1 à N+M) : `produire_sources`
désigne chaque numéro cité par son ORIGINE réelle (passage de cours ou résultat web), jamais d'après le texte du modèle ; titre,
URL, domaine et extrait d'une Source web sont ceux du service de recherche (figés), et une URL écrite par le modèle dans son
texte reste du texte (aucune Source). Les compteurs de l'epic 6 ne s'appliquent qu'aux Sources de cours et de vision.
"""

import re
import unicodedata
from collections.abc import Collection, Sequence

from app.ports.pipeline_reponse import ProductionSources, SourceProduite, SourceWebProduite
from app.ports.retriever import PassageTrouve
from app.ports.web_search import EXTRAIT_WEB_MAX, ResultatWeb

TAILLE_EXTRAIT = 400
NOMBRE_MAX_PASSAGES = 5  # passages numérotés (donc citables) dans le prompt de génération
_LONGUEUR_PAGE_SECTION = 200

# Alternance : (1) code protégé (bloc ``` ou ~~~, même non fermé, ou code en ligne), (2) groupe entre crochets de nombres
# séparés par `,` ou `;`. Aucun préfixe d'espaces ni retour arrière imbriqué : linéaire sur toute entrée.
_MARQUEUR = re.compile(
    r"(?P<code>```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`)"
    r"|\[[ \t]*(?P<numeros>[0-9]+(?:[ \t]*[,;][ \t]*[0-9]+)*)[ \t]*\]",
    re.DOTALL,
)
_NOMBRE = re.compile(r"[0-9]+")
_NUMERO_CITABLE = re.compile(r"[1-9][0-9]?")  # entier sans zéro initial, de 1 à 99 (ni année, ni 0, ni `007`)
_SUIVI_PAR_PONCTUATION = ".,;:!?)…[]"  # `[` : « mot [9][8]. » doit donner « mot. » (le marqueur suivant décide)
_COUPURE_PHRASE = re.compile(r"(?<=[.!?…])[ \t]+|[ \t]*\n[ \t]*")
_MOT = re.compile(r"\w+")
_MOTS_VIDES = frozenset(
    "le la les un une des du de d l et ou en au aux ce ces cet cette son sa ses leur leurs que qui quoi dont ou "
    "est sont etre a ont avoir il elle ils elles on je tu nous vous me te se mon ton ma ta mes tes pas ne par pour "
    "dans sur avec sans sous entre vers plus moins tres comment pourquoi quel quelle quels quelles quand quoi "
    "expliquez explique expliquer peut peuvent faire fait cela ceci y".split()
)


def _retirer_blancs_de_fin(morceaux: list[str]) -> None:
    """Retire les espaces et tabulations qui terminent le texte déjà construit (avant un marqueur retiré)."""
    while morceaux:
        reste = morceaux[-1].rstrip(" \t")
        if reste:
            morceaux[-1] = reste
            return
        morceaux.pop()


def _apres_parenthese_de_prose(texte: str, position: int) -> bool:
    """Vrai si le `)` juste avant `position` ferme une parenthèse de PROSE : son `(` est précédé d'une espace (ou du début du texte),
    comme dans `(environnement ou procédé)[1]`. Un `(` collé à un identifiant (`f(x)[1]`, `g(a, b)[0]`) reste du code. Le modèle écrit
    très souvent la citation juste après une parenthèse de prose : sans cette exception, la citation n'était pas reconnue et la
    Réponse retirée pour « sources insuffisantes »."""
    profondeur = 0
    for i in range(position - 1, -1, -1):
        if texte[i] == ")":
            profondeur += 1
        elif texte[i] == "(":
            profondeur -= 1
            if profondeur == 0:
                return i == 0 or texte[i - 1].isspace()
    return False


def traiter_marqueurs(
    texte: str, nombre: int, autorises: Collection[int] | None = None
) -> tuple[str, tuple[int, ...]]:
    """`(texte enregistré, numéros cités triés et sans doublon)` pour `nombre` passages fournis.

    Un groupe `[a, b]` n'est un marqueur de citation que si TOUS ses éléments sont des entiers de 1 à 99 sans zéro initial ;
    sinon (`[0]`, `[0, 1]`, `[2024]`, `[007]`, `[a, b]`) il reste INTACT dans le texte. Reste aussi intact, ni compté ni
    retiré, un groupe suivi de `(` ou de `:` (lien ou définition Markdown : `[9](url)`, `[1]: url`) ou collé à un
    identifiant précédent (caractère alphanumérique, `_`, `)` ou `]` juste avant, sans espace : `tab[1]`, `f(x)[1]`,
    `a[0][1]`) ; un `)` ne rend pas le groupe « collé » quand il ferme une parenthèse de prose (précédée d'une espace) : `(ou procédé)[1]` ;
    `]` ne compte pas quand il termine le marqueur de citation qui précède immédiatement (`[1][2]`).
    Dans un groupe de citation, les numéros qui ne désignent aucun passage (`autorises`, par défaut 1..`nombre`) sont
    retirés, les valides gardés ; sans aucun numéro valide, tout le groupe est retiré avec l'espace qui le précède.
    Forme canonique des marqueurs conservés : `[1]`, `[1][3]` (espaces, virgules et `;` supprimés ; un groupe devient
    des marqueurs juxtaposés). Les chiffres non ASCII ne forment pas de marqueur (laissés intacts)."""
    permis = set(range(1, nombre + 1)) if autorises is None else set(autorises)
    cites: set[int] = set()
    morceaux: list[str] = []
    position = 0
    fin_citation = -1  # fin du dernier marqueur de citation reconnu (pour `[1][2]`)
    for m in _MARQUEUR.finditer(texte):
        morceaux.append(texte[position:m.start()])
        position = m.end()
        brut = m.group(0)
        if m.group("code") is not None:
            morceaux.append(brut)
            continue
        chiffres = _NOMBRE.findall(m.group("numeros"))
        avant = texte[m.start() - 1] if m.start() > 0 else ""
        apres = texte[m.end() : m.end() + 1]
        colle = bool(avant) and (
            avant.isalnum()
            or avant == "_"
            or (avant == ")" and not _apres_parenthese_de_prose(texte, m.start()))
            or (avant == "]" and m.start() != fin_citation)
        )
        if not all(_NUMERO_CITABLE.fullmatch(c) for c in chiffres) or apres in ("(", ":") or colle:
            morceaux.append(brut)  # pas une citation : jamais réécrit
            continue
        fin_citation = m.end()
        valides = list(dict.fromkeys(int(c) for c in chiffres if int(c) in permis))
        if valides:
            cites.update(valides)
            morceaux.append("".join(f"[{n}]" for n in valides))
        elif apres == "" or apres.isspace() or apres in _SUIVI_PAR_PONCTUATION:
            _retirer_blancs_de_fin(morceaux)  # « mot [9]. » -> « mot. »
    morceaux.append(texte[position:])
    return "".join(morceaux), tuple(sorted(cites))


def retirer_marqueurs(texte: str) -> str:
    """Texte sans AUCUN marqueur de citation (réponse sans Source écrite : erreur, interruption, repli sans sources)."""
    return traiter_marqueurs(texte, 0)[0]


def _normaliser(texte: str) -> str:
    decompose = unicodedata.normalize("NFKD", texte)
    return "".join(c for c in decompose if not unicodedata.combining(c)).casefold()


def _mots(texte: str) -> list[str]:
    return [m for m in _MOT.findall(_normaliser(texte)) if len(m) >= 2 and m not in _MOTS_VIDES]


def _phrases(texte: str) -> list[tuple[int, int]]:
    """Intervalles des phrases (sans blancs de bord), dans l'ordre."""
    bornes: list[tuple[int, int]] = []
    debut = 0
    for coupure in _COUPURE_PHRASE.finditer(texte):
        bornes.append((debut, coupure.start()))
        debut = coupure.end()
    bornes.append((debut, len(texte)))
    phrases = []
    for a, b in bornes:
        segment = texte[a:b]
        if not segment.strip():
            continue
        a += len(segment) - len(segment.lstrip())
        b -= len(segment) - len(segment.rstrip())
        phrases.append((a, b))
    return phrases


def _couper_au_mot(texte: str, debut: int, limite: int) -> int:
    """Fin d'une fenêtre commençant à `debut`, d'au plus `limite - debut` caractères, coupée à une limite de mot si
    elle tombe dans un mot (et qu'un blanc existe dans la seconde moitié de la fenêtre)."""
    if limite >= len(texte):
        return debut + len(texte[debut:].rstrip())
    if not texte[limite].isspace() and not texte[limite - 1].isspace():
        blanc = max(texte.rfind(" ", debut, limite), texte.rfind("\n", debut, limite), texte.rfind("\t", debut, limite))
        if blanc > debut + (limite - debut) // 2:
            limite = blanc
    return debut + len(texte[debut:limite].rstrip())


def calculer_extrait(texte: str, question: str, visible: int | None = None) -> tuple[int, int] | None:
    """Intervalle `(début, fin)` de l'Extrait dans `texte` (au plus 400 caractères), `None` si le texte est vide.

    `visible` : nombre de caractères du passage que le modèle a vus (plafond du prompt) ; au-delà, rien n'est candidat.
    """
    if not texte.strip():
        return None
    if len(texte) <= TAILLE_EXTRAIT:
        return 0, len(texte)  # passage court : pris entier
    base = len(texte) - len(texte.lstrip())  # le prompt retire les blancs de tête avant de tronquer
    vu = texte if visible is None else texte[: base + max(visible, TAILLE_EXTRAIT)]
    phrases = _phrases(vu)
    candidates: list[tuple[int, int]] = []
    for i, (debut, fin_phrase) in enumerate(phrases):
        if fin_phrase - debut > TAILLE_EXTRAIT:
            # Phrase trop longue : fenêtres de 400 caractères coupées aux mots, départ tous les 50 caractères.
            position = debut
            while position < fin_phrase:
                while position < fin_phrase and not (position == debut or vu[position - 1].isspace()):
                    position += 1  # début de mot
                if position >= fin_phrase:
                    break
                limite = min(position + TAILLE_EXTRAIT, len(vu))
                if limite > fin_phrase:  # la phrase se termine dans la fenêtre : jamais de débordement sur la suivante
                    candidates.append((position, fin_phrase))
                else:
                    candidates.append((position, _couper_au_mot(vu, position, limite)))
                position += 50
            continue
        j = i
        while j + 1 < len(phrases) and phrases[j + 1][1] - debut <= TAILLE_EXTRAIT:
            j += 1
        candidates.append((debut, phrases[j][1]))
    mots_question = set(_mots(question))
    meilleur: tuple[int, int] | None = None
    meilleur_score = -1
    for debut, fin in candidates:
        if fin <= debut:
            continue
        score = len(mots_question & set(_mots(vu[debut:fin])))
        if score > meilleur_score:  # à score égal, la première fenêtre (début du passage) l'emporte
            meilleur, meilleur_score = (debut, fin), score
    return meilleur


def _sans_nul(texte: str) -> str:
    return texte.replace("\x00", "")  # Postgres refuse le caractère nul dans un `text`


def page_ou_section(passage: PassageTrouve) -> str:
    """Repère de la Source, donnée figée en base : `p. 3` ou `p. 3, <section>` (jamais une phrase d'interface)."""
    repere = f"p. {passage.page}"
    if passage.section and passage.section.strip():
        section = " ".join(passage.section.split())[:_LONGUEUR_PAGE_SECTION]
        repere = f"{repere}, {section}"
    return _sans_nul(repere)


def produire_sources(
    texte: str,
    passages: Sequence[PassageTrouve],
    question: str,
    plafond_passage: int,
    resultats_web: Sequence[ResultatWeb] = (),
) -> ProductionSources:
    """Texte à enregistrer et Sources effectivement citées. `passages` : ceux du prompt, dans l'ordre des numéros
    1..N ; `question` : question autonome (recouvrement lexical de l'Extrait). Aucune citation : aucune Source.

    Story 3.11 : `resultats_web` (ceux du prompt) sont numérotés à la SUITE des passages, de N+1 à N+M (avec N = 0 quand la
    décision est `web` : ils commencent à 1). Le TYPE d'une Source vient de son ORIGINE réelle, jamais du texte du modèle :
    un numéro de 1 à N est un passage (`cours` ou `visuel`), un numéro de N+1 à N+M est un résultat web ; tout autre numéro
    est retiré. Titre, URL, domaine et extrait d'une Source web sont ceux du service de recherche (figés), jamais ceux que
    le modèle aurait écrits : une URL écrite dans le texte du modèle reste du TEXTE et ne crée aucune Source.

    Point d'insertion des compteurs de l'epic 6 (`document_cite`, `question_matiere`) : ils ne s'appliquent qu'aux Sources de
    cours et de vision (`sources`), jamais aux Sources web (`sources_web`)."""
    intervalles = {n: calculer_extrait(p.texte, question, plafond_passage) for n, p in enumerate(passages, start=1)}
    nb_cours = len(passages)
    numeros_web = {nb_cours + i for i in range(1, len(resultats_web) + 1)}
    # Un passage sans Extrait possible (texte vide) ne peut pas être cité : son marqueur est retiré (aucun marqueur pendant).
    autorises = {n for n, i in intervalles.items() if i is not None} | numeros_web
    propre, cites = traiter_marqueurs(texte, nb_cours + len(resultats_web), autorises)
    sources = []
    sources_web = []
    for numero in cites:
        if numero > nb_cours:
            resultat = resultats_web[numero - nb_cours - 1]
            sources_web.append(
                SourceWebProduite(
                    ordre=numero,
                    titre=_sans_nul(resultat.titre),
                    url=_sans_nul(resultat.url),
                    domaine=_sans_nul(resultat.domaine),
                    extrait_web=_sans_nul(resultat.extrait)[:EXTRAIT_WEB_MAX],
                    extrait_web_partiel=resultat.extrait_partiel,
                )
            )
            continue
        passage = passages[numero - 1]
        intervalle = intervalles[numero]
        assert intervalle is not None
        sources.append(
            SourceProduite(
                ordre=numero,
                type="visuel" if passage.modalite == "visuel" else "cours",
                passage_id=passage.passage_id,
                document_id=passage.document_id,
                nom_document=_sans_nul(passage.nom_document),
                page_ou_section=page_ou_section(passage),
                extrait_debut=intervalle[0],
                extrait_fin=intervalle[1],
                matiere_id=passage.matiere_id,  # story 6.1 : copiée au moment de la citation
            )
        )
    return ProductionSources(propre, tuple(sources), tuple(sources_web))
