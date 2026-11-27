"""Énumération UNIQUE des événements de garde-fous (story 5.1) : source du `CHECK` de la migration
`0021_evenements_garde_fous.sql` (un test compare les deux) et des types acceptés par `guardrails.service.journaliser`.

Un événement ne porte ni texte, ni identité, ni identifiant de Session ou de message (FR-23, AR-61)."""

TYPES_EVENEMENT = (
    "refus_injection",
    "refus_contenu",
    "pii_detectee",
    "reponse_retiree",
    "limite_minute",
    "limite_ip",
    "source_ecartee",
)

# Renseigné seulement pour `reponse_retiree`.
MOTIFS_EVENEMENT = (
    "sources_insuffisantes",
    "verification_indisponible",
    "contenu_non_conforme",
    "reponse_trop_longue",
)
TYPE_AVEC_MOTIF = "reponse_retiree"
