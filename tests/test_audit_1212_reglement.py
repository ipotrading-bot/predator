"""Gardiens des correctifs de la relecture du règlement (2026-12-12).

Chaque test échoue sans son correctif :
  - MLB statsapi rendait le score d'un AUTRE match de la série (lendemain
    lu en retard, veille quand le match du jour est reporté) ;
  - la relance du ledger cherchait sans date et réglait sur une revanche ;
  - une issue UNKNOWN était écrite `settled`, donc terminale ;
  - une exception sur une ligne tuait tout l'audit ;
  - TheSportsDB réglait le football sur le score après prolongation ;
  - ESPN réglait un abandon ou un forfait de tennis comme un match joué ;
  - un nom vide chez la source valait joker (MLB, TheSportsDB) ;
  - l'alerte d'audit stérile citait api-sports, retirée.

Purs : aucun réseau, aucune base (`_get_json` et le client sont factices).
"""
from __future__ import annotations

import pytest

from core import audit_engine, relance_expires, settlement
from core import score_sources as ss


@pytest.fixture(autouse=True)
def _caches_neufs():
    ss.reset_cache()
    yield
    ss.reset_cache()


# ── (1) MLB : le match du signal, pas un autre de la série ────────────

YANKEES = "New York Yankees vs Boston Red Sox"


def _jeu(pk, game_date, hs, as_, etat="Final", home="New York Yankees",
         away="Boston Red Sox"):
    return {"gamePk": pk, "gameDate": game_date, "status": {"abstractGameState": etat},
            "teams": {"home": {"team": {"name": home}, "score": hs},
                      "away": {"team": {"name": away}, "score": as_}}}


def _statsapi(par_jour_local: dict):
    """_get_json factice : `date=AAAA-MM-JJ` (jour LOCAL) → les matchs du jour."""
    def fake(url, bucket, budget, source=None):
        for jour, jeux in par_jour_local.items():
            if f"date={jour}" in url:
                return {"dates": [{"games": jeux}]}
        return {"dates": []}
    return fake


class TestMLBDateDuMatch:
    def test_le_match_du_lendemain_de_la_serie_ne_regle_pas_le_signal(self, monkeypatch):
        """Signal 2026-09-12T01:05Z (soirée du 11 à New York), réglé en
        retard : le match du 12 local est déjà Final. Il réglait 9-1 au lieu
        de 2-3."""
        monkeypatch.setattr(ss, "_get_json", _statsapi({
            "2026-09-11": [_jeu(1, "2026-09-12T01:05:00Z", 2, 3)],
            "2026-09-12": [_jeu(2, "2026-09-12T23:05:00Z", 9, 1)],
        }))
        r = ss.result_from_mlb(YANKEES, "2026-09-12", "2026-09-12T01:05:00+00:00")
        assert (r["home_score"], r["away_score"]) == (2, 3)

    def test_le_match_du_jour_reporte_ne_se_regle_pas_sur_la_veille(self, monkeypatch):
        """Match du jour reporté, veille Final : il réglait 7-0."""
        monkeypatch.setattr(ss, "_get_json", _statsapi({
            "2026-09-11": [_jeu(1, "2026-09-11T23:05:00Z", 7, 0)],
            "2026-09-12": [_jeu(2, "2026-09-12T23:05:00Z", None, None, etat="Preview")],
        }))
        r = ss.result_from_mlb(YANKEES, "2026-09-12", "2026-09-12T23:05:00+00:00")
        assert r == {"completed": False, "source": "mlb_statsapi"}

    def test_statsapi_fait_foi_la_chaine_ne_continue_pas(self, monkeypatch):
        """Sans cet arrêt, ESPN (fenêtre de 3 jours) réglait sur la veille."""
        monkeypatch.setattr(ss, "result_from_mlb",
                            lambda *a: {"completed": False, "source": "mlb_statsapi"})
        appels = []
        for nom in ("result_from_espn", "result_from_livescore",
                    "result_from_365scores", "result_from_thesportsdb"):
            monkeypatch.setattr(ss, nom, lambda *a, _n=nom: appels.append(_n) or {
                "home_score": 7, "away_score": 0, "completed": True, "source": _n})
        assert ss.fetch_score(YANKEES, "baseball", "2026-09-12",
                              match_time="2026-09-12T23:05:00+00:00") is None
        assert appels == []

    def test_sans_heure_le_jour_utc_decide(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", _statsapi({
            "2026-09-11": [_jeu(1, "2026-09-11T23:05:00Z", 7, 0)],
            "2026-09-12": [_jeu(2, "2026-09-12T23:05:00Z", 4, 4)],
        }))
        r = ss.result_from_mlb(YANKEES, "2026-09-11")
        assert (r["home_score"], r["away_score"]) == (7, 0)

    def test_le_reglement_transmet_le_coup_denvoi(self, monkeypatch):
        vus = {}
        monkeypatch.setattr(settlement, "fetch_score",
                            lambda *a, **k: vus.update(k) or None)
        sig = {"id": 1, "match": YANKEES, "sport": "baseball",
               "match_time": "2026-09-12T01:05:00+00:00", "market_key": "h2h"}
        assert settlement.settle_signal(None, sig, "2026-09-13T00:00:00+00:00") is False
        assert vus.get("match_time") == "2026-09-12T01:05:00+00:00"


