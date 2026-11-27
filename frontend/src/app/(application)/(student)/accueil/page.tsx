import { AccueilConnecte } from "@/components/chat/accueil-connecte";
import { EncadreInformation } from "@/components/information/encadre-information";

// L'envoi d'une question crée la Session, ouvre le flux puis navigue vers `/session/{id}` (story 3.5).
export default function Accueil() {
  return (
    <div className="flex flex-col gap-6">
      <EncadreInformation />
      <AccueilConnecte />
    </div>
  );
}
