"""Gardiens de la seconde vague du règlement (2026-12-13).

  - une ligne ENTIÈRE dont le total ou l'écart tombe pile sur la ligne est
    PUSH (le règlement le faisait déjà ; gardé pour qu'il le reste) ;
  - ESPN et LiveScore ne règlent plus sur le match d'un AUTRE jour entre
    les deux mêmes équipes (séries NHL/NBA, doublé AHL du week-end) quand
    le coup d'envoi du signal est connu — même défaut que la série MLB ;
  - la relance compte les lignes du ledger sans date et son curseur avance
    quand même ;
  - un échec de source pendant un FANTÔME ou pendant la RELANCE ne peint
    plus en rouge un audit dont les recommandés ont été servis.

Purs : aucun réseau, aucune base (`_get_json` et le client sont factices).
"""
from __future__ import annotations

import logging

import pytest

from core import audit_engine, relance_expires
from core import score_sources as ss
from core.settlement import determine_outcome


@pytest.fixture(autouse=True)
def _caches_neufs():
    ss.reset_cache()
    ss.remettre_requetes_a_zero()
    yield
    ss.reset_cache()
    ss.remettre_requetes_a_zero()


# ── A.1 Ligne entière : pile sur la ligne = PUSH ──────────────────────

class TestLigneEntiereRembourse:
    @pytest.mark.parametrize("marche, libelle", [
        ("totals_over", "Over 8"), ("totals_over", "Over 8.0"),
        ("totals_under", "Under 8"), ("totals_under", "Under 8.0")])
    def test_total_baseball_pile_sur_la_ligne(self, marche, libelle):
        assert determine_outcome("baseball", marche, libelle, "Yankees", "Red Sox",
                                 5, 3) == "PUSH"

    def test_un_point_de_plus_ou_de_moins_decide(self):
        assert determine_outcome("baseball", "totals_over", "Over 8", "A", "B", 5, 4) == "WIN"
        assert determine_outcome("baseball", "totals_under", "Under 8", "A", "B", 5, 4) == "LOSS"

    @pytest.mark.parametrize("marche, libelle, hs, as_", [
        ("spreads_home", "Yankees -2", 5, 3), ("spreads_away", "Red Sox +2", 5, 3)])
    def test_handicap_entier_pile_sur_la_ligne(self, marche, libelle, hs, as_):
        assert determine_outcome("baseball", marche, libelle, "Yankees", "Red Sox",
                                 hs, as_) == "PUSH"

    def test_total_tennis_entier_sur_le_decompte(self):
        assert determine_outcome("tennis", "totals_over", "Over 22", "A", "B", 1, 0,
                                 (12, 10)) == "PUSH"


# ── A.3 Garde de coup d'envoi : ESPN ──────────────────────────────────

BRUINS = "Boston Bruins vs New Jersey Devils"


def _nhl(eid, date, hs, as_, nom="STATUS_FINAL", termine=True):
    return {"id": eid, "date": date, "competitions": [{
        "id": eid, "date": date,
        "status": {"type": {"completed": termine, "state": "post" if termine else "pre",
                            "name": nom}},
        "competitors": [
            {"homeAway": "home", "team": {"displayName": "Boston Bruins"},
             "score": None if hs is None else str(hs)},
            {"homeAway": "away", "team": {"displayName": "New Jersey Devils"},
             "score": None if as_ is None else str(as_)}]}]}


def _espn(par_jour: dict):
    """_get_json factice : `dates=AAAAMMJJ` → les événements de ce jour."""
    def fake(url, bucket, budget, source=None):
        for jour, evs in par_jour.items():
            if f"dates={jour}&" in url:
                return {"events": evs}
        return {"events": []}
    return fake


