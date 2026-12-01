"""
tests/test_relecture_avant_envoi.py — un pari né d'un prix en cache est
rejoué sur le prix RELU avant d'être envoyé (2026-12-01,
core.constants.RELECTURE_AVANT_ENVOI).

Deux paris envoyés sur trois naissent dans un tick REPRICE (397 sur 603 du
24/10 au 30/11), sur un prix soft vieux de jusqu'à 4 h que rien ne relisait.
Gardés ici :
  1. odds-api.io : `relire_prix` lit par identifiant, par lots, sous plafond,
     garde une réserve, et rend {} sur toute panne ; `evenement_io` retrouve
     le MÊME match venu d'une autre source — jamais au hasard ;
  2. le slate emporte l'identifiant ; un match d'OddsAPI le reçoit au scan
     complet ;
  3. `_relire_avant_envoi` : confirmé → prix relu ; refusé au prix relu →
     retiré ; sans identifiant, sans réponse ou sur panne → GARDÉ ; un pari
     déjà annoncé et un fantôme ne se relisent pas ;
  4. `run()` : seulement en REPRICE, après l'arbitrage, avant le partage
     fantôme/recommandé.
Aucun réseau : `requests.get` est monkeypatché.
"""
import inspect
import logging
from datetime import datetime, timedelta, timezone

import pytest

import core.constants as c
import core.odds_api as oa
import core.odds_api_io as oai
import run_engine as eng
from core.execution_books import fusionner_lignes

log = logging.getLogger("test")
REF = c.EXECUTION_BOOKS[0]
COTES = {"1xbet": [{"name": "ML", "odds": [{"home": "2.0", "draw": "3.4", "away": "3.6"}]}]}


class _Resp:
    def __init__(self, payload, status=200):
        self._payload, self.status_code, self.text = payload, status, "body"

    def json(self):
        return self._payload


def _event(eid, home, away, league="Italy - Serie A", date="2030-01-02T19:45:00Z"):
    return {"id": eid, "home": home, "away": away, "status": "pending", "date": date,
            "league": {"name": league}, "sport": {"slug": "football"}}


def _wire(monkeypatch, events, cotes=COTES, statut_multi=200):
    calls = {"multi": [], "events": 0, "selected": 0}

    def fake_get(url, timeout=None, params=None):
        if url.endswith("/bookmakers/selected"):
            calls["selected"] += 1
            return _Resp({"bookmakers": ["1xbet"], "count": 1})
        if url.endswith("/events"):
            calls["events"] += 1
            return _Resp(events)
        if url.endswith("/odds/multi"):
            ids = params["eventIds"].split(",")
            calls["multi"].append(ids)
            if statut_multi != 200:
                return _Resp(None, statut_multi)
            return _Resp([dict(e, bookmakers=cotes) for e in events if str(e["id"]) in ids])
        raise AssertionError(url)
    monkeypatch.setattr(oai.requests, "get", fake_get)
    oai.reset_cache()
    return calls


@pytest.fixture(autouse=True)
def _propre(monkeypatch):
    compteurs: dict = {}
    monkeypatch.setattr(oai.daily_quota, "spent", lambda b: compteurs.get(b, 0))
    monkeypatch.setattr(oai.daily_quota, "add", lambda b, n: compteurs.__setitem__(b, compteurs.get(b, 0) + n))
    monkeypatch.setattr(oai, "get_secret", lambda name, **kw: None)
    monkeypatch.setattr(oai, "candidate_keys", lambda explicit=None: ["k"])
    monkeypatch.setattr(oa, "_PREVOL_EVENTS", {})
    monkeypatch.delenv("ODDS_API_IO_BOOKMAKERS", raising=False)
    oai.reset_cache()
    yield compteurs
    oai.reset_cache()