# ── (9) Nom vide chez la source ───────────────────────────────────────

class TestNomVideNestPasUnJoker:
    def test_mlb(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", _statsapi({
            "2026-09-12": [_jeu(1, "2026-09-12T23:05:00Z", 5, 0, home="")]}))
        assert ss.result_from_mlb(YANKEES, "2026-09-12", "2026-09-12T23:05:00Z") is None

    def test_thesportsdb(self):
        ev = {"intHomeScore": "5", "intAwayScore": "0", "strStatus": "FT",
              "dateEvent": "2026-09-12", "strHomeTeam": "", "strAwayTeam": "Beta FC"}
        assert ss._tsdb_event_ok(ev, "Alpha FC", "Beta FC", ["2026-09-12"], "soccer") is False


# ── (5) TheSportsDB : pas de score après prolongation au football ─────

class TestTheSportsDBProlongation:
    def _ev(self, statut):
        return {"intHomeScore": "2", "intAwayScore": "1", "strStatus": statut,
                "dateEvent": "2026-09-12", "strHomeTeam": "Alpha FC",
                "strAwayTeam": "Beta FC"}

    @pytest.mark.parametrize("statut", ["AET", "PEN"])
    def test_le_football_refuse(self, statut):
        assert ss._tsdb_event_ok(self._ev(statut), "Alpha FC", "Beta FC",
                                 ["2026-09-12"], "soccer") is False

    def test_le_temps_reglementaire_regle_toujours(self):
        assert ss._tsdb_event_ok(self._ev("FT"), "Alpha FC", "Beta FC",
                                 ["2026-09-12"], "soccer") is True

    def test_le_hockey_garde_la_prolongation(self):
        assert ss._tsdb_event_ok(self._ev("AET"), "Alpha FC", "Beta FC",
                                 ["2026-09-12"], "hockey") is True


# ── (6) ESPN : abandon et forfait ne se règlent pas ───────────────────

def _tennis(nom_statut):
    return {"id": "t", "competitions": [{
        "id": "c1", "status": {"type": {"completed": True, "state": "post",
                                        "name": nom_statut}},
        "competitors": [
            {"athlete": {"displayName": "Ann Alpha"}, "winner": True,
             "linescores": [{"value": 6}, {"value": 2}]},
            {"athlete": {"displayName": "Bea Beta"}, "winner": False,
             "linescores": [{"value": 2}, {"value": 2}]}]}]}


class TestESPNStatutsTermines:
    @pytest.mark.parametrize("statut", ["STATUS_RETIRED", "STATUS_WALKOVER",
                                        "STATUS_CANCELED", "STATUS_INCONNU"])
    def test_un_match_non_joue_jusquau_bout_ne_regle_pas(self, statut):
        assert ss._espn_candidat(_tennis(statut), "Ann Alpha", "Bea Beta") is None

    def test_un_match_joue_regle(self):
        assert ss._espn_candidat(_tennis("STATUS_FINAL"), "Ann Alpha", "Bea Beta")[:2] == (1, 0)


# ── (3) UNKNOWN n'est pas terminal ────────────────────────────────────

