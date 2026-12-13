"""
tests/test_audit_1212_sources.py — gardiens des correctifs de l'audit du
2026-12-12, zone SOURCES DE COTES. Tests purs : réseau et base stubbés.

1. Fusion de sources : un repli sharp (titan007 / odds-api.io sans book
   d'exécution) n'entre jamais dans le bloc d'un book d'exécution.
2. Un book d'EXECUTION_BOOKS absent de tous les blocs reçus est dit.
3. odds-api.io : un refus sur `bookmakers/selected` passe au compte suivant.
4. `rotate_odds_key.py --prune` ne retire ni clé épuisée ni clé injoignable,
   et n'écrit jamais un pool vide.
7. OddsAPI : aucun marché payé qui ne soit lu.
8. titan007 : toute requête émise est comptée.
10. Pannes de compteur / secret / pré-vol / découverte en WARNING.
11. Matchbook / Smarkets : une réponse de forme inattendue ne lève pas.
12. OddsAPI : un match mal formé ne fait pas perdre le reste de la ligue.
"""
import importlib.util
import logging
from pathlib import Path

import pytest

import core.harvester as harvester
import core.odds_api as odds_api
import core.odds_api_io as oai
from core import daily_quota
from core.constants import EXECUTION_BOOKS

# Les vraies fonctions, capturées AVANT que conftest ne neutralise le module.
_SPENT_REEL = daily_quota.spent
_DB_REEL = daily_quota._db


# ── 1. Fusion : le repli sharp ne touche jamais un bloc d'exécution ────────

_XBET = {"1": 2.05, "X": 3.30, "2": 3.60}
_PIN = {"1": 2.14, "X": 3.45, "2": 3.80}


def _oai_match(bloc=None, sharp=None):
    """Forme de core/odds_api_io._to_match : `odds_1xbet` EST le bloc."""
    m = {"id": "oai_1", "match": "Arsenal vs Fulham", "home": "Arsenal", "away": "Fulham",
         "sport": "soccer", "commence_time": "2030-01-01T18:00:00Z"}
    if bloc:
        b = dict(bloc)
        m["odds_1xbet"], m["h2h_par_book"] = b, {"1xbet": b}
    else:
        m["odds_1xbet"] = dict(sharp)          # repli sharp, comme _to_match
    if sharp:
        m["odds_pinnacle"] = dict(sharp)
    return m


def _t7_match(par_book=None, sharp=None):
    """Forme de core/titan007.fetch_matches : `odds_1xbet` = soft OU sharp."""
    m = {"id": "t7_1", "match": "Arsenal vs Fulham", "home": "Arsenal", "away": "Fulham",
         "sport": "soccer", "commence_time": "2030-01-01T18:00:00Z",
         "_soft_source": "titan007"}
    if par_book:
        m["h2h_par_book"] = {b: dict(v) for b, v in par_book.items()}
        m["odds_1xbet"] = m["h2h_par_book"][min(m["h2h_par_book"], key=EXECUTION_BOOKS.index)]
    else:
        m["odds_1xbet"] = dict(sharp)
    if sharp:
        m["odds_pinnacle"] = dict(sharp)
    return m


def _recolter(monkeypatch, oai_rows, t7_rows):
    monkeypatch.setattr(harvester, "_fetch_from_odds_api_io", lambda sid: oai_rows)
    monkeypatch.setattr(harvester, "_t7_fetch", lambda: t7_rows)
    monkeypatch.setattr(harvester, "_measure_consensus", lambda sid, merged: None)
    (m,) = harvester._fetch_multi_book(harvester._T7_SPORT_ID)
    return m


def test_le_pinnacle_de_titan007_n_entre_pas_dans_le_bloc_1xbet(monkeypatch):
    # Le scénario de l'audit : odds-api.io a le vrai 1xbet, titan007 n'a que
    # Pinnacle. Avant : bloc 1xbet = {2.14, 3.45, 3.80}, DNB 1,52 au lieu de 1,43.
    m = _recolter(monkeypatch, [_oai_match(bloc=_XBET)], [_t7_match(sharp=_PIN)])
    assert m["h2h_par_book"] == {"1xbet": _XBET}
    assert m["odds_1xbet"] == _XBET
    assert m["odds_pinnacle"] == _PIN            # le sharp, lui, est bien recopié
    assert m["_soft_source"] == "odds_api_io"


