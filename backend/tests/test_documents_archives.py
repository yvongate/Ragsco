"""Story 2.6 : refus clair des fichiers Word et PowerPoint (POST /api/v1/admin/documents).

Les archives de test sont construites en mémoire (quelques octets, rien d'extrait). Le port `FileStorage`
est un faux : aucun appel réseau. Chaque refus prouve qu'aucune ligne n'est écrite en base ni en Storage.
"""

import importlib.util
import io
import shutil
import struct
import zipfile

import pytest
from pydantic import ValidationError

from app.core.config import decrire_erreurs
from app.core.errors import ErreurApplicative
from app.modules.documents.archive import BornesArchive, inspecter_archive
from tests.fakes.file_storage_faux import FauxFileStorage
from tests.test_documents import (  # noqa: F401  (fixtures réutilisées)
    ADMIN,
    CHAMPS,
    URL,
    auth,
    base_migree,
    cle_ec,
    cle_rsa,
    construire,
    env,
    envoyer,
    jeton_github,
    pdf,
    rien_ecrit,
)

CONTENU_XML = b"<x/>"


def zip_octets(entrees: dict[str, bytes], compression=zipfile.ZIP_DEFLATED) -> bytes:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", compression) as z:
        for nom, contenu in entrees.items():
            z.writestr(nom, contenu)
    return tampon.getvalue()


DOCX = zip_octets({"[Content_Types].xml": CONTENU_XML, "word/document.xml": CONTENU_XML})
PPTX = zip_octets({"[Content_Types].xml": CONTENU_XML, "ppt/presentation.xml": CONTENU_XML})
XLSX = zip_octets({"[Content_Types].xml": CONTENU_XML, "xl/workbook.xml": CONTENU_XML})
DOCM = zip_octets({"word/document.xml": CONTENU_XML, "word/vbaProject.bin": b"\xd0\xcf\x11\xe0"})
PPTM = zip_octets({"ppt/presentation.xml": CONTENU_XML, "ppt/vbaProject.bin": b"\x00"})
FORT_RATIO = zip_octets({"word/document.xml": b"\x00" * (4 * 1024 * 1024)})  # ~4 Ko pour 4 Mio
NOMBREUSES = zip_octets({f"f{i}.txt": b"" for i in range(5001)}, zipfile.ZIP_STORED)
LIMITE_ENTREES = zip_octets({f"f{i}.txt": b"" for i in range(5000)}, zipfile.ZIP_STORED)


# --------------------------------------------------------------------------- 415 avec / sans détail


@pytest.mark.parametrize(
    ("nom_fichier", "contenu", "format_detecte"),
    [
        ("cours.docx", DOCX, "docx"),
        ("cours.pptx", PPTX, "pptx"),
        ("COURS.DOCX", DOCX, "docx"),
        ("renomme.bin", DOCX, "docx"),  # reconnu par le contenu, pas par l'extension
        ("sans_extension", PPTX, "pptx"),
        ("cours.pdf.docx", DOCX, "docx"),
        ("faux.pptx", DOCX, "docx"),  # extension trompeuse : le contenu décide
    ],
)
def test_word_et_powerpoint_415_avec_format_detecte(env, nom_fichier, contenu, format_detecte):
    r = envoyer(env, contenu, nom_fichier=nom_fichier)
    assert r.status_code == 415, r.text
    assert r.json()["code"] == "FORMAT_NON_PRIS_EN_CHARGE"
    assert r.json()["details"] == {"format_detecte": format_detecte}
    assert env.stockage.depots == []
    rien_ecrit(env)


@pytest.mark.parametrize(
    ("nom_fichier", "contenu"),
    [
        ("tableur.xlsx", XLSX),
        ("archive.zip", zip_octets({"a.txt": b"bonjour"})),
        ("vide.zip", zip_octets({})),
        ("cours.docm", DOCM),  # macros : aucune macro n'est lue
        ("cours.pptm", PPTM),
        ("renomme.docx", DOCM),  # vbaProject.bin présent malgré l'extension .docx
        ("macro.pptx", PPTM),
        ("docm_sans_vba.docm", DOCX),  # extension macro : refusé sans détail
        ("ambigu.docx", zip_octets({"word/document.xml": b"x", "ppt/presentation.xml": b"x"})),
        ("illisible.docx", b"PK\x03\x04" + b"0" * 100),
        ("tronque.docx", b"PK\x03\x04"),
    ],
)
def test_autres_archives_415_sans_format_detecte(env, nom_fichier, contenu):
    r = envoyer(env, contenu, nom_fichier=nom_fichier)
    assert r.status_code == 415, r.text
    assert r.json()["code"] == "FORMAT_NON_PRIS_EN_CHARGE"
    assert "details" not in r.json()
    assert env.stockage.depots == []
    rien_ecrit(env)


