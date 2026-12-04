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

    def test_aucune_autre_ligue_tant_que_le_fantome_est_propre_a_la_nba(self):
        """Le registre coupe l'ACHAT de n'importe quelle clé, mais l'ENVOI
        n'est arrêté que pour la NBA (`NBA_SUSPENDUE`, par libellé de ligue).
        Une autre clé ici = une ligue qu'on croit suspendue et dont les paris
        partent encore par les sources gratuites. Généraliser le fantôme
        d'abord, puis élargir ce test."""
        assert set(oa.LIGUES_SUSPENDUES) <= {CLE}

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


class _Meta:
    """Faux client : une table `meta` en mémoire, lectures et écritures notées."""

    def __init__(self, panne_lecture=False):
        self.lignes: dict = {}
        self.panne_lecture = panne_lecture

    def table(self, _t):
        sb = self

        class _Q:
            def __init__(self):
                self.cle, self.payload = None, None

            def select(self, _cols):
                return self

            def eq(self, _col, val):
                self.cle = val
                return self

            def limit(self, _n):
                return self

            def upsert(self, payload, on_conflict=None):
                self.payload = payload
                return self

            def execute(self):
                if self.payload is not None:
                    sb.lignes[self.payload["key"]] = self.payload["value"]
                    return type("R", (), {"data": [self.payload]})()
                if sb.panne_lecture:
                    raise RuntimeError("connection reset")
                v = sb.lignes.get(self.cle)
                return type("R", (), {"data": [{"value": v}] if v is not None else []})()

        return _Q()


class TestQuestionDeReactivation:
    """« Demander réactivation le 2 janvier 2027 » : une question, une fois,
    et jamais perdue. Rien ne se rouvre seul."""

    CLE_META = "alert_reactivation_basketball_nba_2027-01-02"

    @staticmethod
    def _le(jour: str) -> datetime:
        return datetime.fromisoformat(jour).replace(tzinfo=timezone.utc)

    @staticmethod
    def _telegram(monkeypatch, ok=True):
        envois = []
        monkeypatch.setattr(eng, "_telegram", lambda t: (envois.append(t), ok)[1])
        return envois

    def test_rien_avant_la_date(self):
        assert eng._reactivations_dues(self._le("2026-12-05")) == []
        assert eng._reactivations_dues(self._le("2027-01-01T23:59:00")) == []

    def test_due_le_jour_dit_et_apres(self):
        for jour in ("2027-01-02", "2027-01-02T06:11:00", "2027-02-10"):
            assert [c for c, _ in eng._reactivations_dues(self._le(jour))] == [CLE]

    def test_la_question_part_une_fois(self, monkeypatch):
        envois, sb = self._telegram(monkeypatch), _Meta()
        for jour in ("2027-01-02T06:11:00", "2027-01-02T09:11:00", "2027-01-09T06:11:00"):
            eng._demander_reactivation(sb, self._le(jour))
        assert len(envois) == 1
        assert "NBA" in envois[0] and "2026-12-04" in envois[0] and envois[0].endswith("?")
        assert sb.lignes[self.CLE_META]

    def test_un_envoi_refuse_ne_perd_pas_la_question(self, monkeypatch):
        """`_alert_once` pose son horodatage même quand Telegram refuse : pour
        une question posée une seule fois, ce serait la perdre pour de bon."""
        sb = _Meta()
        refuses = self._telegram(monkeypatch, ok=False)
        eng._demander_reactivation(sb, self._le("2027-01-02T06:11:00"))
        assert len(refuses) == 1 and self.CLE_META not in sb.lignes
        recus = self._telegram(monkeypatch, ok=True)
        eng._demander_reactivation(sb, self._le("2027-01-02T09:11:00"))
        assert len(recus) == 1 and sb.lignes[self.CLE_META]

    def test_silence_avant_la_date_sans_base_et_base_muette(self, monkeypatch):
        envois = self._telegram(monkeypatch)
        eng._demander_reactivation(_Meta(), self._le("2026-12-20"))
        eng._demander_reactivation(None, self._le("2027-01-02"))
        eng._demander_reactivation(_Meta(panne_lecture=True), self._le("2027-01-02"))
        assert envois == []

    def test_la_question_ne_rouvre_rien(self, monkeypatch):
        self._telegram(monkeypatch)
        eng._demander_reactivation(_Meta(), self._le("2027-01-05"))
        assert CLE in oa.LIGUES_SUSPENDUES and eng.NBA_SUSPENDUE is True

    def test_la_question_est_branchee_dans_le_scan_standard(self):
        """Hors du bloc OddsAPI (elle doit partir un jour de pool mort) et
        jamais en reprice."""
        import inspect
        src = inspect.getsource(eng.run)
        appel = src.index("_demander_reactivation(sb, now)")
        assert src.rindex("if not REPRICE:", 0, appel) > src.rfind("if ODDS_API_ENABLED", 0, appel)
        assert appel < src.index("if ODDS_API_ENABLED and not REPRICE:")

    def test_telegram_dit_si_le_message_est_parti(self, monkeypatch):
        monkeypatch.setattr(eng, "TELEGRAM_TOKEN", "")
        assert eng._telegram("x") is False