class TestRelirePrix:
    EVS = [_event(i, f"Club {i}", f"Autre {i}") for i in range(1, 13)]

    def test_lit_par_identifiant_et_rend_le_format_du_scan(self, monkeypatch):
        calls = _wire(monkeypatch, self.EVS)
        out = oai.relire_prix({"soccer": ["3", "7"]})
        assert calls["multi"] == [["3", "7"]] and calls["events"] == 0, "jamais le calendrier"
        assert sorted(out) == ["3", "7"]
        assert out["3"]["odds_1xbet"] and out["3"]["_io_id"] == "3" and out["3"]["_io_sport"] == "soccer"

    def test_par_lots_de_dix(self, monkeypatch):
        calls = _wire(monkeypatch, self.EVS)
        out = oai.relire_prix({"soccer": [str(i) for i in range(1, 13)]})
        assert [len(lot) for lot in calls["multi"]] == [10, 2] and len(out) == 12

    def test_plafond_du_jour(self, monkeypatch, _propre):
        calls = _wire(monkeypatch, self.EVS)
        _propre[oai.RELECTURE_BUCKET] = oai.RELECTURE_BUDGET_JOUR
        assert oai.relire_prix({"soccer": ["3"]}) == {} and calls["multi"] == []

    def test_la_reserve_du_plan_gratuit_nest_pas_entamee(self, monkeypatch, _propre):
        """Les scans du soir passent avant une relecture."""
        calls = _wire(monkeypatch, self.EVS)
        _propre[oai.QUOTA_BUCKET] = oai.DAILY_BUDGET - oai.RELECTURE_RESERVE
        assert oai.relire_prix({"soccer": ["3"]}) == {} and calls["multi"] == []

    def test_chaque_relecture_est_comptee(self, monkeypatch, _propre):
        _wire(monkeypatch, self.EVS)
        oai.relire_prix({"soccer": [str(i) for i in range(1, 13)]})
        assert _propre[oai.RELECTURE_BUCKET] == 2

    def test_une_panne_rend_vide_sans_lever(self, monkeypatch):
        _wire(monkeypatch, self.EVS, statut_multi=502)
        assert oai.relire_prix({"soccer": ["3"]}) == {}
        monkeypatch.setattr(oai, "_request", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
        assert oai.relire_prix({"soccer": ["3"]}) == {}

    def test_sans_cle_ou_sans_demande(self, monkeypatch):
        _wire(monkeypatch, self.EVS)
        assert oai.relire_prix({}) == {}
        monkeypatch.setattr(oai, "candidate_keys", lambda explicit=None: [])
        assert oai.relire_prix({"soccer": ["3"]}) == {}

    def test_un_sport_inconnu_est_saute(self, monkeypatch):
        calls = _wire(monkeypatch, self.EVS)
        assert oai.relire_prix({"curling": ["3"]}) == {} and calls["multi"] == []


class TestEvenementIo:
    CAL = [_event(11, "AC Milan", "Juventus Turin"), _event(12, "AS Roma", "SSC Napoli"),
           _event(13, "Inter Milano", "Atalanta BC", date="2030-01-03T19:45:00Z")]

    def _lister(self, monkeypatch):
        _wire(monkeypatch, self.CAL)
        oai.fetch_sport("soccer", api_key="k", hours_ahead=24 * 3650)

    def test_retrouve_le_meme_match_dune_autre_source(self, monkeypatch):
        self._lister(monkeypatch)
        m = {"match": "AC Milan vs Juventus", "sport": "soccer", "commence_time": "2030-01-02T19:45:00Z"}
        assert oai.evenement_io(m) == ("11", "soccer")

    def test_le_calendrier_garde_aussi_les_matchs_non_payes(self, monkeypatch):
        calls = _wire(monkeypatch, self.CAL)
        oai.fetch_sport("soccer", api_key="k", hours_ahead=24 * 3650, max_events=1)
        assert sum(len(lot) for lot in calls["multi"]) == 1
        m = {"match": "Inter Milano vs Atalanta BC", "sport": "soccer", "commence_time": "2030-01-03T19:45:00Z"}
        assert oai.evenement_io(m) == ("13", "soccer")

    @pytest.mark.parametrize("m", [
        {"match": "Lazio vs Torino", "sport": "soccer", "commence_time": "2030-01-02T19:45:00Z"},      # absent
        {"match": "AC Milan vs Juventus", "sport": "soccer", "commence_time": "2030-01-09T19:45:00Z"},  # autre jour
        {"match": "AC Milan vs Juventus", "sport": "basketball", "commence_time": "2030-01-02T19:45:00Z"},
        {"match": "AC Milan vs Juventus", "sport": "soccer"},                                        # sans heure
    ])
    def test_ne_devine_jamais(self, monkeypatch, m):
        self._lister(monkeypatch)
        assert oai.evenement_io(m) is None

    def test_deux_candidats_valent_aucun(self, monkeypatch):
        _wire(monkeypatch, self.CAL + [_event(14, "AC Milan", "Juventus Turin")])
        oai.fetch_sport("soccer", api_key="k", hours_ahead=24 * 3650)
        m = {"match": "AC Milan vs Juventus", "sport": "soccer", "commence_time": "2030-01-02T19:45:00Z"}
        assert oai.evenement_io(m) is None

    def test_un_match_liste_a_lenvers_na_pas_didentifiant(self, monkeypatch):
        """Le prix relu est POSITIONNEL : sur « B vs A », le « 1 » d'odds-api.io
        est B. Rejoué sur le domicile de l'autre source, il aurait retiré un
        vrai pari (tennis, terrain neutre) ou confirmé un handicap au prix du
        camp d'en face. `meme_match_reel`, lui, accepte les deux sens."""
        from core.match_reel import meme_match_reel
        self._lister(monkeypatch)
        envers = {"match": "Juventus vs AC Milan", "sport": "soccer", "commence_time": "2030-01-02T19:45:00Z"}
        cal = {"match": "AC Milan vs Juventus Turin", "sport": "soccer", "match_time": "2030-01-02T19:45:00Z"}
        assert meme_match_reel({**envers, "match_time": envers["commence_time"]}, cal, par_identifiant=False)
        assert oai.evenement_io(envers) is None

    def test_reset_cache_oublie_le_calendrier(self, monkeypatch):
        self._lister(monkeypatch)
        oai.reset_cache()
        assert oai._calendrier == {}


class TestSlate:
    def test_le_slate_emporte_lidentifiant(self):
        assert {"_io_id", "_io_sport"} <= set(eng._SLATE_KEYS)
        m = {"id": "oai_5", "match": "A vs B", "odds_1xbet": {"1": 2.0}, "_io_id": "5", "_io_sport": "soccer"}
        (ligne,) = eng._trim_soft_slate([m])
        assert ligne["_io_id"] == "5" and ligne["_io_sport"] == "soccer"

    def test_un_match_dune_autre_source_recoit_son_identifiant(self, monkeypatch):
        monkeypatch.setattr(eng, "_evenement_io",
                            lambda m: ("11", "soccer") if m["match"].startswith("AC Milan") else None)
        ms = [{"id": "h1", "match": "AC Milan vs Juventus", "odds_1xbet": {"1": 2.0}},
              {"id": "h2", "match": "Lazio vs Torino", "odds_1xbet": {"1": 2.0}},
              {"id": "oai_9", "match": "X vs Y", "odds_1xbet": {"1": 2.0}, "_io_id": "9", "_io_sport": "soccer"},
              {"id": "h3", "match": "Sans prix soft vs Z"}]
        eng._poser_identifiants_io(ms, log)
        assert (ms[0]["_io_id"], ms[0]["_io_sport"]) == ("11", "soccer")
        assert "_io_id" not in ms[1] and ms[2]["_io_id"] == "9" and "_io_id" not in ms[3]


def _sig(mid, cote=1.90, mkey="h2h", sel="A", **kw):
    return {"match": f"{sel} vs Z", "match_id": mid, "market_key": mkey, "selection_name": sel,
            "market": "ML", "executable_odd": cote, "edge_pct": 3.0, "sport": "soccer", **kw}


def _appliquer(signals, matches, actifs, evaluer):
    """La sortie du mode APPLIQUÉ (le journal est testé à part)."""
    return eng._relire_avant_envoi(signals, matches, actifs, log, evaluer)[0]


@pytest.fixture
def applique(monkeypatch):
    """Mode appliqué — PAS l'état en service (RELECTURE_APPLIQUEE = False)."""
    monkeypatch.setattr(eng, "_RELECTURE_APPLIQUEE", True)


def _evaluer(m, sortie):
    """Faux moteur : le pari A sort tant que le prix soft vaut au moins 1,85."""
    prix = (m.get("odds_1xbet") or {}).get("1", 0)
    if prix >= 1.85:
        sortie.append(_sig(m["id"], cote=prix, sel="A", edge_pct=round((prix / 1.80 - 1) * 100, 2)))


@pytest.mark.usefixtures("applique")
class TestRelireAvantEnvoi:
    M = [{"id": "h1", "match": "A vs Z", "odds_1xbet": {"1": 1.90}, "odds_pinnacle": {"1": 1.80},
          "_io_id": "11", "_io_sport": "soccer"},
         {"id": "h2", "match": "A vs Z", "odds_1xbet": {"1": 1.90}},                       # sans identifiant
         {"id": "h3", "match": "A vs Z", "odds_1xbet": {"1": 1.90}, "_io_id": "13", "_io_sport": "soccer"}]

    def _relire(self, monkeypatch, frais):
        demandes = []
        monkeypatch.setattr(eng, "_io_relire", lambda d: demandes.append(d) or frais)
        return demandes

    def test_confirme_part_au_prix_relu(self, monkeypatch, caplog):
        demandes = self._relire(monkeypatch, {"11": {"odds_1xbet": {"1": 1.87}}})
        with caplog.at_level(logging.INFO):
            (s,) = _appliquer([_sig("h1")], self.M, [], _evaluer)
        assert s["executable_odd"] == 1.87 and demandes == [{"soccer": ["11"]}]
        assert any("1.90 → 1.87" in r.getMessage() and "confirmé" in r.getMessage() for r in caplog.records)

    def test_prix_parti_le_pari_nest_pas_envoye(self, monkeypatch, caplog):
        self._relire(monkeypatch, {"11": {"odds_1xbet": {"1": 1.78}}})
        with caplog.at_level(logging.INFO):
            assert _appliquer([_sig("h1")], self.M, [], _evaluer) == []
        assert any("NON ENVOYÉ" in r.getMessage() for r in caplog.records)
        assert any("1 pari(s) nouveau(x) : 0 confirmé(s) au prix relu, 1 retiré(s), 0 parti(s) sans relecture"
                   in r.getMessage() for r in caplog.records)

    def test_le_prix_sharp_du_tick_est_garde_seul_le_soft_est_relu(self, monkeypatch):
        vus = []
        self._relire(monkeypatch, {"11": {"odds_1xbet": {"1": 1.95}, "odds_pinnacle": {"1": 9.9}}})
        _appliquer([_sig("h1")], self.M, [], lambda m, out: vus.append(m))
        assert vus[0]["odds_1xbet"] == {"1": 1.95} and vus[0]["odds_pinnacle"] == {"1": 1.80}
        assert self.M[0]["odds_1xbet"] == {"1": 1.90}, "le slate n'est pas modifié"

    @pytest.mark.parametrize("frais", [{}, {"11": {}}, {"11": {"odds_1xbet": {}}}, {"99": {"odds_1xbet": {"1": 1.5}}}])
    def test_sans_reponse_le_pari_part_comme_avant(self, monkeypatch, frais):
        """Une panne de relecture ne coûte jamais un pari."""
        self._relire(monkeypatch, frais)
        s = _sig("h1")
        assert _appliquer([s], self.M, [], _evaluer) == [s]

    def test_sans_identifiant_aucune_requete(self, monkeypatch):
        demandes = self._relire(monkeypatch, {})
        s = _sig("h2")
        assert _appliquer([s], self.M, [], _evaluer) == [s] and demandes == []

    def test_une_evaluation_qui_tombe_garde_le_pari(self, monkeypatch):
        self._relire(monkeypatch, {"11": {"odds_1xbet": {"1": 1.87}}})
        s = _sig("h1")

        def _casse(m, out):
            raise RuntimeError("boum")
        assert _appliquer([s], self.M, [], _casse) == [s]

    def test_un_pari_deja_annonce_ne_se_relit_pas(self, monkeypatch):
        demandes = self._relire(monkeypatch, {"11": {"odds_1xbet": {"1": 1.50}}})
        s = _sig("h1")
        actif = {"match_id": "h1", "market_key": "h2h", "shadow_reason": None}
        assert _appliquer([s], self.M, [actif], _evaluer) == [s] and demandes == []

    def test_un_fantome_promu_se_relit(self, monkeypatch):
        self._relire(monkeypatch, {"11": {"odds_1xbet": {"1": 1.78}}})
        actif = {"match_id": "h1", "market_key": "h2h", "shadow_reason": "basket_avant_effectifs"}
        assert _appliquer([_sig("h1")], self.M, [actif], _evaluer) == []

    def test_un_fantome_ne_coute_aucune_requete(self, monkeypatch):
        demandes = self._relire(monkeypatch, {})
        heure = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
        s = _sig("h1", match_time=heure, scanned_at=datetime.now(timezone.utc).isoformat(), cote=2.40)
        assert eng._shadow_reason(s) == "t_minus_2h"
        assert _appliquer([s], self.M, [], _evaluer) == [s] and demandes == []

    def test_les_autres_passent_inchanges_dans_leur_ordre(self, monkeypatch):
        self._relire(monkeypatch, {"11": {"odds_1xbet": {"1": 1.78}}, "13": {"odds_1xbet": {"1": 1.92}}})
        a, b, d = _sig("h2"), _sig("h1"), _sig("h3")
        sortie = _appliquer([a, b, d], self.M, [], _evaluer)
        assert [s["match_id"] for s in sortie] == ["h2", "h3"] and sortie[0] is a
        assert sortie[1]["executable_odd"] == 1.92


@pytest.mark.usefixtures("applique")
class TestAvecLeVraiMoteur:
    """`_evaluer_match` rejoue les VRAIES portes sur le prix relu."""

    def _m(self, prix_home):
        return {"id": "h9", "match": "Trabzonspor vs Kasimpasa", "home": "Trabzonspor", "away": "Kasimpasa",
                "sport": "soccer", "league": "EPL", "odds_1xbet": {},
                "commence_time": (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat(),
                "spreads_1xbet": fusionner_lignes({REF: {"point": -0.5, "home": prix_home, "away": 2.60}}, "spreads"),
                "spreads_pinnacle": {"point": -0.5, "home": 1.45, "away": 2.95},
                "_io_id": "77", "_io_sport": "soccer"}

    def _jouer(self, monkeypatch, prix_relu):
        m = self._m(1.55)                                           # 67,5 % × 1,55 = +4,6 %
        depart: list = []
        eng._evaluer_match(m, depart, None, datetime.now(timezone.utc), log, {}, {})
        (s,) = depart
        relu = {"spreads_1xbet": self._m(prix_relu)["spreads_1xbet"]}
        monkeypatch.setattr(eng, "_io_relire", lambda d: {"77": relu})
        return _appliquer(
            [s], [m], [],
            lambda mm, out: eng._evaluer_match(mm, out, None, datetime.now(timezone.utc),
                                               eng._LOG_MUET, {}, {}))

    def test_prix_tenu_le_pari_part_au_prix_relu(self, monkeypatch):
        (s,) = self._jouer(monkeypatch, 1.53)
        assert s["executable_odd"] == 1.53 and s["match_id"] == "h9"

    def test_prix_baisse_sous_la_barre_le_pari_ne_part_pas(self, monkeypatch):
        assert self._jouer(monkeypatch, 1.42) == []                 # 67,5 % × 1,42 = −4,1 %


class TestObservation:
    """L'ÉTAT EN SERVICE (décision opérateur du 2026-12-01) : la relecture
    note ce qu'elle aurait fait et ne change RIEN à l'envoi."""
    M = TestRelireAvantEnvoi.M

    def test_le_mode_en_service_est_lobservation(self):
        assert c.RELECTURE_APPLIQUEE is False and eng._RELECTURE_APPLIQUEE is False

    @pytest.mark.parametrize("prix_relu,issue", [(1.87, "confirme"), (1.78, "retire")])
    def test_les_signaux_rendus_sont_ceux_recus_intacts(self, monkeypatch, prix_relu, issue):
        monkeypatch.setattr(eng, "_io_relire", lambda d: {"11": {"odds_1xbet": {"1": prix_relu}}})
        s = _sig("h1")
        avant = dict(s)
        sortie, journal = eng._relire_avant_envoi([s], self.M, [], log, _evaluer)
        assert sortie == [s] and sortie[0] is s and s == avant, "ni retiré, ni prix remplacé"
        (j,) = journal
        assert j["issue"] == issue and j["ancien"] == 1.90 and j["match_id"] == "h1"
        assert j["relu"] == (1.87 if issue == "confirme" else None)

    def test_le_log_dit_que_rien_nest_change(self, monkeypatch, caplog):
        monkeypatch.setattr(eng, "_io_relire", lambda d: {"11": {"odds_1xbet": {"1": 1.78}}})
        with caplog.at_level(logging.INFO):
            eng._relire_avant_envoi([_sig("h1")], self.M, [], log, _evaluer)
        lignes = [r.getMessage() for r in caplog.records]
        assert any("aurait été retiré (observation : envoyé comme avant)" in m for m in lignes)
        assert any("MODE OBSERVATION" in m for m in lignes) and not any("NON ENVOYÉ" in m for m in lignes)

    def test_un_pari_sans_relecture_est_note_aussi(self, monkeypatch):
        monkeypatch.setattr(eng, "_io_relire", lambda d: {})
        _, journal = eng._relire_avant_envoi([_sig("h1"), _sig("h2")], self.M, [], log, _evaluer)
        assert [j["issue"] for j in journal] == ["non_relu", "non_relu"]

    def test_sans_pari_nouveau_pas_de_journal(self):
        actif = {"match_id": "h1", "market_key": "h2h", "shadow_reason": None}
        s = _sig("h1")
        assert eng._relire_avant_envoi([s], self.M, [actif], log, _evaluer) == ([s], [])

    def test_le_journal_est_ajoute_et_borne(self, monkeypatch):
        import json
        stock = {"relecture_journal": json.dumps([{"issue": "confirme", "n": i} for i in range(c.RELECTURE_JOURNAL_MAX)])}
        monkeypatch.setattr(eng, "_meta_get", lambda sb, k: stock.get(k))
        monkeypatch.setattr(eng, "_meta_stamp", lambda sb, k, v: stock.__setitem__(k, v))
        eng._journaliser_relectures(object(), [{"issue": "retire", "match_id": "h1"}],
                                    datetime(2026, 12, 2, tzinfo=timezone.utc), log)
        suite = json.loads(stock["relecture_journal"])
        assert len(suite) == c.RELECTURE_JOURNAL_MAX and suite[0]["n"] == 1
        assert suite[-1] == {"issue": "retire", "match_id": "h1", "t": "2026-12-02T00:00:00+00:00"}

    def test_un_journal_illisible_ou_une_ecriture_qui_tombe_ne_coutent_rien(self, monkeypatch):
        monkeypatch.setattr(eng, "_meta_get", lambda sb, k: "pas du json")
        ecrits = []
        monkeypatch.setattr(eng, "_meta_stamp", lambda sb, k, v: ecrits.append(v))
        eng._journaliser_relectures(object(), [{"issue": "retire"}], datetime.now(timezone.utc), log)
        assert len(ecrits) == 1

        def _casse(sb, k, v):
            raise RuntimeError("base muette")
        monkeypatch.setattr(eng, "_meta_stamp", _casse)
        eng._journaliser_relectures(object(), [{"issue": "retire"}], datetime.now(timezone.utc), log)
        eng._journaliser_relectures(None, [{"issue": "retire"}], datetime.now(timezone.utc), log)


class TestContrat:
    def test_seulement_en_reprice_apres_larbitrage_avant_le_partage(self):
        src = inspect.getsource(eng.run)
        relire = src.index("_relire_avant_envoi(")
        assert src.index("_arbitrer_familles(signals, au_plafond, actifs, log)") < relire \
            < src.index("_shadow_partition(signals)")
        assert "if REPRICE and _RELECTURE_AVANT_ENVOI:" in src

    def test_le_scan_complet_pose_les_identifiants_avant_la_photographie(self):
        src = inspect.getsource(eng.run)
        assert src.index("_poser_identifiants_io(matches, log)") < src.index("_trim_soft_slate(matches)")

    def test_budget_et_revue_sont_ecrits(self):
        src = inspect.getsource(c)
        bloc = src[src.index("Relecture du prix avant envoi"):src.index("RELECTURE_AVANT_ENVOI = True")]
        assert "BUDGET" in bloc and "REVUE le 2026-12-22" in bloc and "397 sur 603" in bloc
        suite = src[src.index("RELECTURE_AVANT_ENVOI = True"):src.index("RELECTURE_APPLIQUEE = False")]
        assert "MODE OBSERVATION" in suite and "instruction opérateur" in suite
        assert 0 < oai.RELECTURE_BUDGET_JOUR <= 40 and oai.RELECTURE_RESERVE >= 20
