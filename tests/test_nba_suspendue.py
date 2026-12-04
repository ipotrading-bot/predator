"""
tests/test_nba_suspendue.py — la NBA est SUSPENDUE, pas retirée (2026-12-04).

Instruction opérateur du 2026-12-04 (règle 11) : « suspendre NBA pour 1 mois
car il perd toujours trop… demander réactivation le 2 janvier 2027 », puis
« ne plus utiliser les tokens OddsAPI pour NBA, réallouer aux autres sports ».

Ce que ces tests tiennent :
  1. UN registre (`core.odds_api.LIGUES_SUSPENDUES`) porte la décision et sa
     date ; l'achat, le poids des jours, le fantôme et la question en sont
     DÉRIVÉS (règle 6) ;
  2. une ligue suspendue ne coûte RIEN : ni pré-vol, ni achat ;
  3. un signal NBA qui serait parti est fantôme `nba_suspendue` — les autres
     raisons gardent la leur, les autres baskets ne bougent pas ;
  4. rien ne se rouvre seul : à la date de revue, UNE question sur Telegram.
"""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import core.odds_api as oa
import run_engine as eng
from core.revues import dates_de_revue
from core.scan_windows import _WINDOWS, weekday_weight

SCAN = "2026-12-05T10:00:00+00:00"
CLE = "basketball_nba"


def _sig(sport="basketball", minutes=600, league="USA - NBA", **extra):
    mt = (datetime.fromisoformat(SCAN) + timedelta(minutes=minutes)).isoformat()
    d = {"match": "A vs B", "sport": sport, "league": league, "edge_pct": 3.0,
         "scanned_at": SCAN, "match_time": mt, "match_id": "m1", "market_key": "totals",
         "status": "active", "sharp_prob": 0.54, "executable_odd": 1.93}
    d.update(extra)
    return d


class _Resp:
    def __init__(self, payload):
        self._payload, self.status_code = payload, 200
        self.headers = {"x-requests-remaining": "400", "x-requests-used": "100"}

    def json(self):
        return self._payload


def _wire(monkeypatch):
    """Stubbe requests.get : toute ligue a un match, chaque appel est noté."""
    calls = {"events": [], "odds": []}

    def fake_get(url, params=None, timeout=None):
        if url.rstrip("/").endswith("/sports"):
            return _Resp([])
        cle = url.split("/sports/")[1].split("/")[0]
        if "/events" in url:
            calls["events"].append(cle)
            return _Resp([{"id": "e1"}])
        calls["odds"].append(cle)
        return _Resp([])

    monkeypatch.setattr(oa.requests, "get", fake_get)
    return calls


@pytest.fixture(autouse=True)
def _pool_neuf():
    oa.reset_pool()
    yield
    oa.reset_pool()


class TestRegistre:
    def test_la_nba_est_suspendue_et_reste_un_sport_du_moteur(self):
        """Suspendue ≠ retirée : la clé reste dans SPORT_KEYS (Kelly, seuil,
        affichage, règlement), et n'est pas dans LIGUES_RETIREES."""
        assert CLE in oa.LIGUES_SUSPENDUES
        assert CLE in oa.SPORT_KEYS
        assert not set(oa.LIGUES_SUSPENDUES) & set(oa.LIGUES_RETIREES)

    def test_chaque_fiche_porte_sa_date_de_revue(self):
        for cle, fiche in oa.LIGUES_SUSPENDUES.items():
            assert cle in oa.SPORT_KEYS, cle
            assert fiche["libelle"] and fiche["motif"], cle
            assert date.fromisoformat(fiche["revue"]) > date.fromisoformat(fiche["depuis"]), cle

    def test_la_decision_du_04_12(self):
        fiche = oa.LIGUES_SUSPENDUES[CLE]
        assert (fiche["depuis"], fiche["revue"]) == ("2026-12-04", "2027-01-02")
        assert "décision opérateur" in fiche["motif"]

    def test_la_date_de_revue_est_lue_par_ops_revues(self):
        """La date vit dans la fiche ET dans le commentaire que `ops.py
        revues` lit : les deux doivent dire la même chose."""
        source = Path(oa.__file__).read_text(encoding="utf-8")
        vues = {d.isoformat() for d, _no, _ligne in dates_de_revue(source)}
        for cle, fiche in oa.LIGUES_SUSPENDUES.items():
            assert fiche["revue"] in vues, cle

    def test_hors_achat_reunit_les_deux_registres(self):
        assert oa.ligues_hors_achat() == frozenset(oa.LIGUES_RETIREES) | frozenset(oa.LIGUES_SUSPENDUES)


class TestAchat:
    def test_une_ligue_suspendue_ne_coute_aucun_appel(self, monkeypatch):
        calls = _wire(monkeypatch)
        oa.fetch_odds(api_key="k", hours_ahead=24,
                      sport_keys={CLE: "basketball", "icehockey_nhl": "hockey"})
        assert CLE not in calls["events"] and CLE not in calls["odds"]
        assert calls["odds"] == ["icehockey_nhl"]      # les autres s'achètent comme avant

    def test_la_levee_tient_au_registre(self, monkeypatch):
        calls = _wire(monkeypatch)
        monkeypatch.setattr(oa, "LIGUES_SUSPENDUES", {})
        oa.fetch_odds(api_key="k", hours_ahead=24, sport_keys={CLE: "basketball"})
        assert calls["odds"] == [CLE]

    def test_une_ligue_suspendue_ne_pese_rien_dans_le_jour(self, monkeypatch):
        """Ses fenêtres ne créent plus de demande : l'allocation du jour va
        aux ligues encore achetées."""
        assert CLE in _WINDOWS
        suspendue = [weekday_weight(d) for d in range(7)]
        monkeypatch.setattr(oa, "LIGUES_SUSPENDUES", {})
        ouverte = [weekday_weight(d) for d in range(7)]
        assert all(s < o for s, o in zip(suspendue, ouverte))


