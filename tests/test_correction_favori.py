"""
tests/test_correction_favori.py — biais favori corrigé sur le « nul
remboursé » de la Süper Lig turque (décision opérateur du 2026-12-01,
INCIDENTS.md « Tu te bases uniquement sur les bookmakers ? »).

Mesure : clôture Pinnacle 2021-26, le favori turc gagne 74,4 % des matchs
décidés pour 68,7 % annoncés (δ = +0,30 ± 0,07 en logit, 5 saisons sur 5),
confirmé sur Betfair 2024-27 et sans Galatasaray ni Fenerbahçe. Gardés ici :
  1. la fonction pure : +δ au favori, −δ à l'outsider, somme à 1, montée
     continue depuis 50 %, inverse exact, rien hors de la table ;
  2. le moteur : seul le « nul remboursé » (h2h et handicap 0) de la Süper
     Lig est corrigé — ni un handicap à ligne non nulle, ni une autre ligue,
     ni la deuxième division turque ; chaque correction est loggée ;
  3. la dérive sharp retire la correction : elle compare deux prix de MARCHÉ.
Tests purs : aucun réseau, aucune base.
"""
import logging
from datetime import datetime, timedelta, timezone

import pytest

import run_engine as eng
from core.constants import (CORRECTION_FAVORI_DEPUIS, CORRECTION_FAVORI_LOGIT,
                            CORRECTION_FAVORI_PLEIN, EXECUTION_BOOKS)
from core.execution_books import fusionner_lignes
from core.learning_layer import _derive_valeurs, _instant, _prob_marche
from core.math_engine import corriger_favori, retirer_correction_favori
from core.source_adapter import league_key

log = logging.getLogger("test")
REF = EXECUTION_BOOKS[0]
TR = "turkish_super"
SUPER_LIG = ("Turkey Super League", "Turkiye - Super Lig")      # OddsAPI, odds-api.io — vus en base


class TestFonctionPure:
    def test_environ_quatre_points_sur_un_favori_a_69_pour_cent(self):
        assert corriger_favori(0.687, TR) == pytest.approx(0.728, abs=0.001)
        assert corriger_favori(0.313, TR) == pytest.approx(0.272, abs=0.001)

    @pytest.mark.parametrize("p", [0.08, 0.31, 0.47, 0.5, 0.52, 0.62, 0.9])
    def test_les_deux_camps_corriges_somment_a_un(self, p):
        assert corriger_favori(p, TR) + corriger_favori(1 - p, TR) == pytest.approx(1.0, abs=2e-4)

    def test_un_match_a_cinquante_cinquante_na_pas_de_favori(self):
        """Une marche à 50 % ferait d'un bruit de dévig un pari : la
        correction monte de 0 à δ entre 50 % et CORRECTION_FAVORI_PLEIN."""
        assert corriger_favori(0.50, TR) == 0.50
        assert corriger_favori(0.51, TR) - 0.51 < 0.012
        plein = corriger_favori(CORRECTION_FAVORI_PLEIN, TR)
        assert plein == pytest.approx(0.5988, abs=1e-3)
        assert corriger_favori(0.549, TR) == pytest.approx(plein, abs=3e-3), "continue au raccord"

    def test_la_correction_est_croissante(self):
        ps = [i / 200 for i in range(1, 200)]
        corr = [corriger_favori(p, TR) for p in ps]
        assert all(b >= a for a, b in zip(corr, corr[1:]))

    @pytest.mark.parametrize("p", [0.05, 0.27, 0.45, 0.49, 0.5, 0.505, 0.55, 0.6, 0.72, 0.93])
    def test_linverse_est_exact(self, p):
        """Sans arrondi intermédiaire : l'inverse rend la probabilité de marché."""
        import math
        d = CORRECTION_FAVORI_LOGIT[TR]
        plein = math.log(CORRECTION_FAVORI_PLEIN / (1 - CORRECTION_FAVORI_PLEIN))
        z = math.log(p / (1 - p))
        z += d * max(-1.0, min(1.0, z / plein))
        assert retirer_correction_favori(1 / (1 + math.exp(-z)), TR) == pytest.approx(p, abs=1e-9)

    @pytest.mark.parametrize("cle", ["", "epl", "laliga", "seriea", "brasileirao", None])
    def test_une_ligue_hors_table_nest_pas_touchee(self, cle):
        assert corriger_favori(0.66, cle) == 0.66
        assert retirer_correction_favori(0.66, cle) == 0.66

    @pytest.mark.parametrize("p", [0.0, 1.0, -0.1, 1.2])
    def test_une_probabilite_degeneree_est_rendue_telle_quelle(self, p):
        assert corriger_favori(p, TR) == p

    def test_la_table_reste_bornee_et_sous_le_mesure(self):
        """0,20 = les deux tiers du δ mesuré (+0,30) : un biais trouvé parmi
        368 tests est surestimé par construction. Au-delà de 0,30 il
        faudrait une nouvelle étude."""
        assert CORRECTION_FAVORI_LOGIT == {TR: 0.20}
        assert all(0 < d <= 0.30 for d in CORRECTION_FAVORI_LOGIT.values())

    def test_les_libelles_reels_de_la_super_lig_et_eux_seuls(self):
        """Règle « toujours vérifier les noms » : la clé est exacte par
        contrat — la deuxième division et la coupe ne sont pas corrigées."""
        for lib in SUPER_LIG:
            assert league_key(lib) == TR, lib
        for lib in ("Turkiye - 1. Lig", "Turkey Cup", "Turkiye - Super Lig, Women", "Serbia - Super Liga"):
            assert league_key(lib) != TR, lib


