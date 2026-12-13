"""
tests/test_vague2_sources.py — sources de cotes, seconde vague du 2026-12-13.

Un gardien par correctif (constats numérotés de l'audit du 2026-12-12) :
  5. un HTTP 422 d'OddsAPI sans code de quota saute la LIGUE, pas la CLÉ ;
  6. odds-api.io garde le nul hors football (le moteur refuse alors le
     1X2 de temps réglementaire) et une « ml » n'est jamais écrasée par un
     « 1x2 » ;
  9. Polymarket retiré, puis Kalshi et toute la mesure de consensus
     (retrait du 2026-12-13, décision opérateur) ;
 13. `daily_quota.add` n'écrit jamais moins que ce que le processus a
     lui-même écrit ;
 14. liste blanche tennis PAR CIRCUIT, liste effective inchangée ;
 15. `net.open_with_retry` : l'échec du proxy ne coûte aucune tentative ;
  C. plus de mesure des books candidats côté titan007 / harvester.
Purs : réseau et base neutralisés (tests/conftest.py), tout est stubbé.
"""
import inspect
import logging
import urllib.error

import pytest

import core.daily_quota as daily_quota
import core.odds_api as odds_api
import core.odds_api_io as oai

# `conftest` remplace `daily_quota.add` par un bouchon : on garde la vraie.
_ADD_REEL = daily_quota.add


class _Resp:
    def __init__(self, payload, status=200, remaining="100"):
        self._payload = payload
        self.status_code = status
        self.headers = {"x-requests-remaining": remaining, "x-requests-used": "1"}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _event(eid):
    return {"id": eid, "sport_key": "basketball_nba", "commence_time": "2030-01-01T00:00:00Z",
            "home_team": "A", "away_team": "B",
            "bookmakers": [{"key": "pinnacle", "markets": [{"key": "h2h", "outcomes": [
                {"name": "A", "price": 1.9}, {"name": "B", "price": 1.9}]}]},
                {"key": "onexbet", "markets": [{"key": "h2h", "outcomes": [
                    {"name": "A", "price": 2.0}, {"name": "B", "price": 1.8}]}]}]}


@pytest.fixture(autouse=True)
def _pool_propre(monkeypatch):
    monkeypatch.setattr(odds_api, "LIGUES_SUSPENDUES", {})
    monkeypatch.setattr(odds_api, "get_secret", lambda name, **kw: None)
    odds_api.reset_pool()
    yield
    odds_api.reset_pool()


# ── 5. HTTP 422 : la ligue, pas la clé ─────────────────────────────────

@pytest.mark.parametrize("status,corps,attendu", [
    (401, {"error_code": "OUT_OF_USAGE_CREDITS"}, True),
    (403, None, True),
    (422, {"error_code": "OUT_OF_USAGE_CREDITS"}, True),
    (422, {"error_code": "QUOTA_EXCEEDED"}, True),
    (422, {"error_code": "INVALID_EVENT_IDS", "message": "eventIds invalide"}, False),
    (422, {"message": "Invalid market"}, False),
    (422, ValueError("pas du JSON"), False),
    (422, ["liste"], False),
    (200, [], False),
    (404, None, False),
])
def test_seul_un_refus_de_compte_condamne_la_cle(status, corps, attendu):
    assert odds_api.refus_de_cle(_Resp(corps, status=status)) is attendu


def test_un_422_sans_code_de_quota_saute_la_ligue_et_garde_la_cle(monkeypatch, caplog):
    """Avant : le 422 marquait chaque clé morte tour à tour (même paramètre
    refusé partout), « pool épuisé » en CRITICAL, et la fin du scan perdue."""
    appels = []

    def fake_get(url, params=None, timeout=None):
        key = params["apiKey"]
        if url.rstrip("/").endswith("/sports"):
            return _Resp([])
        if "/events" in url:
            return _Resp([{"id": "x"}])
        ligue = url.split("/sports/")[1].split("/")[0]
        appels.append((key, ligue))
        if ligue == "basketball_nba":
            return _Resp({"error_code": "INVALID_MARKET", "message": "refusé"}, status=422)
        return _Resp([_event(f"{key}-{ligue}")])

    monkeypatch.setattr(odds_api.requests, "get", fake_get)
    with caplog.at_level(logging.WARNING, logger="PREDATOR.odds_api"):
        events = odds_api.fetch_odds(api_key="k1,k2", hours_ahead=2, sport_keys={
            "basketball_nba": "basketball", "icehockey_nhl": "hockey"})
    assert [e["id"] for e in events] == ["k1-icehockey_nhl"]
    assert appels == [("k1", "basketball_nba"), ("k1", "icehockey_nhl")]
    st = odds_api.pool_status("k1,k2")
    assert st["dead"] == 0, "un paramètre refusé n'est pas une clé à sec"
    assert "HTTP 422 sans code de quota" in caplog.text
    assert "pool épuisé" not in caplog.text