class TestFantome:
    def test_le_drapeau_est_derive_du_registre(self):
        assert eng.NBA_SUSPENDUE is (CLE in oa.LIGUES_SUSPENDUES) is True
        assert eng._LIGUES_SUSPENDUES is oa.LIGUES_SUSPENDUES

    def test_un_signal_nba_qui_serait_parti_est_fantome(self):
        for ligue in ("NBA", "USA - NBA"):
            for minutes in (240, 600, 1400):      # 2-6 h, et au-delà (rouverte le 12-01)
                assert eng._shadow_reason(_sig(minutes=minutes, league=ligue)) == "nba_suspendue"

    def test_la_bande_de_cote_ne_fait_pas_exception(self):
        """Sous T-2h, une cote 1,50-1,75 reste recommandée (BANDE_COTE_PROPOSEE)
        — pas la NBA suspendue."""
        dans_bande = _sig("soccer", minutes=60, league="Spain - LaLiga", executable_odd=1.65)
        assert eng._shadow_reason(dans_bande) is None
        assert eng._shadow_reason(_sig(minutes=60, executable_odd=1.65)) == "nba_suspendue"

    def test_les_autres_raisons_gardent_la_leur(self):
        """`nba_suspendue` passe en DERNIER : ses lignes sont exactement « ce
        qui serait parti », la mesure à lire le jour de la revue."""
        assert eng._shadow_reason(_sig(minutes=60)) == "t_minus_2h"
        assert eng._shadow_reason(_sig(minutes=1500)) == "hors_zone_haute"
        assert eng._shadow_reason(_sig(**{eng._CLE_PLAFOND: True})) == "plafond_edge"
        assert eng._shadow_reason(_sig(**{eng._CLE_REFUS: "sous_seuil"})) == "sous_seuil"

    def test_les_autres_baskets_et_les_autres_sports_ne_bougent_pas(self):
        assert eng._shadow_reason(_sig("euroleague_basketball", minutes=240,
                                       league="Basketball Euroleague")) is None
        assert eng._shadow_reason(_sig(minutes=240, league="Spain - Liga ACB")) is None
        assert eng._shadow_reason(_sig(minutes=240, league="WNBA")) is None
        for sport in ("soccer", "tennis", "hockey", "americanfootball"):
            assert eng._shadow_reason(_sig(sport, league="x")) is None

    def test_la_levee_rend_les_paris(self, monkeypatch):
        monkeypatch.setattr(eng, "NBA_SUSPENDUE", False)
        assert eng._shadow_reason(_sig(minutes=240)) is None
        assert eng._shadow_reason(_sig(minutes=600)) is None      # réouverture du 12-01 intacte

    def test_au_retour_les_fantomes_encore_actifs_sont_promus(self):
        """Promouvable pour le RETOUR seulement : tant que la suspension
        tient, aucun signal NBA n'arrive sans raison de fantôme."""
        assert eng._RAISON_NBA_SUSPENDUE in eng._RAISONS_PROMOUVABLES


class TestQuestionDeReactivation:
    """« Demander réactivation le 2 janvier 2027 » : une question, une fois.
    Rien ne se rouvre seul."""

    @staticmethod
    def _le(jour: str) -> datetime:
        return datetime.fromisoformat(jour).replace(tzinfo=timezone.utc)

    def test_rien_avant_la_date(self):
        assert eng._reactivations_dues(self._le("2026-12-05")) == []
        assert eng._reactivations_dues(self._le("2027-01-01T23:59:00")) == []

    def test_due_le_jour_dit_et_apres(self):
        for jour in ("2027-01-02", "2027-01-02T06:11:00", "2027-02-10"):
            assert [c for c, _ in eng._reactivations_dues(self._le(jour))] == [CLE]

    def test_une_question_datee_qui_ne_se_repete_pas(self, monkeypatch):
        envois = []
        monkeypatch.setattr(eng, "_alert_once",
                            lambda sb, key, text, ttl_h=None: envois.append((key, text, ttl_h)))
        eng._demander_reactivation(object(), self._le("2027-01-02T06:11:00"))
        assert len(envois) == 1
        cle, texte, ttl = envois[0]
        assert cle == "alert_reactivation_basketball_nba_2027-01-02"
        assert "NBA" in texte and "2026-12-04" in texte and texte.endswith("?")
        assert ttl >= 24 * 365                    # pas le TTL de 6 h des pannes

    def test_silence_avant_la_date_et_sans_base(self, monkeypatch):
        envois = []
        monkeypatch.setattr(eng, "_alert_once", lambda *a, **k: envois.append(a))
        eng._demander_reactivation(object(), self._le("2026-12-20"))
        eng._demander_reactivation(None, self._le("2027-01-02"))
        assert envois == []

    def test_la_question_ne_rouvre_rien(self, monkeypatch):
        monkeypatch.setattr(eng, "_alert_once", lambda *a, **k: True)
        eng._demander_reactivation(object(), self._le("2027-01-05"))
        assert CLE in oa.LIGUES_SUSPENDUES and eng.NBA_SUSPENDUE is True