class TestESPNCoupDEnvoi:
    def test_un_match_reporte_ne_se_regle_pas_sur_la_veille(self, monkeypatch):
        """Match du 12 reporté, celui du 11 (même affiche) terminé 4-1 : il
        réglait 4-1."""
        monkeypatch.setattr(ss, "_get_json", _espn({
            "20261211": [_nhl("a", "2026-12-11T00:00Z", 4, 1)],
            "20261212": [_nhl("b", "2026-12-12T00:00Z", None, None,
                              nom="STATUS_POSTPONED", termine=False)]}))
        assert ss.result_from_espn(BRUINS, "hockey", "2026-12-12",
                                   "2026-12-12T00:00:00+00:00") is None

    def test_le_match_du_coup_denvoi_est_retenu_parmi_deux_termines(self, monkeypatch):
        """Doublé à un jour d'écart : seul le match à l'heure du signal compte."""
        monkeypatch.setattr(ss, "_get_json", _espn({
            "20261211": [_nhl("a", "2026-12-11T00:00Z", 4, 1)],
            "20261212": [_nhl("b", "2026-12-12T00:00Z", 2, 3)]}))
        r = ss.result_from_espn(BRUINS, "hockey", "2026-12-12", "2026-12-12T00:00:00+00:00")
        assert (r["home_score"], r["away_score"]) == (2, 3)

    def test_deux_matchs_au_meme_creneau_restent_refuses(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", _espn({
            "20261212": [_nhl("a", "2026-12-12T00:00Z", 4, 1),
                         _nhl("b", "2026-12-12T04:00Z", 2, 3)]}))
        assert ss.result_from_espn(BRUINS, "hockey", "2026-12-12",
                                   "2026-12-12T00:00:00+00:00") is None

    def test_sans_heure_du_signal_le_contrat_davant(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", _espn({
            "20261211": [_nhl("a", "2026-12-11T00:00Z", 4, 1)]}))
        r = ss.result_from_espn(BRUINS, "hockey", "2026-12-12")
        assert (r["home_score"], r["away_score"]) == (4, 1)

    def test_sans_date_chez_la_source_le_contrat_davant(self, monkeypatch):
        ev = _nhl("a", None, 4, 1)
        monkeypatch.setattr(ss, "_get_json", _espn({"20261212": [ev]}))
        r = ss.result_from_espn(BRUINS, "hockey", "2026-12-12", "2026-12-12T00:00:00+00:00")
        assert (r["home_score"], r["away_score"]) == (4, 1)

    def test_le_tennis_garde_son_heure_pas_avant(self):
        """Match de tennis joué le lendemain de l'heure affichée : réglé."""
        ev = {"id": "t", "competitions": [{
            "id": "c1", "date": "2026-12-13T09:00Z",
            "status": {"type": {"completed": True, "state": "post", "name": "STATUS_FINAL"}},
            "competitors": [
                {"athlete": {"displayName": "Ann Alpha"}, "winner": True},
                {"athlete": {"displayName": "Bea Beta"}, "winner": False}]}]}
        assert ss._espn_candidat(ev, "Ann Alpha", "Bea Beta", "tennis",
                                 "2026-12-12T08:00:00+00:00")[:2] == (1, 0)


# ── A.3 Garde de coup d'envoi : LiveScore ─────────────────────────────

AHL = "Texas Stars vs Iowa Wild"


def _ls_ev(eid, esd, statut, t1, t2):
    return {"Eid": eid, "Esd": esd, "Eps": statut, "Tr1": t1, "Tr2": t2,
            "T1": [{"Nm": "Texas Stars"}], "T2": [{"Nm": "Iowa Wild"}]}


def _livescore(par_jour: dict):
    def fake(url, bucket, budget, source=None):
        for jour, evs in par_jour.items():
            if f"/hockey/{jour}/0" in url:
                return {"Stages": [{"Cnm": "USA", "Snm": "AHL", "Events": evs}]}
        return {"Stages": []}
    return fake


class TestLiveScoreCoupDEnvoi:
    def test_le_debut_est_lu_en_utc(self):
        assert ss._ls_debut(20261212000000) == "2026-12-12T00:00:00+00:00"
        assert ss._ls_debut(None) == "" and ss._ls_debut("2026") == ""

    def test_doublé_du_week_end_le_bon_soir_se_regle(self, monkeypatch):
        """Vendredi et samedi, mêmes équipes, deux FT : refusé avant (deux
        candidats), réglé sur le match du signal maintenant."""
        monkeypatch.setattr(ss, "_get_json", _livescore({
            "20261211": [_ls_ev("1", 20261211010000, "FT", 4, 1)],
            "20261212": [_ls_ev("2", 20261212010000, "FT", 2, 5)]}))
        r = ss.result_from_livescore(AHL, "hockey", "2026-12-12", "2026-12-12T01:00:00+00:00")
        assert (r["home_score"], r["away_score"]) == (2, 5)

    def test_le_match_reporte_ne_se_regle_pas_sur_la_veille(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", _livescore({
            "20261211": [_ls_ev("1", 20261211010000, "FT", 4, 1)],
            "20261212": [_ls_ev("2", 20261212010000, "Postp.", None, None)]}))
        assert ss.result_from_livescore(AHL, "hockey", "2026-12-12",
                                        "2026-12-12T01:00:00+00:00") is None

    def test_fetch_score_transmet_le_coup_denvoi(self, monkeypatch):
        vus = {}
        monkeypatch.setattr(ss, "result_from_espn",
                            lambda *a: vus.setdefault("espn", a) and None)
        monkeypatch.setattr(ss, "result_from_livescore",
                            lambda *a: vus.setdefault("livescore", a) and None)
        monkeypatch.setattr(ss, "result_from_365scores", lambda *a: None)
        ss.fetch_score(AHL, "hockey", "2026-12-12", tsdb_ok=False,
                       match_time="2026-12-12T01:00:00+00:00")
        assert vus["espn"][-1] == vus["livescore"][-1] == "2026-12-12T01:00:00+00:00"


# ── A.4 Relance : les lignes sans date sont comptées, le curseur avance ─

