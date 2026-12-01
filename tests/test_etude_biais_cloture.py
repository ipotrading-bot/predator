"""
tests/test_etude_biais_cloture.py — l'étude des biais de clôture du
2026-12-01 (scripts/etude_biais_cloture.py) est rejouable, et n'est PAS une
source du pipeline.

Elle a fondé la correction favori de la Süper Lig turque : sa revue
(2027-03-31) doit pouvoir la refaire à l'identique. Gardés ici : les briques
de calcul, et le fait qu'aucun scan ni workflow ne l'appelle. Tests purs.
"""
import pathlib

import pytest

from scripts import etude_biais_cloture as etude

RACINE = pathlib.Path(__file__).resolve().parent.parent


class TestReglementHandicap:
    @pytest.mark.parametrize("marge,ligne,attendu", [
        (1, -0.5, 1.0), (0, -0.5, -1.0), (0, 0.0, 0.0), (1, 0.0, 1.0), (-1, 0.5, -1.0),
        (1, -1.0, 0.0),                       # victoire d'un but à −1 : remboursé
        (1, -0.75, 0.5),                      # −0,5 gagné, −1 remboursé : demi-gain
        (1, -1.25, -0.5),                     # −1 remboursé, −1,5 perdu : demi-perte
        (0, 0.25, 0.5), (0, -0.25, -0.5),
    ])
    def test_domicile(self, marge, ligne, attendu):
        assert etude.reglement_ah(marge, ligne) == attendu


class TestDeltaLogit:
    def test_un_marche_juste_donne_zero(self):
        obs = [(0.5, 1), (0.5, 0)] * 50
        d, se = etude.delta_logit(obs)
        assert d == pytest.approx(0.0, abs=1e-6) and se == pytest.approx(0.2, abs=1e-6)

    def test_un_favori_sous_cote_donne_un_delta_positif(self):
        """Annoncé 60 %, réalisé 70 % : δ = logit(0,7) − logit(0,6)."""
        import math
        d, _ = etude.delta_logit([(0.6, 1)] * 70 + [(0.6, 0)] * 30)
        assert d == pytest.approx(math.log(0.7 / 0.3) - math.log(0.6 / 0.4), abs=1e-6)

    def test_sous_vingt_lignes_pas_de_mesure(self):
        assert etude.delta_logit([(0.6, 1)] * 19) == (None, None)


class TestLecture:
    def test_cotes_et_nombres(self):
        assert etude.cote("1.85") == 1.85 and etude.cote("1.0") is None and etude.cote("") is None
        assert etude.cote(None) is None and etude.nombre("2") == 2.0 and etude.nombre("x") is None

    def test_un_csv_de_la_source(self, tmp_path):
        f = tmp_path / "main_2526_T1.csv"
        f.write_text("﻿Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,PSCH,PSCD,PSCA\n"
                     "T1,01/09/2025,A,B,2,0,1.50,4.20,6.00\n"
                     ",,,,,,,,\n", encoding="utf-8")
        (ligne,) = etude.lire(str(f))
        assert ligne["Div"] == "T1" and ligne["PSCH"] == "1.50"


class TestHorsDuPipeline:
    def test_aucun_scan_ni_workflow_ne_lappelle(self):
        for chemin in list((RACINE / ".github" / "workflows").glob("*.yml")) + [
                RACINE / "run_engine.py", RACINE / "run_closing_line.py", RACINE / "api" / "index.py"]:
            if chemin.exists():
                assert "etude_biais_cloture" not in chemin.read_text(encoding="utf-8"), chemin.name
        for chemin in (RACINE / "core").glob("*.py"):
            src = chemin.read_text(encoding="utf-8")
            assert "import etude_biais_cloture" not in src and "from scripts.etude" not in src, chemin.name

    def test_la_lecture_et_ses_limites_sont_ecrites(self):
        doc = etude.__doc__
        assert "CE N'EST PAS UNE SOURCE DU PIPELINE" in doc and "PAR HASARD" in doc
        assert "DEUX références" in doc and "CORRECTION_FAVORI_LOGIT" in doc

    def test_les_divisions_du_moteur_y_sont(self):
        assert etude.DIVISIONS["T1"] == "Turquie Süper Lig" and "E0" in etude.DIVISIONS and "BRA" in etude.EXTRAS
