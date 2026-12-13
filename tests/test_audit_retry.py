"""
tests/test_audit_retry.py — a signal we merely FAILED TO LOOK UP must not be
stamped with a terminal status.

Regression cover for the 2026-07-21 incident (Actions run 29854918520): the
audit settled 16 signals, then compound-mini began returning "rate limit
minute" and the Tavily run budget ran out. The remaining 6 signals took the
Pass-2 branch and were written 'expired' — terminal, because fetch_pending()
only ever selects status='active'. Their matches had been over for up to 15h
with public final scores (Brewers 8-3 Mets, Rangers 3-10 White Sox, Storm
102-105 Lynx), so those WIN/LOSS outcomes were lost permanently and the
learning layer scored them as unknown.

The contract pinned here: 'closed'/'expired' may only be spent once the match
is older than EXPIRE_AFTER_H. Before that, a failed settlement returns
'skipped' and leaves the row 'active' for the next 6h run.

No live HTTP/DB — settlement and persistence are monkeypatched at the
core.audit_engine module level. (2026-09-02 : la recherche web et l'oracle
ont été supprimés — le settlement est déterministe et la passe CLV lit la
closing line DÉJÀ capturée par les scans, plus aucun budget de recherche.)
"""
from datetime import datetime, timedelta, timezone

import pytest

import core.audit_engine as audit_engine


NOW = datetime(2026, 7, 21, 18, 0, tzinfo=timezone.utc)


def _sig(hours_ago: float, **overrides) -> dict:
    base = {
        "id": 7553,
        "match": "Milwaukee Brewers vs New York Mets",
        "sport": "baseball",
        "league": "MLB",
        "market_key": "h2h",
        "selection_name": "Milwaukee Brewers",
        "xbet_odd": 1.50,
        "pinnacle_price": 1.47,
        "status": "active",
        "match_time": (NOW - timedelta(hours=hours_ago)).isoformat(),
    }
    base.update(overrides)
    return base


@pytest.fixture
def stubs(monkeypatch):
    """Settlement always fails, oracle always fails, search layer is alive.
    Records every write so a terminal stamp cannot slip through unnoticed."""
    state = {"updates": [], "ledger": []}
    monkeypatch.setattr(audit_engine, "settle_signal", lambda *a, **k: False)
    monkeypatch.setattr(audit_engine, "_update_signal",
                        lambda sb, sig, payload: state["updates"].append(payload) or True)
    monkeypatch.setattr(audit_engine, "log_to_ledger",
                        lambda sb, sig, clv, status: state["ledger"].append(status))
    return state


def _audit(sig):
    return audit_engine.audit_one(None, sig, [30], NOW)


class TestFreshFailureIsRetried:
    def test_recent_match_stays_active(self, stubs):
        # 15h old — exactly the Brewers case that was wrongly expired.
        assert _audit(_sig(hours_ago=15)) == "skipped"

    def test_nothing_is_written_when_retrying(self, stubs):
        _audit(_sig(hours_ago=15))
        assert stubs["updates"] == []
        assert stubs["ledger"] == []



class TestStaleFailureStillCloses:
    def test_old_match_expires_terminally(self, stubs):
        assert _audit(_sig(hours_ago=audit_engine.EXPIRE_AFTER_H + 1)) == "expired"

    def test_old_match_reaches_the_ledger(self, stubs):
        _audit(_sig(hours_ago=audit_engine.EXPIRE_AFTER_H + 1))
        assert stubs["ledger"] == ["expired"]

    def test_real_closing_line_still_closes(self, stubs):
        """La ligne de clôture vient des colonnes DÉJÀ capturées par les
        scans (closing_pinnacle_price, sources oddsapi/exchange) — plus
        aucun oracle web (2026-09-02)."""
        sig = _sig(hours_ago=audit_engine.EXPIRE_AFTER_H + 1,
                   closing_pinnacle_price=1.45, clv_pct_real=3.45,
                   closing_source="exchange")
        assert _audit(sig) == "closed"
        assert stubs["updates"][0]["clv_pct"] == 3.45

    def test_closing_capturee_sans_clv_real_derive_le_clv(self, stubs):
        sig = _sig(hours_ago=audit_engine.EXPIRE_AFTER_H + 1,
                   closing_pinnacle_price=1.45, clv_pct_real=None)
        assert _audit(sig) == "closed"
        attendu = round((1.50 / 1.45 - 1) * 100, 2)
        assert stubs["updates"][0]["clv_pct"] == attendu

    def test_settlement_success_is_never_delayed(self, stubs, monkeypatch):
        # A signal young enough to retry must STILL settle immediately when
        # the score is actually found — the retry guard sits after Pass 1.
        monkeypatch.setattr(audit_engine, "settle_signal", lambda *a, **k: True)
        assert _audit(_sig(hours_ago=5)) == "settled"


