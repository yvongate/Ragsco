"use client";

import { useRef, useState } from "react";
import { deconnecter } from "@/lib/auth/session";

/** « Se déconnecter » : applique `deconnecter()` (story 1.6), un seul déclenchement à la fois. */
export function useDeconnexion(): { occupe: boolean; lancer: () => void } {
  const [occupe, setOccupe] = useState(false);
  const enCours = useRef(false);
  const lancer = () => {
    if (enCours.current) return;
    enCours.current = true;
    setOccupe(true);
    deconnecter().catch(() => {
      enCours.current = false;
      setOccupe(false);
    });
  };
  return { occupe, lancer };
}
