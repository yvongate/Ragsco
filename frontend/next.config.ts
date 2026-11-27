import type { NextConfig } from "next";
import { verifierVariablesPubliques } from "./config/variables-publiques.mjs";

// Liste fermée des variables NEXT_PUBLIC_* (story 8.7) : un autre nom fait échouer le build avant toute publication.
verifierVariablesPubliques();

// En-têtes de sécurité statiques. La CSP à nonce est posée par src/proxy.ts
// (le nonce change à chaque requête, il ne peut donc pas être statique).
const nextConfig: NextConfig = {
  poweredByHeader: false,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          {
            key: "Strict-Transport-Security",
            value: "max-age=63072000; includeSubDomains; preload",
          },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
