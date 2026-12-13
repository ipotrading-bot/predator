"""
tests/test_diagnostic_sans_sharp.py — `core.exchange_match.candidat_proche`.

Le diagnostic « SANS SHARP » de run_engine qui s'en servait est RETIRÉ
(2026-12-13) : mesure conclue le 2026-10-02, 49 noms probables sur 3 310
écartés (1,5 %, sous la barre de 5 % fixée d'avance), rien à construire.
Les fonctions de core/exchange_match restent ; ce fichier garde leur contrat.
"""

from core.exchange_match import (FENETRE_NOM_H, lookup_exchange, nom_probable,
                                 preparer_candidats)
from core.exchange_match import candidat_proche as _cp


def candidat_proche(m, prix):
    return _cp(m, preparer_candidats(prix))

KO = "2026-09-27T13:30:00Z"


def _row(h, a, t=KO):
    return {"home": h, "away": a, "match": f"{h} vs {a}", "commence_time": t,
            "1": 2.0, "X": 3.4, "2": 3.6}


def _m(h, a, t=KO, sport="soccer"):
    return {"home": h, "away": a, "match": f"{h} vs {a}", "commence_time": t,
            "sport": sport, "league": "Bundesliga"}


class TestCandidatProche:
    def test_le_cas_koln_cologne(self):
        """Un camp identique au même horaire : lookup_exchange refuse (l'autre
        camp ne ressemble pas), le diagnostic le nomme."""
        m, prix = _m("1. FC Köln", "VfB Stuttgart"), {"k": _row("FC Cologne", "VfB Stuttgart")}
        assert lookup_exchange(m, prix) is None
        c = candidat_proche(m, prix)
        assert c[0] == "FC Cologne vs VfB Stuttgart" and nom_probable(c)

    def test_sens_inverse(self):
        c = candidat_proche(_m("Lyon", "Nice"), {"k": _row("Nice", "Lyon")})
        assert c[1] == 1.0 and c[2] == 1.0

    def test_autre_horaire_ignore(self):
        loin = "2026-09-27T%02d:30:00Z" % (13 + int(FENETRE_NOM_H) + 1)
        assert candidat_proche(_m("Lyon", "Nice"), {"k": _row("Lyon", "Nice", loin)}) is None

    def test_horaire_inconnu_garde_le_candidat(self):
        assert candidat_proche(_m("Lyon", "Nice", t=None), {"k": _row("Lyon", "Nice")})

    def test_match_sans_rapport_nest_pas_probable(self):
        c = candidat_proche(_m("Lyon", "Nice"), {"k": _row("Hertha BSC", "Schalke 04")})
        assert c is not None and not nom_probable(c)

    def test_aucun_candidat(self):
        assert candidat_proche(_m("Lyon", "Nice"), {}) is None and not nom_probable(None)

