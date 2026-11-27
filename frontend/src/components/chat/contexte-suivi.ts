import { createContext } from "react";

/**
 * Fourni par la zone des messages : à appeler après chaque rendu de texte AFFICHÉ (par blocs sous mouvement
 * réduit, ou après regroupement) pour que la page suive la Réponse tant que l'Étudiant n'est pas remonté.
 */
export const ContexteSuivi = createContext<(() => void) | null>(null);
