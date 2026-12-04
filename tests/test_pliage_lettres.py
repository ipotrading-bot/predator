"""
tests/test_pliage_lettres.py — « Kasımpaşa » et « Kasimpasa » sont le même club (2026-12-04).

« Bitlis 1916 Futbol Spor Kulubu vs Kasimpasa Istanbul » (Coupe de Turquie,
signal 14091) est resté ACTIF 25 h après le coup d'envoi : LiveScore publiait
le match, FT 0-3, sous « Bitlis 1916 vs Kasımpaşa ». Le « ı » sans point
(U+0131) n'a pas de décomposition Unicode : le pliage retirait la cédille du
« ş » et laissait le « ı », donc un seul camp reconnu et rien de réglé.

Ce que ces tests tiennent : le pliage ramène le « ı » à « i », et n'assouplit
AUCUNE garde — les deux camps, un candidat unique, un match terminé.
"""
import unicodedata

import pytest

from core import score_sources as ss
from core.score_sources import _LETTRES_SANS_DECOMPOSITION, _apparie, _fold


@pytest.fixture(autouse=True)
def _caches_neufs():
    ss.reset_cache()
    yield
    ss.reset_cache()


def _ls_payload(events):
    """Une réponse LiveScore : Stages[] > Events[], camps en listes."""
    return {"Stages": [{"Cnm": "Turkiye", "Snm": "Turkiye Cup: Qualification",
                        "Events": [{"Eid": eid, "T1": [{"Nm": h}], "T2": [{"Nm": a}],
                                    "Tr1": hs, "Tr2": as_, "Eps": st}
                                   for (eid, h, a, hs, as_, st) in events]}]}


SIGNAL = "Bitlis 1916 Futbol Spor Kulubu vs Kasimpasa Istanbul"


class TestPliage:
    def test_le_i_sans_point_devient_i(self):
        assert _fold("Kasımpaşa") == "kasimpasa"

    def test_le_i_majuscule_pointe_aussi(self):
        # « İ » se décompose (I + point suscrit) : il passait déjà.
        assert _fold("İstanbul Başakşehir") == "istanbul basaksehir"

    def test_le_reste_du_pliage_ne_bouge_pas(self):
        assert _fold("Tepatitlán") == "tepatitlan"
        assert _fold("1. FC Köln") == "1. fc koln"
        assert _fold("") == "" and _fold(None) == ""

    def test_le_nom_du_book_rejoint_celui_de_livescore(self):
        assert _apparie("Kasimpasa Istanbul", "Kasımpaşa")


class TestContratDeReglement:
    """Le pliage ne règle rien seul : LiveScore exige toujours les DEUX camps,
    sur un candidat UNIQUE, terminé."""

    def test_le_match_du_03_12_est_regle(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", lambda url, b, bud, source=None:
                            _ls_payload([("1", "Bitlis 1916", "Kasımpaşa", 0, 3, "FT")]))
        r = ss.result_from_livescore(SIGNAL, "soccer", "2026-12-03")
        assert r == {"home_score": 0, "away_score": 3, "completed": True,
                     "source": "livescore"}

    def test_un_seul_camp_ne_regle_toujours_pas(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", lambda url, b, bud, source=None:
                            _ls_payload([("1", "Erzurumspor", "Kasımpaşa", 0, 3, "FT")]))
        assert ss.result_from_livescore(SIGNAL, "soccer", "2026-12-03") is None

    def test_un_match_en_cours_ne_regle_toujours_pas(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", lambda url, b, bud, source=None:
                            _ls_payload([("1", "Bitlis 1916", "Kasımpaşa", 0, 3, "82'")]))
        assert ss.result_from_livescore(SIGNAL, "soccer", "2026-12-03") is None

    def test_deux_candidats_ne_reglent_rien(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", lambda url, b, bud, source=None:
                            _ls_payload([("1", "Bitlis 1916", "Kasımpaşa", 0, 3, "FT"),
                                         ("2", "Bitlis 1916", "Kasimpasa", 1, 1, "FT")]))
        assert ss.result_from_livescore(SIGNAL, "soccer", "2026-12-03") is None


class TestPerimetre:
    def test_livescore_connait_le_match(self, monkeypatch):
        """Effet sur l'ÉMISSION, voulu : un match que LiveScore est seul à
        lister et dont un camp porte un « ı » redevient « connu » (deux
        camps), comme tout autre match de l'élargissement du 2026-09-21."""
        monkeypatch.setattr(ss, "_get_json", lambda url, b, bud, source=None:
                            _ls_payload([("1", "Bitlis 1916", "Kasımpaşa", None, None, "NS")]))
        assert ss.livescore_connait(SIGNAL, "soccer", "2026-12-03") is True


class TestTable:
    def test_chaque_lettre_est_vraiment_sans_decomposition(self):
        """Une lettre que NFKD décompose déjà n'a rien à faire ici."""
        for code in _LETTRES_SANS_DECOMPOSITION:
            assert unicodedata.normalize("NFKD", chr(code)) == chr(code), chr(code)

    def test_chaque_lettre_devient_une_lettre_latine_nue(self):
        for code, cible in _LETTRES_SANS_DECOMPOSITION.items():
            assert cible.isascii() and cible.islower() and len(cible) == 1, chr(code)

    def test_la_table_ne_grossit_pas_sans_affiche(self):
        """N'y entre qu'une lettre VUE sur une affiche réelle : ajouter une
        ligne, c'est ajouter ici le match qui l'a montrée."""
        assert {chr(c) for c in _LETTRES_SANS_DECOMPOSITION} == {"ı"}