def _dans(heures=5):
    return (datetime.now(timezone.utc) + timedelta(hours=heures)).isoformat()


def _handicap(ligue, point=0.0):
    """Favori à domicile : 1xbet 1,42, Pinnacle 1,45 / 2,95 → 67,5 % brut,
    EV −4,1 % ; corrigé Süper Lig → 71,8 %, EV +1,9 %."""
    m = {"id": "tr1", "commence_time": _dans(),
         "spreads_1xbet": fusionner_lignes({REF: {"point": point, "home": 1.42, "away": 2.85}}, "spreads"),
         "spreads_pinnacle": {"point": point, "home": 1.45, "away": 2.95}}
    out: list = []
    eng._process_spreads(m, "Trabzonspor vs Kasimpasa", "soccer", ligue, "Trabzonspor", "Kasimpasa",
                         "⚽", out, None, datetime.now(timezone.utc), log, min_edge=1.0)
    return out


def _vainqueur(ligue):
    m = {"id": "tr2", "commence_time": _dans(),
         "odds_1xbet": {"1": 1.50, "X": 4.10, "2": 6.60},
         "odds_pinnacle": {"1": 1.55, "X": 4.30, "2": 6.40}}
    out: list = []
    eng._process_h2h(m, "Trabzonspor vs Kasimpasa", "soccer", ligue, "Trabzonspor", "Kasimpasa",
                     "⚽", out, None, datetime.now(timezone.utc), log, min_edge=1.0)
    return out


