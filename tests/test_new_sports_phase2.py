"""
tests/test_new_sports_phase2.py — Phase 2 du recentrage sports (2026-08-22).

NFL (présaison acceptée depuis le 2026-10-06), Ligue des Champions, Europa League et
Euroleague entrent dans SPORT_KEYS AVANT leur saison : le pré-vol gratuit
rend 0 tant qu'il n'y a rien à scanner, donc l'ajout ne coûte rien. La NFL
garde un garde de date (SEASON_OPENS), désormais vide par défaut : il ne
ferme la présaison d'août que si NFL_SEASON_START est posé.
"""
from datetime import datetime, timezone


import run_engine
from core import odds_api
from core.constants import KELLY_FRACTION
from core.learning_layer import SPORT_DEFAULTS
from core.odds_api import SPORT_KEYS, _MARKETS_BY_SPORT, _season_open


class TestWiring:
    def test_keys_and_sport_types(self):
        assert SPORT_KEYS["americanfootball_nfl"] == "americanfootball"
        assert SPORT_KEYS["soccer_uefa_champs_league"] == "soccer"
        assert SPORT_KEYS["soccer_uefa_europa_league"] == "soccer"
        assert SPORT_KEYS["basketball_euroleague"] == "euroleague_basketball"

    def test_kelly_fractions(self):
        assert KELLY_FRACTION["americanfootball"] == 0.28   # 0.14 ×2 (décision opérateur 2026-09-09)
        # Mise probatoire du basket, 2026-10-23 (NBA 0.30 → 0.20, Euroleague
        # 0.24 → 0.16) — restauration sur sport_verdict `promotion_eligible`.
        assert KELLY_FRACTION["basketball"] == 0.20
        assert KELLY_FRACTION["euroleague_basketball"] == 0.16
        assert KELLY_FRACTION["euroleague_basketball"] < KELLY_FRACTION["basketball"]

    def test_euroleague_mirrors_basketball_mechanics(self):
        assert _MARKETS_BY_SPORT["euroleague_basketball"] == _MARKETS_BY_SPORT["basketball"]
        from core.paim_engine import _CONSENSUS_WEIGHTS
        assert _CONSENSUS_WEIGHTS["euroleague_basketball"] == _CONSENSUS_WEIGHTS["basketball"]
        assert "euroleague_basketball" in run_engine._MAJOR_SPORTS   # cap SUSPECT appliqué
        assert "americanfootball" in run_engine._MAJOR_SPORTS

    def test_no_active_sport_was_removed(self):
        # baseball_mlb/kbo/npb retirés le 2026-09-17 (décision opérateur,
        # core.odds_api.LIGUES_RETIREES) — gardés par
        # tests/test_ordre_de_depense.py::TestBaseballRetire.
        # soccer_argentina_primera_division retirée le 2026-10-09 (idem) —
        # gardée par tests/test_ordre_de_depense.py::TestArgentineRetiree.
        # soccer_brazil_campeonato retirée le 2026-12-01 (idem) — gardée par
        # tests/test_ordre_de_depense.py::TestBresilRetire.
        for key in ("soccer_usa_mls",
                    "soccer_mexico_ligamx",
                    "soccer_conmebol_copa_libertadores", "aussierules_afl",
                    "rugbyleague_nrl", "soccer_epl",
                    "soccer_spain_la_liga", "soccer_germany_bundesliga",
                    "soccer_italy_serie_a", "soccer_france_ligue_one"):
            assert key in SPORT_KEYS, key

    def test_four_file_invariant(self):
        served = set(SPORT_KEYS.values())
        assert served <= set(KELLY_FRACTION), served - set(KELLY_FRACTION)
        assert served <= set(SPORT_DEFAULTS), served - set(SPORT_DEFAULTS)
        assert served <= set(run_engine.SPORT_QUOTA), served - set(run_engine.SPORT_QUOTA)
        assert served <= set(run_engine.SPORT_EMOJI)


class TestSeasonGate:
    def test_nfl_closed_before_opening_open_after(self, monkeypatch):
        # Le garde reste disponible par NFL_SEASON_START (ici posé à la main).
        monkeypatch.setitem(odds_api.SEASON_OPENS, "americanfootball_nfl", "2026-09-10")
        before = datetime(2026, 8, 25, tzinfo=timezone.utc)
        after  = datetime(2026, 9, 12, tzinfo=timezone.utc)
        assert _season_open("americanfootball_nfl", before) is False
        assert _season_open("americanfootball_nfl", after) is True

    def test_la_presaison_nfl_est_acceptee_par_defaut(self, monkeypatch):
        """Décision opérateur du 2026-10-06 : sans NFL_SEASON_START, aucun
        garde — un match NFL d'août est acheté comme un autre."""
        import inspect
        assert 'os.environ.get("NFL_SEASON_START", "")' in inspect.getsource(odds_api)
        monkeypatch.setitem(odds_api.SEASON_OPENS, "americanfootball_nfl", "")
        assert _season_open("americanfootball_nfl",
                            datetime(2027, 8, 15, tzinfo=timezone.utc)) is True

    def test_leagues_without_a_date_are_always_open(self):
        assert _season_open("soccer_epl", datetime(2000, 1, 1, tzinfo=timezone.utc)) is True

    def test_unreadable_date_never_blocks(self, monkeypatch):
        monkeypatch.setitem(odds_api.SEASON_OPENS, "americanfootball_nfl", "n/a")
        assert _season_open("americanfootball_nfl", datetime.now(timezone.utc)) is True

    def test_closed_season_makes_zero_calls_not_even_the_preflight(self, monkeypatch):
        calls = []

        def fake_get(url, params=None, timeout=None):
            if url.rstrip("/").endswith("/sports"):
                class _R:
                    status_code = 200
                    headers = {"x-requests-remaining": "400", "x-requests-used": "1"}
                    def json(self): return []
                return _R()
            calls.append(url)
            raise AssertionError("aucun appel attendu hors saison")

        monkeypatch.setattr(odds_api.requests, "get", fake_get)
        monkeypatch.setitem(odds_api.SEASON_OPENS, "americanfootball_nfl", "2999-01-01")
        odds_api.fetch_odds(api_key="k", hours_ahead=24,
                            sport_keys={"americanfootball_nfl": "americanfootball"})
        assert calls == []
