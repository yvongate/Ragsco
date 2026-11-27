import type { Metadata } from "next";
import { headers } from "next/headers";
import { connection } from "next/server";
import "./globals.css";
import { Archivo } from "next/font/google";
import { cn } from "@/lib/utils";
import { BandeauReveil } from "@/components/bandeau-reveil";
import { ToastLimiteDebit } from "@/components/toast-limite-debit";
import { ReveilServeur } from "@/components/reveil-serveur";
import { InstallateurJeton } from "@/components/installateur-jeton";
import { FournisseurMode } from "@/components/fournisseur-mode";
import { SCRIPT_PRE_HYDRATATION } from "@/lib/theme/mode";

// Archivo 400/600/700 via next/font ; repli system-ui.
const archivo = Archivo({
  subsets: ["latin"],
  weight: ["400", "600", "700"],
  variable: "--font-archivo",
  fallback: ["system-ui", "sans-serif"],
});

export const metadata: Metadata = {
  title: "Ragsco",
  description: "Assistant de révision fondé sur les cours",
};

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // Rendu dynamique obligatoire : le nonce de la CSP (posé par src/proxy.ts) change à chaque requête.
  await connection();
  // Le script de mode s'exécute avant l'hydratation, sous la CSP stricte, grâce au même nonce.
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    <html lang="fr" className={cn("font-sans", archivo.variable)} suppressHydrationWarning>
      <head>
        <script nonce={nonce} suppressHydrationWarning dangerouslySetInnerHTML={{ __html: SCRIPT_PRE_HYDRATATION }} />
      </head>
      <body>
        <FournisseurMode />
        <InstallateurJeton />
        <BandeauReveil />
        <ToastLimiteDebit />
        <ReveilServeur />
        {children}
      </body>
    </html>
  );
}