class TestUnknownNestPasEcrit:
    def test_une_issue_indecidable_laisse_la_ligne_en_letat(self, monkeypatch):
        ecrits = []
        monkeypatch.setattr(settlement, "fetch_match_result",
                            lambda *a, **k: {"home_score": 13, "away_score": 11,
                                             "completed": True})
        monkeypatch.setattr(settlement, "update_signal_fields",
                            lambda *a, **k: ecrits.append("signal") or True)
        monkeypatch.setattr(settlement, "log_to_ledger",
                            lambda *a, **k: ecrits.append("ledger"))
        # Total tennis sans décompte des jeux : UNKNOWN.
        sig = {"id": 9, "match": "Ann Alpha vs Bea Beta", "sport": "tennis",
               "market_key": "totals_under", "selection_name": "Under 22.5",
               "xbet_odd": 1.9, "pinnacle_price": 1.85,
               "match_time": "2026-09-12T10:00:00+00:00"}
        assert settlement.settle_signal(None, sig, "2026-09-12T20:00:00+00:00") is False
        assert ecrits == []

    def test_une_cote_nulle_ne_fait_pas_tomber_le_reglement(self, monkeypatch):
        """xbet_odd est nullable : la ligne de log divisait None."""
        monkeypatch.setattr(settlement, "fetch_match_result",
                            lambda *a, **k: {"home_score": 2, "away_score": 0,
                                             "completed": True})
        monkeypatch.setattr(settlement, "update_signal_fields", lambda *a, **k: True)
        monkeypatch.setattr(settlement, "log_to_ledger", lambda *a, **k: None)
        sig = {"id": 9, "match": "Alpha FC vs Beta FC", "sport": "soccer",
               "market_key": "h2h", "selection_name": "Alpha FC",
               "xbet_odd": None, "pinnacle_price": 1.85,
               "match_time": "2026-09-12T10:00:00+00:00"}
        assert settlement.settle_signal(None, sig, "2026-09-12T20:00:00+00:00") is True


# ── (4) Une ligne malade ne tue pas l'audit ───────────────────────────

class TestUneLigneMaladeNeTuePasLAudit:
    def test_les_autres_lignes_et_la_suite_de_laudit_passent(self, monkeypatch):
        sigs = [{"id": 1, "match": "A vs B"}, {"id": 2, "match": "C vs D"}]
        suite = []

        def audit_one(sb, sig, budget, now):
            if sig["id"] == 1:
                raise TypeError("unsupported operand type(s) for /: 'NoneType' and 'float'")
            return "settled"

        monkeypatch.setattr(audit_engine, "get_db", lambda write=True: object())
        monkeypatch.setattr(audit_engine, "fetch_pending", lambda sb: list(sigs))
        monkeypatch.setattr(audit_engine, "audit_one", audit_one)
        monkeypatch.setattr(audit_engine, "_relancer_expires",
                            lambda sb: suite.append("relance") or {})
        monkeypatch.setattr(audit_engine, "_effacer_marqueur_sterile", lambda sb: None)
        monkeypatch.setattr(audit_engine, "_telegram_de_l_audit",
                            lambda sb, debut: suite.append("telegram"))
        monkeypatch.setattr(audit_engine, "_apprendre_et_entretenir",
                            lambda sb: suite.append("apprentissage"))
        monkeypatch.setattr(audit_engine, "_terminer_run",
                            lambda verdict, contexte="": suite.append("contrat"))
        audit_engine.run()
        assert suite == ["relance", "telegram", "apprentissage", "contrat"]


# ── (2) La relance du ledger exige la date du match ───────────────────

class _Res:
    def __init__(self, data):
        self.data = data


class _Table:
    def __init__(self, base, nom):
        self.base, self.nom = base, nom

    def __getattr__(self, _):
        return lambda *a, **k: self

    def update(self, patch):
        self.base.updates.append(patch)
        return self

    def execute(self):
        if self.nom == "ai_learning_ledger":
            return _Res(list(self.base.ledger))
        if self.nom == "signals_archive":
            return _Res(list(self.base.archive))
        if self.nom == "meta":
            return _Res([{"value": "0"}])
        return _Res([])