class _Res:
    def __init__(self, data):
        self.data = data


class _Requete:
    def __init__(self, base, nom):
        self.base, self.nom, self.payload = base, nom, None

    def __getattr__(self, _):
        return lambda *a, **k: self

    def upsert(self, payload, **_k):
        self.payload = payload
        return self

    def execute(self):
        if self.nom == "meta":
            if self.payload is not None:
                self.base.curseurs[self.payload["key"]] = self.payload["value"]
                return _Res([])
            return _Res([{"value": "0"}])
        if self.nom == "ai_learning_ledger":
            return _Res(list(self.base.ledger))
        return _Res([])


class _Base:
    def __init__(self, ledger):
        self.ledger, self.curseurs = ledger, {}

    def table(self, nom):
        return _Requete(self, nom)


def test_les_lignes_sans_date_sont_comptees_et_le_curseur_avance(monkeypatch):
    lignes = [{"id": f"l{i}", "signal_id": 900 + i, "match": "A FC vs B FC",
               "sport": "soccer", "market_type": "h2h", "selection": "A FC"}
              for i in range(3)]
    monkeypatch.setattr(relance_expires, "fetch_match_result",
                        lambda *a, **k: pytest.fail("aucune recherche sans date"))
    base = _Base(lignes)
    faits = relance_expires.relancer(base, budget=6)
    assert faits["sans_date"] == 3
    assert base.curseurs[relance_expires.CURSEUR_KEY] == "3"


# ── A.5 L'échec d'après les recommandés ne peint pas l'audit en rouge ──

class _RepJSON:
    def read(self):
        return b'{"events": []}'

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def harnais(monkeypatch):
    import core.telegram_bilan as tb

    etat = {"alertes": [], "warnings": [], "pending": [], "relance_echoue": False}
    monkeypatch.setattr(tb, "envoyer", lambda msg: etat["alertes"].append(msg))
    monkeypatch.setattr(ss.daily_quota, "spent", lambda b: 0)
    monkeypatch.setattr(ss.daily_quota, "add", lambda b, n: None)

    def urlopen(req, timeout=None):
        if "/echec/" in req.full_url:
            raise OSError("The read operation timed out")
        return _RepJSON()
    monkeypatch.setattr(ss.urllib.request, "urlopen", urlopen)

    def audit_one(sb, sig, budget, now):
        quoi = "echec" if sig.get("echoue") else "ok"
        ss._get_json(f"https://scores.example/{quoi}/{sig['id']}", "test_bucket", 10)
        return "skipped"

    def relance(sb):
        if etat["relance_echoue"]:
            ss._get_json("https://scores.example/echec/relance", "test_bucket", 10)
        return {}

    class _SB:
        def table(self, _n):
            return self

        def __getattr__(self, _):
            return lambda *a, **k: self

    monkeypatch.setattr(audit_engine, "get_db", lambda write=True: _SB())
    monkeypatch.setattr(audit_engine, "fetch_pending", lambda sb: list(etat["pending"]))
    monkeypatch.setattr(audit_engine, "audit_one", audit_one)
    monkeypatch.setattr(audit_engine, "_relancer_expires", relance)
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


class TestEchecsHorsRecommandes:
    def test_un_fantome_en_echec_ne_rend_pas_rouge(self, harnais):
        harnais["pending"][:] = [{"id": 1, "match": "A vs B"},
                                 {"id": 2, "match": "C vs D", "is_shadow": True,
                                  "echoue": True}]
        audit_engine.run()                       # ne lève pas
        assert harnais["alertes"] == []
        assert any("1 échec(s) après eux" in w for w in harnais["warnings"])

    def test_un_echec_pendant_la_relance_ne_rend_pas_rouge(self, harnais):
        harnais["pending"][:] = [{"id": 1, "match": "A vs B"}]
        harnais["relance_echoue"] = True
        audit_engine.run()                       # ne lève pas
        assert harnais["alertes"] == []

    def test_un_echec_pendant_un_recommande_reste_rouge(self, harnais):
        harnais["pending"][:] = [{"id": 1, "match": "A vs B", "echoue": True},
                                 {"id": 2, "match": "C vs D", "is_shadow": True}]
        with pytest.raises(SystemExit):
            audit_engine.run()
        assert len(harnais["alertes"]) == 1

    def test_une_exception_sur_un_fantome_ne_rend_pas_rouge(self, harnais, monkeypatch):
        reel = audit_engine.audit_one

        def audit_one(sb, sig, budget, now):
            if sig.get("is_shadow"):
                raise TypeError("réponse mal formée")
            return reel(sb, sig, budget, now)
        monkeypatch.setattr(audit_engine, "audit_one", audit_one)
        harnais["pending"][:] = [{"id": 1, "match": "A vs B"},
                                 {"id": 2, "match": "C vs D", "is_shadow": True}]
        audit_engine.run()                       # ne lève pas
        assert harnais["alertes"] == []