def test_le_repli_sharp_d_odds_api_io_cede_au_vrai_bloc_de_titan007(monkeypatch):
    # Sens inverse : odds-api.io sans book d'exécution (repli sharp), titan007
    # avec 1xbet. Avant : `odds_1xbet` = maximum par issue des deux, sans bloc.
    exchange = {"1": 2.20, "X": 3.50, "2": 3.90}
    m = _recolter(monkeypatch, [_oai_match(sharp=exchange)], [_t7_match(par_book={"1xbet": _XBET}, sharp=_PIN)])
    assert m["h2h_par_book"] == {"1xbet": _XBET}
    assert m["odds_1xbet"] == _XBET
    assert m["odds_pinnacle"] == exchange        # celui de l'existant reste


def test_deux_replis_sharp_ne_fabriquent_pas_un_prix_soft(monkeypatch):
    exchange = {"1": 2.20, "X": 3.30, "2": 3.70}
    m = _recolter(monkeypatch, [_oai_match(sharp=exchange)], [_t7_match(sharp=_PIN)])
    assert m["odds_1xbet"] == exchange
    assert "h2h_par_book" not in m


# ── 2. Book d'exécution absent de tous les blocs ──────────────────────────

def test_books_absents_derive_d_execution_books():
    seul_ref = [{"h2h_par_book": {EXECUTION_BOOKS[0]: dict(_XBET)}}]
    assert harvester.books_absents(seul_ref) == list(EXECUTION_BOOKS[1:])
    # Un barreau de totaux attribué à chaque book suffit à le dire « servi ».
    ladder = [{"point": 2.5, "over": 1.9, "under": 1.9,
               "books": {"over": b, "under": EXECUTION_BOOKS[0]}} for b in EXECUTION_BOOKS]
    tous = seul_ref + [{"totals_1xbet": {**ladder[0], "ladder": ladder}}]
    assert harvester.books_absents(tous) == []


def test_un_book_absent_est_dit_une_fois_par_recolte(monkeypatch, caplog):
    if len(EXECUTION_BOOKS) < 2:
        pytest.skip("un seul book d'exécution")
    monkeypatch.setattr(harvester, "_fetch_multi_book",
                        lambda sid: [{"h2h_par_book": {EXECUTION_BOOKS[0]: dict(_XBET)}}])
    with caplog.at_level(logging.WARNING, logger="PREDATOR.harvester"):
        harvester.fetch_matches()
    lignes = [r for r in caplog.records if r.getMessage().startswith("BOOKS |")]
    assert len(lignes) == 1 and EXECUTION_BOOKS[1] in lignes[0].getMessage()


def test_recolte_vide_ne_crie_pas(monkeypatch, caplog):
    monkeypatch.setattr(harvester, "_fetch_multi_book", lambda sid: [])
    with caplog.at_level(logging.WARNING, logger="PREDATOR.harvester"):
        harvester.fetch_matches()
    assert not [r for r in caplog.records if r.getMessage().startswith("BOOKS |")]


# ── 3. odds-api.io : refus sur bookmakers/selected → compte suivant ───────