# --------------------------------------------------------------------------- 422 (bornes et règles de la 2.1)


@pytest.mark.parametrize(
    ("nom_fichier", "contenu"),
    [
        ("bombe.docx", FORT_RATIO),
        ("nombreuses.docx", NOMBREUSES),
        ("nombreuses.zip", NOMBREUSES),
        ("pdf_en_docx.docx", pdf()),  # signature PDF + extension Word : règle de la 2.1
        ("pdf_en_pptx.pptx", pdf()),
        ("archive_word.pdf", DOCX),  # extension .pdf, contenu Word
        ("archive_powerpoint.pdf", PPTX),
        ("archive_quelconque.pdf", XLSX),
    ],
)
def test_refus_422_fichier_refuse(env, nom_fichier, contenu):
    r = envoyer(env, contenu, nom_fichier=nom_fichier)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "FICHIER_REFUSE"
    assert "details" not in r.json()
    assert env.stockage.depots == []
    rien_ecrit(env)


def test_cinq_mille_entrees_acceptees_cinq_mille_une_refusees(env):
    r = envoyer(env, LIMITE_ENTREES, nom_fichier="limite.zip")
    assert r.status_code == 415 and "details" not in r.json()
    r = envoyer(env, NOMBREUSES, nom_fichier="limite.zip")
    assert r.status_code == 422 and r.json()["code"] == "FICHIER_REFUSE"
    rien_ecrit(env)


def test_bornes_configurables(construire, cle_ec, base_migree):
    client, app = construire(
        ADMIN_EMAIL=ADMIN,
        ARCHIVE_ENTREES_MAX=3,
        ARCHIVE_RATIO_MAX=1000000,
        ARCHIVE_TAILLE_DECOMPRESSEE_MAX_OCTETS=10 * 1024 * 1024,
    )
    app.state.file_storage = FauxFileStorage()
    admin = auth(jeton_github(cle_ec))
    client.post("/api/v1/me", headers=admin)

    def poster(contenu):
        return client.post(
            URL, data=CHAMPS, headers=admin, files={"fichier": ("c.docx", contenu, "application/zip")}
        )

    assert poster(DOCX).json()["details"] == {"format_detecte": "docx"}  # 2 entrées
    assert poster(zip_octets({"a": b"", "b": b"", "c": b"", "word/document.xml": b""})).status_code == 422
    gros = zip_octets({"word/document.xml": b"\x01\x02" * (6 * 1024 * 1024)}, zipfile.ZIP_STORED)
    assert poster(gros).status_code == 422  # 12 Mio annoncés > 10 Mio (ratio hors de cause)
    assert app.state.file_storage.depots == []


# --------------------------------------------------------------------------- lecture bornée du répertoire


def inspecter(octets: bytes, extension="docx", **bornes):
    return inspecter_archive(io.BytesIO(octets), len(octets), extension, BornesArchive(**bornes))


def position_eocd(octets) -> int:
    return bytes(octets).rfind(b"PK\x05\x06")


def test_reconnaissance_par_repertoire():
    assert inspecter(DOCX) == "docx"
    assert inspecter(PPTX, "pptx") == "pptx"
    assert inspecter(XLSX) is None
    assert inspecter(DOCM) is None
    assert inspecter(DOCX, "docm") is None


def test_aucune_entree_n_est_ouverte(monkeypatch):
    def interdit(*a, **k):
        raise AssertionError("extraction interdite")

    for nom in ("open", "read", "extract", "extractall", "testzip"):
        monkeypatch.setattr(zipfile.ZipFile, nom, interdit)
    assert inspecter(DOCX) == "docx"


def test_nombre_d_entrees_annonce_trop_grand_refuse_sans_analyser_le_repertoire(monkeypatch):
    def interdit(*a, **k):
        raise AssertionError("le répertoire ne doit pas être analysé")

    monkeypatch.setattr(zipfile, "ZipFile", interdit)
    with pytest.raises(ErreurApplicative) as exc:
        inspecter(NOMBREUSES)
    assert exc.value.statut == 422 and exc.value.code == "FICHIER_REFUSE"


def test_nombre_annonce_mensonger_refuse():
    octets = bytearray(zip_octets({f"f{i}": b"" for i in range(10)}, zipfile.ZIP_STORED))
    p = position_eocd(octets)
    octets[p + 8 : p + 12] = struct.pack("<HH", 1, 1)  # annonce 1 entrée, il y en a 10
    with pytest.raises(ErreurApplicative):
        inspecter(bytes(octets), entrees_max=5)