class TestMoteur:
    @pytest.mark.parametrize("ligue", SUPER_LIG)
    def test_le_favori_turc_au_handicap_zero_est_emis_et_logge(self, ligue, caplog):
        with caplog.at_level(logging.INFO):
            out = _handicap(ligue)
        (s,) = [s for s in out if s.get("market_key") == "spreads_home"]
        assert s["sharp_prob"] == pytest.approx(0.7175, abs=2e-3)
        assert any("FAVORI" in r.getMessage() and "67.5% → 71.8%" in r.getMessage()
                   for r in caplog.records)

    def test_sans_la_correction_le_meme_pari_nest_pas_emis(self, monkeypatch):
        """Contre-épreuve : c'est bien la correction qui fait sortir le pari."""
        import core.constants as c
        monkeypatch.setattr(c, "CORRECTION_FAVORI_LOGIT", {})
        assert _handicap(SUPER_LIG[0]) == []

    @pytest.mark.parametrize("ligue", ["EPL", "Turkiye - 1. Lig", "La Liga - Spain", "Brazil Série A"])
    def test_une_autre_ligue_nest_pas_corrigee(self, ligue, caplog):
        with caplog.at_level(logging.INFO):
            assert _handicap(ligue) == []
        assert not any("FAVORI" in r.getMessage() for r in caplog.records)

    @pytest.mark.parametrize("point", [-0.5, -1.5, 0.5])
    def test_un_handicap_a_ligne_non_nulle_nest_pas_corrige(self, point, caplog):
        """Demi-lignes : δ = +0,09 ± 0,105 chez Pinnacle, 0,00 chez Betfair —
        non démontré, donc pas corrigé."""
        with caplog.at_level(logging.INFO):
            _handicap(SUPER_LIG[0], point)
        assert not any("FAVORI" in r.getMessage() for r in caplog.records)

    def test_loutsider_turc_est_abaisse_pas_emis(self, caplog):
        with caplog.at_level(logging.INFO):
            out = _handicap(SUPER_LIG[0])
        assert not [s for s in out if s.get("market_key") == "spreads_away"]
        assert any("FAVORI" in r.getMessage() and "32.5% → 28.2%" in r.getMessage()
                   for r in caplog.records)

    def test_le_vainqueur_du_football_turc_est_corrige_et_logge(self, caplog):
        with caplog.at_level(logging.INFO):
            _vainqueur(SUPER_LIG[1])
        assert any("FAVORI" in r.getMessage() and "h2h" in r.getMessage() for r in caplog.records)

    def test_le_vainqueur_dune_autre_ligue_ne_lest_pas(self, caplog):
        with caplog.at_level(logging.INFO):
            _vainqueur("EPL")
        assert not any("FAVORI" in r.getMessage() for r in caplog.records)

    def test_un_autre_sport_nest_jamais_corrige(self):
        assert eng._corriger_favori(0.66, 0.65, "basketball", SUPER_LIG[0], "A vs B", "h2h", "🏀", log) \
            == (0.66, 0.65)


# ── 3. La dérive sharp compare deux prix de MARCHÉ ─────────────────────────

APRES, AVANT = "2026-12-02 18:00:00.12+00", "2026-11-30T18:00:00+00:00"


def _ligne(**kw):
    base = {"sport": "soccer", "league": "Turkiye - Super Lig", "market_type": "spreads_home",
            "sharp_prob": 0.7175, "closing_pinnacle_price": 1.45, "closing_source": "pinnacle",
            "match": "Trabzonspor vs Kasimpasa", "selection": "Trabzonspor 0.0",
            "signal_created_at": APRES}
    return {**base, **kw}


class TestDerive:
    def test_la_correction_est_retiree_sur_un_nul_rembourse_turc(self):
        assert _prob_marche(_ligne()) == pytest.approx(retirer_correction_favori(0.7175, TR))
        assert _prob_marche(_ligne()) == pytest.approx(0.675, abs=2e-3)

    def test_le_h2h_et_la_ligne_zero_negative_aussi(self):
        for kw in ({"market_type": "h2h", "selection": "Trabzonspor"},
                   {"market_type": "spreads_away", "selection": "Trabzonspor -0.0"}):
            assert _prob_marche(_ligne(**kw)) == pytest.approx(0.675, abs=2e-3), kw

    @pytest.mark.parametrize("kw", [
        {"signal_created_at": AVANT},                              # émis avant la correction
        {"signal_created_at": None},                               # signal non daté
        {"league": "EPL"},                                         # autre ligue
        {"league": "Turkiye - 1. Lig"},                            # deuxième division
        {"selection": "Trabzonspor -1.5"},                         # handicap à ligne non nulle
        {"market_type": "totals_over", "selection": "Over 2.5"},   # total
    ])
    def test_toute_autre_ligne_passe_telle_quelle(self, kw):
        assert _prob_marche(_ligne(**kw)) == 0.7175

    def test_la_derive_dun_pari_corrige_est_celle_du_marche(self):
        """67,5 % de marché (cote juste 1,481) contre une clôture à 1,45 :
        +2,2 %. Avec la probabilité corrigée on lirait −3,9 %, un marché
        « parti contre nous » qui n'a pas bougé."""
        (d,) = _derive_valeurs([_ligne()])
        assert d == pytest.approx(((1 / retirer_correction_favori(0.7175, TR)) / 1.45 - 1) * 100)
        assert d > 0

    def test_la_date_de_mise_en_service_est_lisible(self):
        assert _instant(CORRECTION_FAVORI_DEPUIS) is not None
        assert _instant(AVANT) < _instant(CORRECTION_FAVORI_DEPUIS) < _instant(APRES)
