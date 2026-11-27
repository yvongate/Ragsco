/** Pause annulable : rejetée avec la raison du signal dès qu'il est annulé (Stop, démontage, changement de session). */
export function dormir(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((ok, ko) => {
    if (signal.aborted) return ko(signal.reason);
    const surAnnulation = () => {
      clearTimeout(minuteur);
      ko(signal.reason);
    };
    const minuteur = setTimeout(() => {
      signal.removeEventListener("abort", surAnnulation);
      ok();
    }, ms);
    signal.addEventListener("abort", surAnnulation, { once: true });
  });
}