def test_taille_de_repertoire_incoherente_refusee():
    octets = bytearray(DOCX)
    p = position_eocd(octets)
    octets[p + 12 : p + 16] = struct.pack("<L", len(octets) + 1)
    with pytest.raises(ErreurApplicative):
        inspecter(bytes(octets))


def test_zip64_annonce_refuse():
    octets = bytearray(DOCX)
    p = position_eocd(octets)
    octets[p + 8 : p + 12] = struct.pack("<HH", 0xFFFF, 0xFFFF)
    with pytest.raises(ErreurApplicative):
        inspecter(bytes(octets))


def test_ratio_annonce():
    with pytest.raises(ErreurApplicative):
        inspecter(FORT_RATIO)
    assert inspecter(FORT_RATIO, ratio_max=10_000) == "docx"  # ratio ~1 000 : accepté si la borne le permet


def test_taille_decompressee_annoncee():
    gros = zip_octets({"word/document.xml": b"ab" * 1000}, zipfile.ZIP_STORED)
    with pytest.raises(ErreurApplicative):
        inspecter(gros, taille_decompressee_max=1999)
    assert inspecter(gros, taille_decompressee_max=2000) == "docx"


# --------------------------------------------------------------------------- périmètre v1


def test_liste_blanche_de_configuration_pdf_seulement(faire_settings):
    assert faire_settings().formats_autorises == "pdf"
    for autre in ("pdf,docx", "docx", "pptx"):
        with pytest.raises(ValidationError) as exc:
            faire_settings(FORMATS_AUTORISES=autre)
        assert "FORMATS_AUTORISES" in decrire_erreurs(exc.value)[0]


def test_bornes_par_defaut(faire_settings):
    s = faire_settings()
    assert (s.archive_entrees_max, s.archive_ratio_max) == (5000, 100)
    assert s.archive_taille_decompressee_max_octets == 200 * 1024 * 1024


def test_aucune_dependance_de_conversion():
    for module in ("docx", "pptx"):
        assert importlib.util.find_spec(module) is None
    assert shutil.which("soffice") is None and shutil.which("libreoffice") is None
    with open("requirements.txt", encoding="utf-8") as f:
        exigences = f.read().lower()
    for interdit in ("python-docx", "python-pptx", "libreoffice"):
        assert interdit not in exigences


def test_pdf_valide_toujours_accepte(env):
    assert envoyer(env, pdf("ok"), nom_fichier="cours.pdf").status_code == 201


# --------------------------------------------------------------------------- revue : bornes indépendantes des compteurs


def interdire_zipfile(monkeypatch):
    def interdit(*a, **k):
        raise AssertionError("aucun ZipFile ne doit être construit")

    monkeypatch.setattr(zipfile, "ZipFile", interdit)