def test_un_422_de_quota_bascule_toujours_sur_la_cle_suivante(monkeypatch):
    def fake_get(url, params=None, timeout=None):
        key = params["apiKey"]
        if url.rstrip("/").endswith("/sports"):
            return _Resp([])
        if "/events" in url:
            return _Resp([{"id": "x"}])
        if key == "k1":
            return _Resp({"error_code": "OUT_OF_USAGE_CREDITS"}, status=422)
        return _Resp([_event("k2")])

    monkeypatch.setattr(odds_api.requests, "get", fake_get)
    events = odds_api.fetch_odds(api_key="k1,k2", hours_ahead=2,
                                 sport_keys={"basketball_nba": "basketball"})
    assert [e["id"] for e in events] == ["k2"]
    assert odds_api.pool_status("k1,k2")["dead"] == 1


# ── 6. Le nul d'odds-api.io hors football ──────────────────────────────

def _ml(home, draw, away, nom="ML"):
    return {"name": nom, "odds": [{"home": str(home), "draw": str(draw), "away": str(away)}]}


def test_le_nul_hors_football_est_observe_sans_effet():
    """Incident du 2026-10-01 rejoué sur odds-api.io : hockey 2.51 / 4.26 /
    2.52 passe pour une moneyline (« X » effacé à 0.0). Le correctif est EN
    OBSERVATION (relecture du 2026-12-13 : risque sur la NFL et le MMA) :
    l'envoi ne change pas, le cas est noté."""
    obs = []
    bloc = oai._markets([_ml(2.51, 4.26, 2.52)], False, obs)["h2h"]
    assert bloc == {"1": 2.51, "X": 0.0, "2": 2.52}
    assert obs and "nul 4.26" in obs[0]


def test_moneyline_et_1x2_le_dernier_reste_retenu_et_note():
    ml = {"name": "ML", "odds": [{"home": "1.93", "away": "1.95"}]}
    regl = _ml(2.51, 4.26, 2.52, nom="1x2")
    for ordre, attendu in (([ml, regl], (2.51, 2.52)), ([regl, ml], (1.93, 1.95))):
        obs = []
        h = oai._markets(ordre, False, obs)["h2h"]
        assert (h["1"], h["2"]) == attendu and h["X"] == 0.0, ordre
        assert any("tous deux" in o for o in obs), ordre


def test_le_football_garde_son_1x2():
    obs = []
    assert oai._markets([_ml(2.0, 3.4, 3.6)], True, obs)["h2h"] == {"1": 2.0, "X": 3.4, "2": 3.6}
    assert obs == []


# ── 9. Marchés de prédiction retirés (Polymarket, puis Kalshi) ─────────
# Décision opérateur du 2026-12-13 (INCIDENTS.md, « Sources de cotes ») :
# la mesure de consensus n'émettait rien, n'avait aucun lecteur, et le
# dernier scan relu n'appariait aucun match. Ces gardiens échouent si elle
# revient : module, appel dans le harvester, registre ou simple mention.

def _racine():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent


def _python_hors_tests():
    """Les .py suivis par git hors tests/ (repli : tout le dépôt hors
    dossiers cachés). Chemins dérivés de __file__, jamais en dur."""
    import subprocess
    racine = _racine()
    try:
        sortie = subprocess.run(["git", "ls-files", "*.py"], cwd=racine,
                                capture_output=True, text=True, check=True).stdout
        fichiers = [racine / f for f in sortie.split()]
    except (OSError, subprocess.CalledProcessError):
        fichiers = []
    if not fichiers:
        fichiers = [f for f in racine.rglob("*.py")
                    if not any(p.startswith(".") for p in f.relative_to(racine).parts)]
    return [f for f in fichiers
            if f.exists() and f.relative_to(racine).parts[0] != "tests"]


def test_les_modules_du_consensus_n_existent_plus():
    for nom in ("prediction_markets.py", "free_sources.py"):
        assert not (_racine() / "core" / nom).exists(), f"core/{nom} est revenu"


