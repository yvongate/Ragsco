"use client";

import { useState, useSyncExternalStore } from "react";
import { Toast } from "@/components/documents/toast";
import { abonnerLimiteDebit, lireLimiteDebit } from "@/lib/api/client";
import { TEXTES_GARDE_FOUS } from "@/lib/messages";

// Toast `role="status"` d'un `429 RATE_LIMITED` sur une route autre que l'envoi (story 5.3). Le contenu de l'écran n'est pas
// touché ; la requête n'est pas rejouée par le client. La région vivante reste montée en permanence (composant `Toast`).
export function ToastLimiteDebit() {
  const signal = useSyncExternalStore(abonnerLimiteDebit, lireLimiteDebit, () => null);
  // Seuls les `429` reçus après le montage comptent : un signal ancien ne réaffiche jamais le toast.
  const [dejaVu] = useState(() => lireLimiteDebit()?.id ?? 0);
  const recent = signal !== null && signal.id > dejaVu;
  return <Toast message={recent ? TEXTES_GARDE_FOUS.tropDeDemandes : null} identifiant={signal?.id ?? 0} />;
}