class TestPastExpiryDating:
    def test_uses_match_time_first(self):
        assert audit_engine._past_expiry(_sig(hours_ago=100), NOW) is True
        assert audit_engine._past_expiry(_sig(hours_ago=1), NOW) is False

    def test_falls_back_to_scan_age_without_match_time(self):
        sig = _sig(hours_ago=1, match_time="")
        sig["scanned_at"] = (NOW - timedelta(hours=2)).isoformat()
        assert audit_engine._past_expiry(sig, NOW) is False
        sig["scanned_at"] = (NOW - timedelta(hours=200)).isoformat()
        assert audit_engine._past_expiry(sig, NOW) is True

    def test_naive_timestamp_is_treated_as_utc(self):
        # Supabase hands back "2026-07-20 23:41:00+00" for some columns and a
        # bare naive string for others; a naive value must not raise.
        sig = _sig(hours_ago=1, match_time="2026-07-20T23:41:00")
        assert audit_engine._past_expiry(sig, NOW) is False

    def test_undatable_signal_is_not_kept_active_forever(self):
        assert audit_engine._past_expiry(_sig(hours_ago=1, match_time="garbage"), NOW) is True


class TestLeRepliTheSportsDBEstBorne:
    """TheSportsDB est le DERNIER étage de la chaîne : tout signal qu'ESPN ne
    couvre pas y tombe. Comme un échec laisse la ligne `active` jusqu'à
    EXPIRE_AFTER_H (36 h), chaque signal irrécupérable y consommait ~6
    requêtes sur un budget journalier de 150.

    Mesuré le 2026-09-03 : 150/150 dès 10:38, puis deux runs
    `AUDIT STÉRILE — 0 réglé sur 15 éligibles` — le budget brûlé par des
    matchs que personne ne peut régler (Kakkonen, Vtora Liga, U20 NSW)
    empêchait le règlement de matchs parfaitement réglables. C'est un
    gaspillage qui BLOQUE, pas seulement qui coûte.
    """

    def _sig(self, heures_apres_coup_denvoi):
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
        ko = now - timedelta(hours=heures_apres_coup_denvoi)
        return {"match_time": ko.isoformat()}, now

    def test_le_repli_est_tente_dans_la_fenetre(self):
        from core import audit_engine as ae
        sig, now = self._sig(ae.TSDB_RETRY_WINDOW_H - 1)
        assert ae._tsdb_encore_utile(sig, now)

    def test_le_repli_decroche_passe_la_fenetre(self):
        from core import audit_engine as ae
        sig, now = self._sig(ae.TSDB_RETRY_WINDOW_H + 1)
        assert not ae._tsdb_encore_utile(sig, now)

    def test_un_signal_indatable_garde_son_repli(self):
        """Refuser une voie de règlement sur une simple absence de
        `match_time` transformerait un trou de données en perte sèche."""
        from datetime import datetime, timezone
        from core import audit_engine as ae
        now = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
        assert ae._tsdb_encore_utile({}, now)
        assert ae._tsdb_encore_utile({"match_time": "pas une date"}, now)

    def test_la_fenetre_reste_sous_lexpiration(self):
        """Au-dessus d'EXPIRE_AFTER_H le réglage n'aurait aucun effet : la
        ligne serait déjà terminale avant que le repli ne décroche."""
        from core import audit_engine as ae
        assert 0 < ae.TSDB_RETRY_WINDOW_H < ae.EXPIRE_AFTER_H

    def test_couper_le_repli_ne_coupe_pas_espn(self):
        """La garantie qui rend ce compromis acceptable : on ne perd AUCUNE
        voie de règlement, seulement des requêtes gaspillées. ESPN (large,
        mesuré à 22/200) continue jusqu'à l'expiration."""
        from core import score_sources as ss
        appels = []
        ss.fetch_score.__globals__["result_from_espn"] = (
            lambda m, s, d, t="": appels.append("espn") or None)
        ss.fetch_score.__globals__["result_from_thesportsdb"] = (
            lambda m, s, d: appels.append("tsdb") or None)
        try:
            assert ss.fetch_score("A vs B", "soccer", "2026-09-04", tsdb_ok=False) is None
            assert appels == ["espn"], f"voies appelées : {appels}"
            appels.clear()
            assert ss.fetch_score("A vs B", "soccer", "2026-09-04", tsdb_ok=True) is None
            assert appels == ["espn", "tsdb"], f"voies appelées : {appels}"
        finally:
            import importlib
            importlib.reload(ss)