def eocd64(entrees: int, taille_repertoire: int, decalage: int = 0) -> bytes:
    """Fin de répertoire ZIP64 : EOCD64, localisateur, puis EOCD saturé."""
    enreg = struct.pack("<4sQHHLLQQQQ", b"PK", 44, 45, 45, 0, 0, entrees, entrees, taille_repertoire, decalage)
    localisateur = struct.pack("<4sLQL", b"PK", 0, decalage + taille_repertoire, 1)
    fin = struct.pack("<4sHHHHLLH", b"PK", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    return enreg + localisateur + fin


def entree_repertoire(i: int) -> bytes:
    nom = f"f{i}".encode()
    return struct.pack("<4s6H3L5H2L", b"PK", 20, 20, 0, 0, 0, 0, 0, 0, 0, len(nom), 0, 0, 0, 0, 0, 0) + nom


def test_eocd_a_une_entree_et_repertoire_de_plusieurs_mo(monkeypatch):
    repertoire = b"".join(entree_repertoire(i) for i in range(60000))  # ~3 Mio
    assert len(repertoire) > 3_000_000
    fin = struct.pack("<4sHHHHLLH", b"PK", 0, 0, 1, 1, len(repertoire), 0, 0)
    octets = repertoire + fin
    interdire_zipfile(monkeypatch)
    with pytest.raises(ErreurApplicative) as exc:
        inspecter(octets, entrees_max=50000)  # 3 Mio sous le plafond d'octets : seul le parcours compte
    assert exc.value.code == "FICHIER_REFUSE"
    with pytest.raises(ErreurApplicative):
        inspecter(octets)  # bornes par défaut : plafond d'octets


def test_compteur_falsifie_refuse_sans_construire_zipfile(monkeypatch):
    octets = bytearray(zip_octets({f"f{i}": b"" for i in range(20)}, zipfile.ZIP_STORED))
    p = position_eocd(octets)
    octets[p + 8 : p + 12] = struct.pack("<HH", 1, 1)
    interdire_zipfile(monkeypatch)
    with pytest.raises(ErreurApplicative):
        inspecter(bytes(octets), entrees_max=5)


def test_zip64_falsifie_refuse_sans_construire_zipfile(monkeypatch):
    repertoire = b"".join(entree_repertoire(i) for i in range(30))
    interdire_zipfile(monkeypatch)
    # Compteur ZIP64 falsifié (1) : le parcours du répertoire révèle 30 entrées.
    with pytest.raises(ErreurApplicative):
        inspecter(repertoire + eocd64(1, len(repertoire)), entrees_max=5)
    # Compteur ZIP64 énorme.
    with pytest.raises(ErreurApplicative):
        inspecter(repertoire + eocd64(10**9, len(repertoire)))
    # Taille de répertoire ZIP64 énorme.
    with pytest.raises(ErreurApplicative):
        inspecter(repertoire + eocd64(1, 10**12))
    # ZIP64 annoncé sans EOCD64 ni localisateur.
    saturee = struct.pack("<4sHHHHLLH", b"PK", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    with pytest.raises(ErreurApplicative):
        inspecter(b"\x00" * 200 + saturee)


def test_zip64_honnete_dans_les_bornes_est_lu():
    entrees = {"word/document.xml": b"<x/>"}
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        with z.open("word/document.xml", "w", force_zip64=True) as f:
            f.write(b"<x/>")
    assert inspecter(tampon.getvalue()) == "docx"
    assert entrees


def test_nombre_reel_compte_pas_le_compteur_annonce():
    # Exactement 5 000 entrées : accepté ; 5 001 : refusé quel que soit le compteur annoncé.
    assert inspecter(LIMITE_ENTREES, "zip") is None
    with pytest.raises(ErreurApplicative):
        inspecter(NOMBREUSES, "zip")


# --------------------------------------------------------------------------- revue : thread, extension, noms de parties


def test_inspection_hors_de_la_boucle_d_evenements(monkeypatch):
    import asyncio

    from app.modules.documents import service
    from app.modules.documents.televersement import FichierRecu

    vus = []

    def espion(fichier, bornes=None):
        try:
            asyncio.get_running_loop()
            vus.append("boucle")
        except RuntimeError:
            vus.append("fil")
        raise ErreurApplicative("FORMAT_NON_PRIS_EN_CHARGE", "x", 415)

    monkeypatch.setattr(service, "controler_format", espion)
    fichier = FichierRecu("a.docx", len(DOCX), "0" * 64, DOCX[:1024], io.BytesIO(DOCX))

    class PoolInterdit:
        def connection(self):
            raise AssertionError("aucun accès base")

    with pytest.raises(ErreurApplicative):
        asyncio.run(service.importer(PoolInterdit(), FauxFileStorage(), fichier, CHAMPS))
    assert vus == ["fil"]


def fichier_de(nom: str, contenu: bytes):
    from app.modules.documents.televersement import FichierRecu

    return FichierRecu(nom, len(contenu), "0" * 64, contenu[:1024], io.BytesIO(contenu))


@pytest.mark.parametrize("nom", ["cours.pdf ", "cours. pdf", "cours.PDF	"])
def test_extension_normalisee_pdf_avec_espaces(nom):
    from app.modules.documents import service

    with pytest.raises(ErreurApplicative) as exc:
        service.controler_format(fichier_de(nom, DOCX))
    assert exc.value.statut == 422  # reconnue comme .pdf : archive nommée .pdf


@pytest.mark.parametrize("nom", ["cours.docm ", "cours. DOCM", "cours.pptm	"])
def test_extension_normalisee_macro_avec_espaces(nom):
    from app.modules.documents import service

    with pytest.raises(ErreurApplicative) as exc:
        service.controler_format(fichier_de(nom, DOCX))
    assert exc.value.statut == 415 and exc.value.details is None


@pytest.mark.parametrize(
    ("entrees", "attendu"),
    [
        ({"Word/Document.XML": b"x"}, "docx"),
        ({"./word/document.xml": b"x"}, "docx"),
        ({"/word/document.xml": b"x"}, "docx"),
        ({".//PPT/Presentation.xml": b"x"}, "pptx"),
        ({"word\\document.xml": b"x"}, "docx"),
        ({"./Word/VBAProject.BIN": b"x", "word/document.xml": b"x"}, None),
    ],
)
def test_noms_de_parties_normalises(entrees, attendu):
    assert inspecter(zip_octets(entrees)) == attendu
