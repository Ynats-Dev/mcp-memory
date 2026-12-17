import pytest

from app import recherche
from app.store import Document

EQUIPEMENTS = Document("jeedom/virtuel", "Équipements – Virtuel", """# Équipements – Virtuel

## Pièce 3 - Chambre Parents

### Volet Chambre Droit (eq 163)
- cmds: 1:Monter

### Temp. Chambre (eq 267)
- cmds: 2:Rafraichir

## Extérieur

### Sonnette (eq 1111)
- cmds: 3:Appui
""", ["jeedom"])
RESEAU = Document("maison/reseau", "Réseau", "# Réseau\n\nPasserelle 192.168.1.254, DNS AdGuard.\n")
DOCS = [EQUIPEMENTS, RESEAU]


def texte(requete, docs=DOCS, limite=8):
    return recherche.en_texte(*recherche.chercher(docs, requete), requete, limite)


def test_mot_present_seulement_dans_un_titre_donne_sa_section():
    t = texte("sonnette")
    assert "§ 1.2.1 Sonnette (eq 1111)" in t and "maison/reseau" not in t


def test_pluriels_et_accents():
    t = texte("volets chambres")
    assert "Volet Chambre Droit" in t and "partiels" not in t
    assert "maison/reseau" in texte("réseaux")


def test_seules_les_sections_les_plus_completes_sont_affichees():
    assert "Temp. Chambre" not in texte("volet chambre")


def test_titre_parent_compte_dans_la_section():
    assert "Volet Chambre Droit" in texte("parents volet")


def test_resultats_partiels_signales_et_plafonnes_a_la_moitie_des_mots():
    t = texte("sonnette inexistant")
    assert t.startswith("Résultats partiels") and "Sonnette" in t
    assert texte("sonnette inexistant introuvable") == "Aucun résultat."


def test_adresse_et_numero_exacts():
    assert "maison/reseau" in texte("192.168.1.254")
    assert "Temp. Chambre (eq 267)" in texte("eq 267")


@pytest.mark.parametrize("requete", ["", "   ", "zzz"])
def test_sans_resultat(requete):
    assert texte(requete) == "Aucun résultat."


def test_mots_outils_ignores():
    assert "Sonnette" in texte("la sonnette de l'entrée".replace("l'entrée", "la"))
    assert recherche.termes("de la") == ["de", "la"]


def test_limite():
    docs = [RESEAU, Document("maison/wifi", "Wi-Fi", "Second réseau, invités.\n")]
    assert "autre(s) document(s)" in texte("reseau", docs, limite=1)


NAS = Document("maison/nas", "NAS", "# NAS\n\nnas.local en 192.168.1.10, sauvegarde_nas chaque nuit.\n")
DIVERS = Document("divers/histoire", "Histoire", "# Histoire\n\nUne dynastie, un gymnase, la passerelle 192.168.1.100.\n")


def test_mot_entier_seulement():
    t = texte("nas", [NAS, DIVERS])
    assert "maison/nas" in t and "divers/histoire" not in t
    assert texte("dyna", [DIVERS]) == "Aucun résultat."


def test_separateurs_de_mots():
    for requete in ("local", "sauvegarde", "192.168.1.10"):
        assert "maison/nas" in texte(requete, [NAS, DIVERS]), requete
    assert "divers/histoire" not in texte("192.168.1.10", [NAS, DIVERS])


def test_pluriels_en_mots_entiers():
    assert recherche.contient("les volets", "volet") and recherche.contient("des reseaux", "reseau")
    assert not recherche.contient("voleter", "volet")


def test_extrait_ignore_les_mots_qui_contiennent_le_terme():
    e = recherche.extrait("dynastie " + "x" * 300 + " nas " + "y" * 300, ["nas"])
    assert " nas " in e and "dynastie" not in e


@pytest.mark.parametrize("mot,attendu", [("volets", "volet"), ("reseaux", "reseau"), ("dns", "dns"),
                                         ("access", "access"), ("v2s", "v2s")])
def test_racine(mot, attendu):
    assert recherche.racine(mot) == attendu


def test_extrait_centre_sur_le_mot():
    e = recherche.extrait("x" * 300 + " cible " + "y" * 300, ["cible"])
    assert "cible" in e and len(e) <= 162