def test_aucun_fichier_python_ne_cite_le_marche_de_prediction():
    """Hors tests, aucun .py ne contient « kalshi » ni n'importe les
    modules retirés — un commentaire compris : une mention est le premier
    pas d'un rebranchement que l'opérateur n'a pas décidé."""
    fichiers = _python_hors_tests()
    assert fichiers, "aucun fichier Python trouvé : le gardien serait vide"
    coupables = []
    for f in fichiers:
        texte = f.read_text(encoding="utf-8", errors="replace")
        bas = texte.lower()
        if ("kalshi" in bas
                or "import prediction_markets" in texte
                or "from core.prediction_markets" in texte
                or "from core.free_sources" in texte
                or "import free_sources" in texte):
            coupables.append(str(f.relative_to(_racine())))
    assert not coupables, f"marché de prédiction cité dans : {coupables}"


def test_le_harvester_et_le_registre_n_appellent_plus_le_consensus():
    from core import harvester
    from core.source_adapter import CALL_ORDER
    assert not hasattr(harvester, "_measure_consensus")
    assert "prediction_markets" not in CALL_ORDER


# ── 13. daily_quota : jamais sous ce qu'on a soi-même écrit ────────────

class _Base:
    """Table `meta` en mémoire ; `ecraser` simule un autre processus."""

    def __init__(self):
        self.valeurs = {}

    def table(self, _nom):
        return _Requete(self)


class _Requete:
    def __init__(self, base):
        self.base, self.cle, self.ligne = base, None, None

    def select(self, *_a):
        return self

    def eq(self, _col, cle):
        self.cle = cle
        return self

    def maybe_single(self):
        return self

    def upsert(self, ligne, on_conflict=None):
        self.ligne = ligne
        return self

    def execute(self):
        if self.ligne is not None:
            self.base.valeurs[self.ligne["key"]] = self.ligne["value"]
            return type("R", (), {"data": self.ligne})()
        v = self.base.valeurs.get(self.cle)
        return type("R", (), {"data": {"value": v} if v is not None else None})()


def test_un_ecrasement_perime_ne_fait_pas_perdre_nos_increments(monkeypatch):
    base = _Base()
    monkeypatch.setattr(daily_quota, "_db", lambda: base)
    monkeypatch.setattr(daily_quota, "spent", _spent_reel(base))
    monkeypatch.setattr(daily_quota, "_ECRIT", {})
    cle = daily_quota._key("test")
    _ADD_REEL("test", 3)
    _ADD_REEL("test", 2)
    assert base.valeurs[cle] == "5"
    base.valeurs[cle] = "1"              # autre processus, lecture périmée
    _ADD_REEL("test", 1)
    assert base.valeurs[cle] == "6", "nos 5 requêtes restent comptées"


def _spent_reel(base):
    def spent(bucket):
        return int(base.valeurs.get(daily_quota._key(bucket)) or 0)
    return spent


def test_la_docstring_dit_le_sous_comptage():
    doc = _ADD_REEL.__doc__ or ""
    assert "NON ATOMIQUE" in doc and "SOUS-COMPTER" in doc


# ── 14. Liste blanche tennis par circuit, achats inchangés ─────────────

# Liste en vigueur au 2026-12-13 (HEAD 610a29a), figée ICI comme témoin :
# la modifier est une décision opérateur (périmètre, règle 11), et ce test
# doit alors changer dans le même commit.
_TENNIS_AVANT = (
    "aus_open", "french_open", "wimbledon", "us_open", "indian_wells", "miami",
    "monte_carlo", "madrid", "italian_open", "rome", "canadian", "canada",
    "cincinnati", "shanghai", "paris_masters", "china_open", "wuhan", "dubai",
    "qatar", "doha", "finals", "rotterdam", "abn_amro", "dallas", "rio",
    "rio_open", "acapulco", "mexican", "mexican_open", "barcelona", "munich",
    "halle", "queens", "queen_s", "hamburg", "washington", "citi_open",
    "japan_open", "tokyo", "basel", "swiss_indoors", "vienna", "erste_bank",
    "brisbane", "adelaide", "abu_dhabi", "linz", "charleston", "stuttgart",
    "berlin", "eastbourne", "bad_homburg", "monterrey", "seoul", "korea",
    "pan_pacific", "ningbo", "merida", "san_diego",
)


