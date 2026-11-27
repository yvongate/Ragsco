"""Construit de vrais petits PDF pour les tests (aucune bibliothèque de génération : octets écrits à la main)."""

from io import BytesIO


def _echapper(texte: str) -> str:
    return texte.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf_de_pages(pages: list[str]) -> bytes:
    """PDF d'une page par élément ; une chaîne vide donne une page sans texte. Latin-1 seulement."""
    objets: list[bytes] = []

    def ajouter(contenu: bytes) -> int:
        objets.append(contenu)
        return len(objets)

    ajouter(b"<< /Type /Catalog /Pages 2 0 R >>")  # 1
    nb = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(nb))
    ajouter(f"<< /Type /Pages /Kids [{kids}] /Count {nb} >>".encode())  # 2
    ajouter(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")  # 3
    for i, texte in enumerate(pages):
        numero_contenu = 5 + 2 * i
        ajouter(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {numero_contenu} 0 R >>"
            ).encode()
        )
        if texte:
            flux = f"BT /F1 12 Tf 72 720 Td ({_echapper(texte)}) Tj ET".encode("latin-1")
        else:
            flux = b""
        ajouter(b"<< /Length %d >>\nstream\n" % len(flux) + flux + b"\nendstream")

    sortie = BytesIO()
    sortie.write(b"%PDF-1.4\n")
    decalages = []
    for numero, contenu in enumerate(objets, start=1):
        decalages.append(sortie.tell())
        sortie.write(f"{numero} 0 obj\n".encode() + contenu + b"\nendobj\n")
    debut_xref = sortie.tell()
    sortie.write(f"xref\n0 {len(objets) + 1}\n".encode())
    sortie.write(b"0000000000 65535 f \n")
    for decalage in decalages:
        sortie.write(f"{decalage:010d} 00000 n \n".encode())
    sortie.write(
        f"trailer\n<< /Size {len(objets) + 1} /Root 1 0 R >>\nstartxref\n{debut_xref}\n%%EOF\n".encode()
    )
    return sortie.getvalue()


def pdf_protege(pages: list[str], mot_de_passe: str = "secret") -> bytes:
    """Même PDF chiffré (AES) par un mot de passe utilisateur non vide."""
    from pypdf import PdfReader, PdfWriter

    ecrivain = PdfWriter(clone_from=PdfReader(BytesIO(pdf_de_pages(pages))))
    ecrivain.encrypt(mot_de_passe, algorithm="AES-256")
    sortie = BytesIO()
    ecrivain.write(sortie)
    return sortie.getvalue()
