"""
tests/test_etude_forme.py — l'étude de la forme récente du 2026-12-04
(scripts/etude_forme.py) est rejouable, et n'est PAS une source du pipeline.

Elle dimensionne le poids de l'argument « forme » de Wiz : sa revue doit
pouvoir la refaire à l'identique. Gardés ici : les briques de calcul (la forme
ne lit QUE le passé), et le fait qu'aucun scan ni workflow ne l'appelle.
Tests purs.
"""
import pathlib
from datetime import date

from scripts import etude_forme as etude

RACINE = pathlib.Path(__file__).resolve().parent.parent


def _m(j, dom, ext, bd, be):
    return {"jour": date(2025, 9, j), "dom": dom, "ext": ext, "bd": bd, "be": be, "ligne": {}}


class TestDates:
    def test_les_deux_ecritures_de_la_source(self):
        assert etude.jour("01/09/2025") == date(2025, 9, 1)
        assert etude.jour("01/09/25") == date(2025, 9, 1)
        assert etude.jour("") is None and etude.jour(None) is None and etude.jour("2025-09-01") is None


class TestTranches:
    def test_les_bornes_sont_celles_ecrites_avant_la_mesure(self):
        assert (etude.MAUVAISE_MAX, etude.BONNE_MIN) == (4, 10)
        assert etude.tranche(4) == "mauvaise" and etude.tranche(5) == "moyenne"
        assert etude.tranche(9) == "moyenne" and etude.tranche(10) == "bonne"

    def test_une_autre_fenetre_met_les_bornes_a_lechelle(self):
        assert etude.tranche(8, fenetre=10) == "mauvaise" and etude.tranche(20, fenetre=10) == "bonne"


class TestResume:
    def test_points_et_serie_de_buts(self):
        r = etude.resume([(2, 0), (1, 1), (0, 3), (2, 2), (4, 1)])
        assert r == {"points": 8, "victoires": 2, "nuls": 2, "defaites": 1, "plus_2_5": 3}


class TestLaFormeNeLitQueLePasse:
    def test_rien_tant_que_la_fenetre_nest_pas_pleine(self):
        matchs = [_m(1, "A", "B", 1, 0), _m(2, "A", "C", 1, 0)]
        sorties = list(etude.avec_forme(matchs, fenetre=2))
        assert [(fd, fe) for _, fd, fe in sorties] == [(None, None), (None, None)]

    def test_le_match_juge_nest_pas_dans_sa_propre_forme(self):
        matchs = [_m(1, "A", "B", 1, 0), _m(2, "A", "C", 1, 0), _m(3, "A", "D", 0, 5)]
        _, fd, _ = list(etude.avec_forme(matchs, fenetre=2))[2]
        assert fd["points"] == 6 and fd["defaites"] == 0      # la défaite 0-5 du jour n'y est pas

    def test_lordre_du_fichier_ne_compte_pas(self):
        matchs = [_m(3, "A", "D", 0, 5), _m(1, "A", "B", 1, 0), _m(2, "A", "C", 1, 0)]
        dernier = list(etude.avec_forme(matchs, fenetre=2))[-1]
        assert dernier[0]["jour"] == date(2025, 9, 3) and dernier[1]["points"] == 6

    def test_deux_matchs_du_meme_jour_ne_se_voient_pas(self):
        matchs = [_m(1, "A", "B", 1, 0), _m(2, "A", "C", 1, 0),
                  _m(3, "A", "D", 0, 1), _m(3, "A", "E", 0, 1)]
        du_trois = [fd for m, fd, _ in etude.avec_forme(matchs, fenetre=2) if m["jour"].day == 3]
        assert [f["points"] for f in du_trois] == [6, 6]

    def test_le_visiteur_voit_ses_buts_dans_le_bon_sens(self):
        matchs = [_m(1, "B", "A", 0, 2), _m(2, "C", "A", 1, 3), _m(3, "A", "D", 0, 0)]
        _, fd, _ = list(etude.avec_forme(matchs, fenetre=2))[2]
        assert fd["victoires"] == 2 and fd["plus_2_5"] == 1


class TestLecture:
    def test_un_fichier_principal_et_un_fichier_extra(self):
        principal = [{"Date": "01/09/2025", "HomeTeam": "A", "AwayTeam": "B", "FTHG": "2", "FTAG": "0"},
                     {"Date": "02/09/2025", "HomeTeam": "A", "AwayTeam": "B", "FTHG": "", "FTAG": ""}]
        (m,) = etude.lire_matchs(principal, True)
        assert (m["dom"], m["ext"], m["bd"], m["be"]) == ("A", "B", 2, 0)
        extra = [{"Date": "01/09/2025", "Home": "A", "Away": "B", "HG": "1", "AG": "1"}]
        (m,) = etude.lire_matchs(extra, False)
        assert (m["dom"], m["ext"], m["bd"], m["be"]) == ("A", "B", 1, 1)


class TestModeleMaison:
    """Le « modèle maison » mesuré le 2026-12-04 : là où il doute plus que le
    prix, l'équipe gagne PLUS que prévu (Pinnacle δ +0,079, z +3,6, 14 saisons
    sur 15). Il n'a donc aucun poids dans Wiz ; ces briques rendent la mesure
    rejouable."""

    def test_le_bilan_ne_lit_que_le_passe(self):
        matchs = [_m(1, "A", "B", 2, 0), _m(2, "A", "B", 1, 1), _m(3, "A", "B", 0, 4)]
        sorties = list(etude.avec_bilan(matchs, minimum=2))
        assert sorties[0][1] is None and sorties[1][1] is None      # pas assez de matchs
        assert sorties[2][1] == (2, 3, 1) and sorties[2][2] == (2, 1, 3)   # le 0-4 du jour n'y est pas

    def test_les_buts_attendus_croisent_attaque_et_defense(self):
        dom, ext = etude.buts_attendus((10, 20, 10), (10, 10, 20))
        assert abs(dom - 2.0 * etude.MODELE_DOMICILE) < 1e-9
        assert abs(ext - 1.0 * etude.MODELE_EXTERIEUR) < 1e-9

    def test_poisson_est_une_loi(self):
        dom, ext, plus = etude.probas_poisson(1.5, 1.5)
        assert abs(dom - ext) < 1e-9 and 0.0 < dom < 0.5
        assert 0.55 < plus < 0.60                                    # P(total ≥ 3 | λ = 3) = 0,577
        fort, faible, _ = etude.probas_poisson(2.5, 0.5)
        assert fort > 0.75 and faible < 0.07

    def test_les_tranches_decart_sont_celles_ecrites(self):
        assert "≥ +10" in etude.tranche_modele(0.12) and "+5 à +10" in etude.tranche_modele(0.07)
        assert "±5" in etude.tranche_modele(0.0) and "−10 à −5" in etude.tranche_modele(-0.07)
        assert "≤ −10" in etude.tranche_modele(-0.30)


class TestHorsDuPipeline:
    def test_aucun_scan_ni_workflow_ne_lappelle(self):
        for chemin in list((RACINE / ".github").rglob("*.yml")) + [RACINE / "run_engine.py"]:
            assert "etude_forme" not in chemin.read_text(encoding="utf-8"), chemin

    def test_la_lecture_et_ses_limites_sont_ecrites(self):
        doc = etude.__doc__
        assert "CE N'EST PAS UNE SOURCE DU PIPELINE" in doc and "LECTURE" in doc
        assert "DANS la saison" in doc