class _DB:
    def __init__(self, ledger, archive=()):
        self.ledger, self.archive, self.updates = list(ledger), list(archive), []

    def table(self, nom):
        return _Table(self, nom)


LIGNE = {"id": "l1", "signal_id": 777, "match": "Boston Celtics vs Miami Heat",
         "sport": "basketball", "market_type": "h2h", "selection": "Miami Heat"}


class TestRelanceDatee:
    def test_sans_coup_denvoi_retrouve_rien_nest_cherche(self, monkeypatch):
        """La vieille ligne recevait le résultat de la revanche d'hier."""
        appels = []
        monkeypatch.setattr(relance_expires, "fetch_match_result",
                            lambda *a, **k: appels.append(a) or {
                                "home_score": 110, "away_score": 100, "completed": True})
        faits = relance_expires.relancer(_DB([LIGNE]), budget=2)
        assert appels == [] and faits["ledger"] == 0 and faits["sans_date"] == 1

    def test_la_recherche_porte_la_date_du_signal_archive(self, monkeypatch):
        vus = []
        monkeypatch.setattr(relance_expires, "fetch_match_result",
                            lambda *a, **k: vus.append((a, k)) or None)
        db = _DB([LIGNE], archive=[{"id": 777, "match_time": "2026-10-30T23:30:00+00:00"}])
        relance_expires.relancer(db, budget=2)
        (args, kw), = vus
        assert args[2] == "2026-10-30"
        assert kw["match_time"] == "2026-10-30T23:30:00+00:00"


# ── (8) Rattrapage manuel : la date du fichier doit être celle du match ─

class TestRattrapageManuelDate:
    @pytest.fixture
    def score_du_jour(self, monkeypatch):
        import importlib.util
        from pathlib import Path
        # Le script charge les credentials à l'import : neutralisé ici.
        monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
        chemin = Path(__file__).resolve().parent.parent / "scripts" / "backfill_expired_results.py"
        spec = importlib.util.spec_from_file_location("backfill_expired_results", chemin)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod._score_du_jour

    def test_meme_affiche_autre_jour_refusee(self, score_du_jour):
        scores = {"A vs B": [1, 0, "2026-09-23", "x"]}
        assert score_du_jour(scores, "A vs B", "2026-09-24T19:00:00+00:00") == (None, "autre_date")

    def test_meme_jour_accepte(self, score_du_jour):
        scores = {"A vs B": [1, 0, "2026-09-23", "x"]}
        assert score_du_jour(scores, "A vs B", "2026-09-23T19:00:00+00:00")[0] == [1, 0, "2026-09-23", "x"]

    def test_sans_date_connue_refuse(self, score_du_jour):
        scores = {"A vs B": [1, 0, "2026-09-23", "x"]}
        assert score_du_jour(scores, "A vs B", None) == (None, "sans_date")


# ── (10) L'alerte d'audit stérile ne cite plus api-sports ─────────────

def test_lalerte_sterile_nomme_les_vraies_sources(monkeypatch):
    envoyes = []
    import core.telegram_bilan as tb
    monkeypatch.setattr(tb, "envoyer", lambda msg: envoyes.append(msg))

    class _Meta:
        def __getattr__(self, _):
            return lambda *a, **k: self

    class _SB:
        def table(self, nom):
            return _Meta()

    audit_engine._signaler_audit_sterile(_SB(), {"settled": 0, "skipped": 3}, 3)
    assert envoyes and "api-sports" not in envoyes[0]
    for source in ("ESPN", "LiveScore", "365scores", "TheSportsDB"):
        assert source in envoyes[0]


# ── Audit stérile : les sources ont-elles répondu ? ───────────────────

