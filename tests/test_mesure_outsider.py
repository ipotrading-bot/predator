"""
tests/test_mesure_outsider.py — hors football, le moteur n'évalue que le
FAVORI du book soft, et le plancher de probabilité se mesure sans émettre.

La mesure de l'OUTSIDER (`_mesurer_outsider`, 2026-09-27) est RETIRÉE le
2026-12-13 : revue du 2026-10-13 faite le 2026-10-22, pas de gisement
(tennis 0/112, hockey 0/91, MMA 1/19). Élargir l'évaluation aux deux côtés
reste une décision opérateur.
"""
import logging
from datetime import datetime, timedelta, timezone

import run_engine

PIN = {"1": 1.50, "2": 2.70}           # favori A, outsider B


def _m(par_book):
    return {"id": "f1", "commence_time": (datetime.now(timezone.utc)
                                          + timedelta(hours=6)).isoformat(),
            "odds_1xbet": next(iter(par_book.values())),
            "h2h_par_book": par_book, "odds_pinnacle": PIN}


class TestJamaisUneEmission:
    def test_l_outsider_n_est_jamais_emis(self, caplog):
        """Outsider très généreux chez Bet365 (3,40 pour ~37 % sharp, EV ≈ +27 %) :
        le favori reste le seul côté évalué, et plus aucune ligne OUTSIDER."""
        par_book = {"1xbet": {"1": 1.45, "2": 2.60}, "bet365": {"1": 1.44, "2": 3.40}}
        out: list = []
        with caplog.at_level(logging.INFO):
            run_engine._process_h2h(_m(par_book), "A vs B", "mma", "UFC", "A", "B", "🥋",
                                    out, None, datetime.now(timezone.utc),
                                    logging.getLogger("t"), min_edge=2.0)
        assert all(s.get("selection_name") != "B" for s in out)
        assert not any("OUTSIDER" in r.getMessage() for r in caplog.records)


class TestFavoriSousLePlancher:
    """2026-10-11 : un combat serré s'arrête au plancher de probabilité AVANT
    toute évaluation. La ligne LOWPROB porte désormais l'EV du favori, pour
    mesurer ce que le plancher retient — sans rien émettre."""

    def test_la_ligne_lowprob_porte_lev_du_favori(self, caplog):
        par_book = {"1xbet": {"1": 1.85, "2": 1.95}}
        m = {**_m(par_book), "odds_pinnacle": {"1": 1.90, "2": 1.98}}
        out: list = []
        with caplog.at_level(logging.INFO):
            run_engine._process_h2h(m, "A vs B", "mma", "UFC", "A", "B", "🥋",
                                    out, None, datetime.now(timezone.utc),
                                    logging.getLogger("t"), min_edge=2.0)
        lignes = [r.getMessage() for r in caplog.records if "LOWPROB" in r.getMessage()]
        assert len(lignes) == 1
        assert "A @ 1.85 (1xbet)" in lignes[0] and "EV -" in lignes[0]
        assert "jamais émis" in lignes[0]
        assert out == []
