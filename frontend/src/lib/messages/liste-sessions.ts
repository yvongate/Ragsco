// Textes français de la liste des sessions de la barre latérale (story 4.1). Vouvoiement, sans point d'exclamation ni emoji.

export const TEXTES_LISTE_SESSIONS = {
  groupes: {
    aujourdhui: "Aujourd'hui",
    hier: "Hier",
    septJours: "7 derniers jours",
    plusAncien: "Plus ancien",
  },
  listeLabel: "Vos sessions",
  chargement: "Chargement de vos sessions",
  vide: "Vos sessions apparaîtront ici.",
  erreur: "Vos sessions n'ont pas pu être chargées.",
  reessayer: "Réessayer",
  afficherPlus: "Afficher plus de sessions",
  chargementPlus: "Chargement…",
  erreurPlus: "Les sessions suivantes n'ont pas pu être chargées.",
  sansTitre: "Session sans titre",
  // Story 4.5 : menu de la ligne et renommage en ligne.
  actionsSession: "Actions de la session",
  renommer: "Renommer",
  champTitre: "Titre de la session",
  titreVide: "Le titre ne peut pas être vide.",
  titreEchec: "Le titre n'a pas pu être enregistré.",
  renomme: "Session renommée",
  sessionInexistante: "Cette session n'existe plus.",
  // Story 4.7 : suppression d'une session.
  supprimer: "Supprimer",
  supprimerTitre: "Supprimer cette session ?",
  supprimerTexte: "Elle ne pourra pas être récupérée.",
  supprimee: "Session supprimée",
  supprimerEchec: "La session n'a pas pu être supprimée. Réessayez.",
  // Story 4.6 : recherche dans les sessions.
  rechercheLabel: "Rechercher une session",
  rechercheRaccourcis: "Raccourcis : Ctrl ou Cmd+K pour rechercher, Ctrl ou Cmd+Maj+O pour une nouvelle session.",
  effacerRecherche: "Effacer la recherche",
  chargementRecherche: "Recherche en cours",
  rechercheInvalide: "Cette recherche n'est pas valide.",
  rechercheErreur: "La recherche n'a pas pu aboutir.",
  aucunResultat: "Aucune session trouvée.",
} as const;

/** Annonce du nombre de résultats (lecteurs d'écran) ; `plus` : d'autres pages existent (le nombre est un minimum). */
export function annonceResultats(nombre: number, plus: boolean): string {
  if (nombre === 0) return TEXTES_LISTE_SESSIONS.aucunResultat;
  if (plus) return `Plus de ${nombre} sessions trouvées`;
  return nombre === 1 ? "1 session trouvée" : `${nombre} sessions trouvées`;
}