def test_la_liste_effective_de_chaque_circuit_est_inchangee():
    assert odds_api.TENNIS_TOURNAMENTS == _TENNIS_AVANT
    assert set(odds_api.TENNIS_PAR_CIRCUIT) == set(odds_api._TENNIS_PREFIXES)
    for prefixe, noms in odds_api.TENNIS_PAR_CIRCUIT.items():
        assert set(noms) == set(_TENNIS_AVANT), prefixe


def _ancien_retenu(cle):
    slug = cle.split("_", 2)[-1]
    bornes = f"_{slug}_"
    return any(f"_{t}_" in bornes for t in _TENNIS_AVANT)


@pytest.mark.parametrize("cle", [
    "tennis_atp_us_open", "tennis_wta_us_open", "tennis_atp_adelaide_international",
    "tennis_atp_brisbane_international", "tennis_atp_stuttgart_open",
    "tennis_atp_eastbourne_international", "tennis_atp_next_gen_finals",
    "tennis_wta_tokyo", "tennis_atp_japan_open", "tennis_wta_linz",
    "tennis_atp_challenger_lyon", "tennis_wta_125_florianopolis", "tennis_atp_chengdu_open",
])
def test_chaque_cle_est_retenue_comme_avant(cle):
    assert odds_api._tournoi_retenu(cle) is _ancien_retenu(cle)


def test_un_prefixe_inconnu_n_est_jamais_retenu():
    assert odds_api._tournoi_retenu("tennis_itf_us_open") is False


def test_la_decouverte_rend_les_memes_cles():
    catalogue = [{"key": k, "active": True, "has_outrights": False} for k in (
        "tennis_atp_us_open", "tennis_wta_adelaide_international",
        "tennis_atp_adelaide_international", "tennis_atp_challenger_lyon")]
    assert set(odds_api.discover_tennis_keys("k", catalogue=catalogue)) == {
        "tennis_atp_us_open", "tennis_wta_adelaide_international",
        "tennis_atp_adelaide_international"}


# ── 15. net.open_with_retry ────────────────────────────────────────────

class _Ouvreur:
    def __init__(self, journal):
        self.journal = journal

    def open(self, req, timeout=None):
        self.journal.append("proxy")
        raise urllib.error.URLError("Tunnel connection failed: 402 Payment Required")


def test_l_echec_du_proxy_ne_coute_aucune_tentative(monkeypatch):
    import core.net as net
    journal = []
    net.reset()
    monkeypatch.setattr(net, "opener_for", lambda source: _Ouvreur(journal))

    def direct(req, timeout=None):
        journal.append("direct")
        return "réponse"
    monkeypatch.setattr(net.urllib.request, "urlopen", direct)
    try:
        assert net.open_with_retry("espn", "req", 5, tentatives=1) == "réponse"
    finally:
        net.reset()
    assert journal == ["proxy", "direct"]


def test_les_tentatives_de_transport_restent_bornees(monkeypatch):
    import core.net as net
    journal = []
    monkeypatch.setattr(net, "opener_for", lambda source: None)

    def direct(req, timeout=None):
        journal.append("direct")
        raise TimeoutError("timed out")
    monkeypatch.setattr(net.urllib.request, "urlopen", direct)
    with pytest.raises(TimeoutError):
        net.open_with_retry("espn", "req", 5, tentatives=3)
    assert journal == ["direct"] * 3


# ── C. Mesure des books candidats retirée côté sources ─────────────────

def test_plus_aucune_mesure_des_books_candidats_dans_les_sources():
    import core.harvester as harvester
    import core.titan007 as t7
    for mod in (t7, harvester):
        src = inspect.getsource(mod)
        assert "_mesure_books" not in src and "mesure_books" not in src, mod.__name__


# ── D. Matchbook : un événement illisible se dit en WARNING ────────────

def test_un_evenement_matchbook_illisible_est_compte_et_dit(monkeypatch, caplog):
    from datetime import datetime, timedelta, timezone

    import core.matchbook as mb
    debut = (datetime.now(timezone.utc) + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    ev = {"id": 1, "name": "A vs B", "start": debut, "in-running-flag": False, "markets": []}

    class _R:
        status_code = 200

        def json(self):
            return {"events": [ev], "total": 1}

    monkeypatch.setattr(mb.requests, "get", lambda *a, **k: _R())

    def boom(*_a, **_k):
        raise KeyError("forme inattendue")
    monkeypatch.setattr(mb, "_match_odds", boom)
    with caplog.at_level(logging.WARNING, logger=mb.log.name):
        assert mb.fetch_matchbook_prices(sports=["soccer"], hours_ahead=24) == {}
    assert "1 événement(s) illisible(s)" in caplog.text