class _Resp:
    def __init__(self, payload, status=200, text="body"):
        self._payload, self.status_code, self.text = payload, status, text
        self.headers = {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def test_un_refus_sur_bookmakers_selected_passe_au_compte_suivant(monkeypatch):
    monkeypatch.delenv("ODDS_API_IO_BOOKMAKERS", raising=False)
    monkeypatch.setattr(oai, "_SELECTED_PAUSE_S", 0)
    oai.reset_cache()
    appels = []

    def fake_get(url, timeout=None, params=None):
        cle = params["apiKey"]
        appels.append((url.rsplit("/v3/", 1)[-1], cle))
        if cle == "K1":
            return _Resp(None, status=401)
        if url.endswith("/bookmakers/selected"):
            return _Resp({"bookmakers": ["1xbet"]})
        return _Resp([{"id": 1}])

    monkeypatch.setattr(oai.requests, "get", fake_get)

    def _params(k):
        books = oai.usable_bookmakers(k)
        return {"sport": "football", "bookmakers": ",".join(books)} if books else None

    try:
        status, body, key = oai._request("events", _params, ["K1", "K2"], "soccer")
    finally:
        dead = dict(oai._dead_keys)
        oai.reset_cache()
    assert (status, key) == (200, "K2")
    assert body == [{"id": 1}]
    assert "K1" in dead
    assert ("events", "K2") in appels


# ── 4. rotate_odds_key --prune ────────────────────────────────────────────

def _rotate():
    chemin = Path(__file__).resolve().parent.parent / "scripts" / "rotate_odds_key.py"
    spec = importlib.util.spec_from_file_location("rotate_odds_key_test", chemin)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("status, corps, attendu", [
    (401, '{"error_code":"INVALID_KEY","message":"Invalid api key"}', True),
    (403, "Forbidden", True),
    (401, '{"error_code":"OUT_OF_USAGE_CREDITS"}', False),     # à sec : revient le 1er
    (200, "", False),                                          # 200 à 0 crédit
    (None, "Connection refused", False),                       # injoignable
    (500, "", False),
    (429, "", False),
])
def test_seul_un_refus_definitif_retire_une_cle(status, corps, attendu):
    assert _rotate().a_retirer(status, corps) is attendu


def _prune(monkeypatch, rot, sondes, statuts):
    ecrits = []
    monkeypatch.setattr(rot, "invalidate", lambda *a: None)
    monkeypatch.setattr(rot, "candidate_keys", lambda *a: list(sondes))
    monkeypatch.setattr(rot, "probe_key", lambda k: sondes[k])
    monkeypatch.setattr(rot, "_statut", lambda k: statuts[k])
    monkeypatch.setattr(rot, "get_db", lambda **k: ecrits.append("db") or None)
    monkeypatch.setattr(rot.sys, "argv", ["rotate_odds_key.py", "--prune"])
    return rot.main(), ecrits


def test_prune_garde_une_cle_epuisee_ou_injoignable(monkeypatch):
    rot = _rotate()
    code, ecrits = _prune(monkeypatch, rot,
                          {"A" * 20: (True, "OK"),
                           "B" * 20: (False, "quota épuisé — restantes=0"),
                           "C" * 20: (False, "appel impossible : timeout")},
                          {"B" * 20: (200, ""), "C" * 20: (None, "timeout")})
    assert code == 0 and ecrits == []            # rien à retirer : rien n'est écrit


def test_prune_n_ecrit_jamais_un_pool_vide(monkeypatch):
    rot = _rotate()
    code, ecrits = _prune(monkeypatch, rot,
                          {"A" * 20: (False, "HTTP 401")},
                          {"A" * 20: (401, '{"error_code":"INVALID_KEY"}')})
    assert code == 1 and ecrits == []


# ── 7. OddsAPI : aucun marché payé sans être lu ───────────────────────────

def _issue_h2h(sport_type):
    out = [{"name": "Home", "price": 2.0}, {"name": "Away", "price": 2.0}]
    return out + ([{"name": "Draw", "price": 3.3}] if sport_type == "soccer" else [])


def _ev_complet(sport_type):
    marches = [
        {"key": "h2h", "outcomes": _issue_h2h(sport_type)},
        {"key": "spreads", "outcomes": [{"name": "Home", "price": 1.9, "point": -1.5},
                                        {"name": "Away", "price": 1.9, "point": 1.5}]},
        {"key": "totals", "outcomes": [{"name": "Over", "price": 1.9, "point": 40.5},
                                       {"name": "Under", "price": 1.9, "point": 40.5}]},
    ]
    books = [odds_api.PINNACLE_KEY] + [odds_api.ODDS_API_BOOK_KEYS[b] for b in EXECUTION_BOOKS
                                       if b in odds_api.ODDS_API_BOOK_KEYS]
    return {"id": "e1", "home_team": "Home", "away_team": "Away",
            "commence_time": "2030-01-01T18:00:00Z",
            "bookmakers": [{"key": k, "markets": marches} for k in books]}


@pytest.mark.parametrize("sport_type", sorted(odds_api._MARKETS_BY_SPORT))
def test_chaque_marche_paye_est_lu(sport_type):
    """Un marché dans `_MARKETS_BY_SPORT` coûte un crédit par achat : s'il
    n'est pas lu par `_parse_event`, c'est un crédit jeté (rugby à XIII,
    handicaps payés et ignorés jusqu'au 2026-12-12)."""
    ev = odds_api._parse_event(_ev_complet(sport_type), sport_type)
    assert ev is not None
    for marche in odds_api._MARKETS_BY_SPORT[sport_type].split(","):
        if marche != "h2h":
            assert f"{marche}_1xbet" in ev, f"{sport_type} : {marche} payé, jamais lu"


# ── 8. titan007 : requête émise = requête comptée ─────────────────────────

def test_titan007_compte_les_requetes_sans_reponse(monkeypatch):
    import core.titan007 as t7
    comptees = []
    monkeypatch.setattr(t7.daily_quota, "add", lambda bucket, n: comptees.append(n))
    monkeypatch.setattr(t7, "_get", lambda url: None)          # 404 / timeout
    assert t7.fetch_odds("123") == {}
    assert t7.fetch_fixtures() == []
    assert comptees == [1, 1]


# ── 10. Pannes en WARNING ─────────────────────────────────────────────────

class _BaseEnPanne:
    def table(self, *_a, **_k):
        raise RuntimeError("base injoignable")


def test_compteur_illisible_en_warning(monkeypatch, caplog):
    monkeypatch.setattr(daily_quota, "_db", lambda: _BaseEnPanne())
    with caplog.at_level(logging.WARNING, logger="PREDATOR.daily_quota"):
        assert _SPENT_REEL("x") == 0
    assert any("lecture impossible" in r.getMessage() for r in caplog.records)


def test_compteur_sans_credentials_reste_discret(monkeypatch, caplog):
    import core.db as db

    def sans(**_k):
        raise db.MissingCredentialsError("pas de clé")

    monkeypatch.setattr(db, "get_db", sans)
    with caplog.at_level(logging.WARNING, logger="PREDATOR.daily_quota"):
        assert _DB_REEL() is None
    assert not caplog.records


def test_secret_illisible_en_warning(monkeypatch, caplog):
    from core import secret_store
    monkeypatch.setattr(secret_store, "get_db", lambda **k: _BaseEnPanne())
    with caplog.at_level(logging.WARNING, logger="PREDATOR.secret_store"):
        assert secret_store._from_supabase("X") is None
    assert any("lecture X impossible" in r.getMessage() for r in caplog.records)


def test_prevol_en_panne_en_warning(monkeypatch, caplog):
    monkeypatch.setattr(odds_api.requests, "get", lambda *a, **k: _Resp(None, status=500))
    with caplog.at_level(logging.WARNING, logger="PREDATOR.odds_api"):
        assert odds_api._events_in_window("k", "soccer_epl", "a", "b") == (None, None)
    assert any("pré-vol soccer_epl" in r.getMessage() for r in caplog.records)


def test_decouverte_tennis_en_panne_en_warning(monkeypatch, caplog):
    def boom(*_a, **_k):
        raise OSError("coupé")

    monkeypatch.setenv("TENNIS_DYNAMIC", "1")
    monkeypatch.setattr(odds_api.requests, "get", boom)
    with caplog.at_level(logging.WARNING, logger="PREDATOR.odds_api"):
        assert odds_api.discover_tennis_keys("k") == {}
    assert any("découverte des tournois" in r.getMessage() for r in caplog.records)


def test_memoire_titan007_illisible_en_warning(monkeypatch, caplog):
    import core.titan007 as t7
    monkeypatch.setattr(t7.daily_quota, "_db", lambda: _BaseEnPanne())
    with caplog.at_level(logging.WARNING, logger="PREDATOR.titan007"):
        assert t7._sans_cotes_lire() == {}
    assert any("sans-cotes illisible" in r.getMessage() for r in caplog.records)


# ── 11. Exchanges : forme de réponse inattendue ───────────────────────────

def test_matchbook_reponse_liste_ne_leve_pas(monkeypatch):
    from core import matchbook
    monkeypatch.setattr(matchbook.requests, "get", lambda *a, **k: _Resp([{"events": []}]))
    assert matchbook.fetch_matchbook_prices(["soccer"]) == {}


def test_smarkets_reponse_liste_rend_none(monkeypatch):
    from core import smarkets
    monkeypatch.setattr(smarkets, "_PAUSE_S", 0.0)
    monkeypatch.setattr(smarkets.requests, "get", lambda *a, **k: _Resp([1, 2]))
    assert smarkets._get("/events/") is None


def test_smarkets_marche_d_un_evenement_hors_fenetre_ne_leve_pas(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from core import smarkets
    debut = (datetime.now(timezone.utc) + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def fake_get(path, params=None):
        if path == "/events/":
            return {"events": [{"id": "1", "name": "A vs B", "start_datetime": debut}]}
        if path.endswith("/markets/"):
            # Le marché nomme un événement que la liste n'a pas retenu.
            return {"markets": [{"id": "m9", "event_id": "999", "state": "open",
                                 "market_type": {"name": next(iter(smarkets._WINNER_TYPES))}}]}
        return {}

    monkeypatch.setattr(smarkets, "_get", fake_get)
    assert smarkets.fetch_smarkets_prices(["soccer"]) == {}


# ── 12. OddsAPI : un match mal formé est sauté seul ───────────────────────

def test_un_match_mal_forme_ne_fait_pas_perdre_la_ligue(monkeypatch):
    bon = _ev_complet("soccer")
    mauvais = _ev_complet("soccer")
    mauvais["id"] = "e2"
    for bk in mauvais["bookmakers"]:
        bk["markets"][1]["outcomes"][0]["point"] = None       # float(None) → TypeError
    monkeypatch.setattr(odds_api, "_get_retried", lambda url, params, sk: _Resp([mauvais, bon]))
    events, *_reste = odds_api._acheter_ligue(["k"], 0, "k", "soccer_epl", "soccer",
                                              "a", "b", None)
    assert [e["id"] for e in events] == ["e1"]
