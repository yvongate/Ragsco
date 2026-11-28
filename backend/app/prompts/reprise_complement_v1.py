"""Consigne de reprise propre au complément hors des cours, version 1 (story 9.2).

S'ajoute à `reprise_reponse_v1` (inchangée) quand la Réponse refusée par le contrôle des citations admettait un complément : une
affirmation refusée ne doit pas reparaître sous la ligne de séparation, où le fondement ne la juge pas. Le code ne retire qu'une
recopie de la partie cours refusée entière (`chat.pipeline`) ; une reformulation n'est interdite que par cette consigne.
"""

VERSION = "reprise_complement_v1"

SECTION = """
Reprise et complément
- Ne déplacez dans le complément aucune affirmation de la réponse refusée, ni aucune affirmation que vous attribuez aux cours ou à l'enseignant, même reformulée ou sans son numéro.
- Une affirmation que les passages cités ne soutiennent pas disparaît de toute la réponse, complément compris.
- Le complément reste ce que les consignes autorisent : une explication de ce que les passages ne couvrent pas ou ne définissent pas.
"""