class _RepJSON:
    def __init__(self):
        self._b = b'{"events": []}'

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestLAuditSterileDistingueLesSourcesMuettes:
    """Le 2026-12-03, six audits rouges et six alertes Telegram pour deux
    recommandés que LiveScore et 365scores rendaient — en double, ou sous un
    alias ambigu. Les sources répondaient ; rien n'était en panne."""

    @pytest.fixture
    def harnais(self, monkeypatch):
        import logging
        import core.telegram_bilan as tb

        etat = {"alertes": [], "warnings": [], "scenario": []}
        monkeypatch.setattr(tb, "envoyer", lambda msg: etat["alertes"].append(msg))
        monkeypatch.setattr(ss.daily_quota, "spent", lambda b: 0)
        monkeypatch.setattr(ss.daily_quota, "add", lambda b, n: None)

        def urlopen(req, timeout=None):
            if etat["scenario"].pop(0) == "echec":
                raise OSError("HTTP Error 403: Forbidden")
            return _RepJSON()
        monkeypatch.setattr(ss.urllib.request, "urlopen", urlopen)

        def audit_one(sb, sig, budget, now):
            # Chaque ligne fait une requête de score par le vrai `_get_json`.
            ss._get_json(f"https://scores.example/{sig['id']}", "test_bucket", 10)
            return "skipped"

        class _SB:
            def table(self, _n):
                return self

            def __getattr__(self, _):
                return lambda *a, **k: self

        pending = [{"id": 1, "match": "A vs B"}, {"id": 2, "match": "C vs D"}]
        monkeypatch.setattr(audit_engine, "get_db", lambda write=True: _SB())
        monkeypatch.setattr(audit_engine, "fetch_pending", lambda sb: list(pending))
        monkeypatch.setattr(audit_engine, "audit_one", audit_one)
        monkeypatch.setattr(audit_engine, "_relancer_expires", lambda sb: {})
        monkeypatch.setattr(audit_engine, "_telegram_de_l_audit", lambda sb, debut: None)
        monkeypatch.setattr(audit_engine, "_apprendre_et_entretenir", lambda sb: None)

        class _H(logging.Handler):
            def emit(self, rec):
                if rec.levelno == logging.WARNING:
                    etat["warnings"].append(rec.getMessage())
        h = _H()
        logging.getLogger("AUDIT").addHandler(h)
        yield etat
        logging.getLogger("AUDIT").removeHandler(h)
        ss.remettre_requetes_a_zero()

    def test_sources_muettes_rouge_et_alerte(self, harnais):
        harnais["scenario"][:] = ["echec", "echec"]
        with pytest.raises(SystemExit):
            audit_engine.run()
        assert len(harnais["alertes"]) == 1

    def test_un_echec_parmi_des_reponses_reste_rouge(self, harnais):
        harnais["scenario"][:] = ["ok", "echec"]
        with pytest.raises(SystemExit):
            audit_engine.run()
        assert len(harnais["alertes"]) == 1

    def test_reponses_seules_vert_sans_alerte_avec_le_warning(self, harnais):
        harnais["scenario"][:] = ["ok", "ok"]
        audit_engine.run()                     # ne lève pas
        assert harnais["alertes"] == []
        assert any("les sources ont répondu (2 réponses, 0 échec)" in w
                   for w in harnais["warnings"])

    def test_aucune_requete_reste_rouge(self, harnais, monkeypatch):
        monkeypatch.setattr(audit_engine, "audit_one", lambda *a: "skipped")
        with pytest.raises(SystemExit):
            audit_engine.run()
        assert len(harnais["alertes"]) == 1

    def test_le_compteur_repart_de_zero_a_chaque_run(self, harnais):
        harnais["scenario"][:] = ["echec", "echec"]
        with pytest.raises(SystemExit):
            audit_engine.run()
        harnais["scenario"][:] = ["ok", "ok"]
        audit_engine.run()                     # l'échec du run précédent ne compte plus
        assert len(harnais["alertes"]) == 1

    def test_le_compteur_se_lit_et_se_remet_a_zero(self, monkeypatch):
        monkeypatch.setattr(ss.daily_quota, "spent", lambda b: 99)
        ss.remettre_requetes_a_zero()
        ss._get_json("https://x/y", "test_bucket", 10)      # budget atteint = échec
        assert ss.requetes_du_run() == {"reponses": 0, "echecs": 1}
        ss.remettre_requetes_a_zero()
        assert ss.requetes_du_run() == {"reponses": 0, "echecs": 0}


def test_le_contrat_ne_sort_vert_que_sur_preuve():
    from core.run_contract import verdict_de_fin
    assert verdict_de_fin(settlement_eligible=2, settlement_regles=0) is not None
    assert verdict_de_fin(settlement_eligible=2, settlement_regles=0,
                          settlement_sources_ont_repondu=True) is None
