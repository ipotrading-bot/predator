"""
tests/test_odds_api_io.py — core/odds_api_io.py.

Cette source redonne accès au prix SOFT (1xbet & co.) par une voie
authentifiée, là où le LineFeed des mêmes books est filtré par IP depuis les
runners GitHub. Formes de réponse vérifiées en direct le 2026-08-20 avec la
clé du projet.

Ce qui est verrouillé ici :
- le COÛT : 1 requête calendrier + 1 par LOT DE DIX événements
  (`/v3/odds/multi`), jamais une par match — c'est ce qui rend 500 req/jour
  suffisantes pour ~40 scans ;
- le budget journalier partagé, qui s'arrête AVANT d'appeler ;
- le choix de la LIGNE PRINCIPALE parmi la douzaine de handicaps/totaux
  publiés : prendre la première retiendrait une ligne extrême cotée
  1.01/8.60, sans rapport avec celle que le moteur compare au sharp ;
- la conversion vers les formes exactes du moteur (`odds_1xbet`,
  `spreads_1xbet` avec `point`/`away_point`, `totals_1xbet`) ;
- un book sharp parmi les sélectionnés ressort en `odds_pinnacle` ;
- seuls les matchs `pending` entrent dans un scan pré-match.
"""
import logging

import pytest

import core.odds_api_io as oai


class _Resp:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status
        self.text = "" if payload is None else "body"

    def json(self):
        if self._payload is None:
            raise ValueError("illisible")
        return self._payload


def _event(eid, home, away, status="pending", date="2030-01-01T18:00:00Z"):
    return {"id": eid, "home": home, "away": away, "status": status, "date": date,
            "league": {"name": "Ligue Test"}, "sport": {"slug": "football"}}


def _ml(home, draw, away):
    return {"name": "ML", "odds": [{"home": str(home), "draw": str(draw), "away": str(away)}]}


def _spread(rows):
    return {"name": "Spread", "odds": [{"hdp": h, "home": str(a), "away": str(b)} for h, a, b in rows]}


def _totals(rows):
    return {"name": "Totals", "odds": [{"hdp": h, "over": str(a), "under": str(b)} for h, a, b in rows]}


def _odds_event(eid, home, away, books):
    ev = _event(eid, home, away)
    ev["bookmakers"] = books
    return ev


def _wire(monkeypatch, events, odds_by_batch, *, books=("1xbet",),
          events_status=200, odds_status=200):
    """odds_by_batch : liste de réponses, une par appel /odds/multi."""
    calls = {"events": 0, "multi": [], "selected": 0}
    pending = list(odds_by_batch)

    def fake_get(url, timeout=None, params=None):
        if url.endswith("/bookmakers/selected"):
            calls["selected"] += 1
            return _Resp({"bookmakers": list(books), "count": len(books)})
        if url.endswith("/events"):
            calls["events"] += 1
            calls["limit"] = (params or {}).get("limit")
            if events_status != 200:
                return _Resp(None, status=events_status)
            return _Resp(events)
        if url.endswith("/odds/multi"):
            calls["multi"].append(params["eventIds"].split(","))
            calls["books_param"] = params.get("bookmakers")
            if odds_status != 200:
                return _Resp(None, status=odds_status)
            return _Resp(pending.pop(0) if pending else [])
        raise AssertionError(f"URL inattendue : {url}")

    monkeypatch.setattr(oai.requests, "get", fake_get)
    oai.reset_cache()
    return calls


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("ODDS_API_IO_BOOKMAKERS", raising=False)
    monkeypatch.setattr(oai, "get_secret", lambda name, **kw: None)
    monkeypatch.setattr(oai, "_SELECTED_PAUSE_S", 0)
    oai.reset_cache()
    yield
    oai.reset_cache()


def test_no_key_means_no_network(monkeypatch):
    touched = []
    monkeypatch.setattr(oai.requests, "get", lambda *a, **k: touched.append(a))
    assert oai.fetch_sport("soccer") == []
    assert touched == []


def test_unknown_sport_is_ignored():
    assert oai.fetch_sport("quidditch", api_key="k") == []


def test_cost_is_one_events_call_plus_one_per_ten_events(monkeypatch):
    events = [_event(i, f"H{i}", f"A{i}") for i in range(25)]
    batches = [[_odds_event(i, f"H{i}", f"A{i}", {"1xbet": [_ml(2.0, 3.4, 3.6)]})
                for i in range(s, min(s + 10, 25))] for s in (0, 10, 20)]
    calls = _wire(monkeypatch, events, batches)
    out = oai.fetch_sport("soccer", api_key="k")
    assert calls["events"] == 1
    assert [len(b) for b in calls["multi"]] == [10, 10, 5]
    assert len(out) == 25


def test_only_pending_events_are_scanned(monkeypatch):
    events = [_event(1, "A", "B", status="settled"), _event(2, "C", "D", status="live"),
              _event(3, "E", "F", status="pending")]
    calls = _wire(monkeypatch, events,
                  [[_odds_event(3, "E", "F", {"1xbet": [_ml(2.0, 3.4, 3.6)]})]])
    out = oai.fetch_sport("soccer", api_key="k")
    assert calls["multi"] == [["3"]]
    assert [m["match"] for m in out] == ["E vs F"]


def test_markets_map_to_engine_shapes(monkeypatch):
    ev = _odds_event(1, "Getafe", "Partizan", {"1xbet": [
        _ml(1.34, 4.8, 10.0),
        _spread([(-1.25, 1.88, 1.92), (-1.5, 2.136, 1.71), (-1.0, 1.53, 2.21)]),
        _totals([(2.25, 1.89, 1.91), (5.5, 15.0, 1.016)]),
    ]})
    _wire(monkeypatch, [_event(1, "Getafe", "Partizan")], [[ev]])
    (m,) = oai.fetch_sport("soccer", api_key="k")
    assert m["odds_1xbet"] == {"1": 1.34, "X": 4.8, "2": 10.0}
    # ligne principale = prix les plus proches, pas la première publiée
    principale = lambda d: {k: v for k, v in d.items() if k not in ("ladder", "books", "prix_books")}
    assert principale(m["spreads_1xbet"]) == {"home": 1.88, "away": 1.92,
                                              "point": -1.25, "away_point": 1.25}
    assert principale(m["totals_1xbet"]) == {"over": 1.89, "under": 1.91, "point": 2.25}
    # Chaque côté de chaque barreau connaît son book (2026-09-08)
    assert m["spreads_1xbet"]["books"] == {"home": "1xbet", "away": "1xbet"}
    assert all(r["books"] == {"over": "1xbet", "under": "1xbet"} for r in m["totals_1xbet"]["ladder"])
    assert m["h2h_par_book"] == {"1xbet": {"1": 1.34, "X": 4.8, "2": 10.0}}
    # L'échelle garde TOUTES les lignes cotées, la principale en tête —
    # sans elle, deux sources qui choisissent chacune la leur ne se
    # rencontrent jamais (voir run_engine._aligner_sur_meme_ligne).
    assert [r["point"] for r in m["spreads_1xbet"]["ladder"]] == [-1.25, -1.5, -1.0]
    assert [r["away_point"] for r in m["spreads_1xbet"]["ladder"]] == [1.25, 1.5, 1.0]
    assert [r["point"] for r in m["totals_1xbet"]["ladder"]] == [2.25, 5.5]
    assert m["sport"] == "soccer" and "sport_id" not in m
    assert m["commence_time"] == "2030-01-01T18:00:00Z"


def test_extreme_line_is_never_taken_as_the_main_one(monkeypatch):
    """Une ligne à 1.01/8.60 existe toujours dans le catalogue du book."""
    ev = _odds_event(1, "A", "B", {"1xbet": [
        _ml(2.0, 3.4, 3.6),
        _totals([(5.5, 15.0, 1.016), (1.25, 1.195, 3.72), (2.5, 1.9, 1.9)]),
    ]})
    _wire(monkeypatch, [_event(1, "A", "B")], [[ev]])
    (m,) = oai.fetch_sport("soccer", api_key="k")
    assert m["totals_1xbet"]["point"] == 2.5


def test_le_nul_hors_football_reste_efface_en_observation(monkeypatch, caplog):
    """Un 1X2 à trois issues hors football est un pari de temps
    réglementaire (INCIDENTS.md « 1xbet cote le hockey en temps
    réglementaire »). Le correctif qui garderait son nul — et le ferait
    refuser — est EN OBSERVATION depuis le 2026-12-13 : le nul reste effacé,
    et le cas est journalisé."""
    import logging
    ev = _odds_event(1, "Fever", "Wings", {"1xbet": [_ml(2.6, 12.0, 1.55)]})
    _wire(monkeypatch, [_event(1, "Fever", "Wings")], [[ev]])
    with caplog.at_level(logging.INFO, logger="PREDATOR.odds_api_io"):
        (m,) = oai.fetch_sport("basketball", api_key="k")
    assert m["odds_1xbet"] == {"1": 2.6, "X": 0.0, "2": 1.55}
    assert "OBSERVATION 1X2" in caplog.text and "nul 12.00" in caplog.text


def test_sharp_book_becomes_odds_pinnacle(monkeypatch):
    ev = _odds_event(1, "A", "B", {
        "1xbet": [_ml(2.30, 3.40, 3.10)],
        "Betfair Exchange": [_ml(2.42, 3.55, 3.20)],
    })
    _wire(monkeypatch, [_event(1, "A", "B")], [[ev]], books=("1xbet", "Betfair Exchange"))
    (m,) = oai.fetch_sport("soccer", api_key="k")
    assert m["odds_pinnacle"] == {"1": 2.42, "X": 3.55, "2": 3.20}
    assert m["odds_1xbet"] == {"1": 2.30, "X": 3.40, "2": 3.10}


def test_chaque_ligne_porte_son_book_al_adalah_2026_09_07(monkeypatch):
    """2026-09-07 : « Al-Adalah +0.5 @ 1.85 » sortait du line shopping
    Bet365 + 1xbet sous une fiche « 1XBET » ; 1xbet ne cotait que +0.25 et
    +0.75. Depuis le 2026-09-08 les deux books sont d'exécution : la ligne
    +0.5 entre, attribuée à Bet365 ; les quarts restent à 1xbet ; le 1X2
    est un bloc par book, jamais un maximum par issue."""
    ev = _odds_event(1, "Al-Adalah", "Al-Saqer", {
        "Bet365": [_ml(3.60, 3.70, 2.30), _spread([(0.5, 1.85, 1.95)])],
        "1xbet":  [_ml(3.55, 3.65, 2.26), _spread([(0.25, 2.13, 1.70), (0.75, 1.53, 2.40)])],
    })
    calls = _wire(monkeypatch, [_event(1, "Al-Adalah", "Al-Saqer")], [[ev]],
                  books=("Bet365", "1xbet"))
    (m,) = oai.fetch_sport("soccer", api_key="k")
    assert m["odds_1xbet"] == {"1": 3.55, "X": 3.65, "2": 2.26}      # bloc de référence : 1xbet
    assert m["h2h_par_book"] == {"1xbet": {"1": 3.55, "X": 3.65, "2": 2.26},
                                 "bet365": {"1": 3.60, "X": 3.70, "2": 2.30}}
    par_point = {r["point"]: r for r in m["spreads_1xbet"]["ladder"]}
    assert set(par_point) == {0.25, 0.5, 0.75}
    assert par_point[0.5]["books"] == {"home": "bet365", "away": "bet365"}
    assert par_point[0.25]["books"] == {"home": "1xbet", "away": "1xbet"}
    assert calls["books_param"] == "Bet365,1xbet"
    assert "odds_pinnacle" not in m


def test_deux_books_sur_la_meme_ligne_meilleur_prix_par_cote(monkeypatch):
    ev = _odds_event(1, "A", "B", {
        "1xbet":  [_ml(2.0, 3.3, 3.6), _totals([(2.5, 1.90, 1.95)])],
        "Bet365": [_ml(2.0, 3.3, 3.6), _totals([(2.5, 1.95, 1.90)])],
    })
    _wire(monkeypatch, [_event(1, "A", "B")], [[ev]], books=("1xbet", "Bet365"))
    (m,) = oai.fetch_sport("soccer", api_key="k")
    t = m["totals_1xbet"]
    assert (t["over"], t["under"]) == (1.95, 1.95)
    assert t["books"] == {"over": "bet365", "under": "1xbet"}


def test_un_compte_sans_book_d_execution_ne_demande_rien(monkeypatch, caplog):
    calls = _wire(monkeypatch, [_event(1, "A", "B")], [], books=("Betano", "Bwin"))
    with caplog.at_level(logging.WARNING, logger="PREDATOR.odds_api_io"):
        assert oai.fetch_sport("soccer", api_key="k") == []
    assert calls["events"] == 0 and calls["multi"] == []
    assert any("1xbet" in r.getMessage() for r in caplog.records)


def test_un_book_sharp_en_second_slot_est_toujours_demande(monkeypatch):
    calls = _wire(monkeypatch, [_event(1, "A", "B")], [[]], books=("1xbet", "Betfair Exchange"))
    oai.fetch_sport("soccer", api_key="k")
    assert calls["books_param"] == "1xbet,Betfair Exchange"


def test_les_majeures_passent_avant_le_cap(monkeypatch):
    """2026-09-07 : 235 matchs à 24 h, 60 lus par heure de coup d'envoi —
    Iran, Bulgarie D2, NCAA — et Serie A / LaLiga du soir dehors. Le
    calendrier est lu en entier (1 requête), trié par ligue puis par heure,
    et seul `cap` paie ses cotes."""
    evs = [_event(1, "A", "B", date="2030-01-01T17:00:00Z"),
           _event(2, "C", "D", date="2030-01-01T17:30:00Z"),
           _event(3, "Inter", "Milan", date="2030-01-01T20:45:00Z")]
    evs[0]["league"] = {"name": "Finland - Kolmonen, Western, Group 3"}
    evs[1]["league"] = {"name": "USA - NCAA"}
    evs[2]["league"] = {"name": "Italy - Serie A"}
    calls = _wire(monkeypatch, evs, [[]])
    oai.fetch_sport("soccer", api_key="k", max_events=2)
    assert calls["multi"] == [["3", "1"]], "Serie A d'abord, puis l'heure ; NCAA coupé"
    assert calls["limit"] == "240"       # le calendrier entier pour une requête


def test_la_zone_jouable_passe_avant_les_matchs_imminents(monkeypatch):
    """Le cap ne doit plus être mangé par des fantômes (2026-09-09).

    Le tri était (ligue, heure) : dans une ligue bien classée, la coupe à
    `cap` prenait les coups d'envoi les PLUS PROCHES — donc ceux qui sortent
    en fantôme sous T-2h et ne sont jamais envoyés. Mesuré sur le football
    depuis le 09-03 : 94 fantômes sur 119 lignes du harvester (79 %), délai
    moyen 105 min, contre 17 % et 308 min pour le Tier 1 payant, qui applique
    déjà cette borne. Un match imminent d'une GRANDE ligue doit désormais
    passer DERRIÈRE un match jouable d'une petite (règle n°9 : il n'est pas
    jeté, il attend la place qui reste).
    """
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    imminent = (now + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    jouable  = (now + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")

    evs = [_event(1, "Inter", "Milan", date=imminent),
           _event(2, "Petit", "Club", date=jouable)]
    evs[0]["league"] = {"name": "Italy - Serie A"}
    evs[1]["league"] = {"name": "Finland - Kolmonen, Western, Group 3"}
    calls = _wire(monkeypatch, evs, [[]])
    oai.fetch_sport("soccer", api_key="k", max_events=1)
    assert calls["multi"] == [["2"]], "le match jouable d'abord, malgré la ligue mineure"


def test_une_date_illisible_nest_pas_releguee(monkeypatch):
    """Un match qu'on n'a pas su dater garde son rang : on ne le traite pas
    en fantôme sur une simple erreur de format."""
    evs = [_event(1, "A", "B", date=""), _event(2, "C", "D", date="2030-01-01T20:00:00Z")]
    evs[0]["league"] = {"name": "Italy - Serie A"}
    evs[1]["league"] = {"name": "Finland - Kolmonen, Western, Group 3"}
    calls = _wire(monkeypatch, evs, [[]])
    oai.fetch_sport("soccer", api_key="k", max_events=1)
    assert calls["multi"] == [["1"]], "date illisible = rang de ligue normal"


def _wire_pages(monkeypatch, pages):
    """`pages` : une liste d'événements par appel /events, dans l'ordre."""
    calls = {"from": [], "multi": []}
    reste = list(pages)

    def fake_get(url, timeout=None, params=None):
        if url.endswith("/bookmakers/selected"):
            return _Resp({"bookmakers": ["1xbet"], "count": 1})
        if url.endswith("/events"):
            calls["from"].append(params["from"])
            return _Resp(reste.pop(0) if reste else [])
        if url.endswith("/odds/multi"):
            calls["multi"].append(params["eventIds"].split(","))
            return _Resp([])
        raise AssertionError(f"URL inattendue : {url}")

    monkeypatch.setattr(oai.requests, "get", fake_get)
    oai.reset_cache()
    return calls


def test_le_calendrier_du_foot_se_lit_en_pages_2026_10_03(monkeypatch):
    """Samedi 2026-10-03 : ~940 matchs de foot sur 24 h, `/events` n'en rend
    que les 240 plus proches — aux scans de 11:10 et 13:10 les 120 payés
    étaient tous sous T-150 min. Une page PLEINE appelle la suivante, qui
    repart de la dernière date rendue + 1 s ; une page courte arrête."""
    monkeypatch.setattr(oai, "EVENTS_LIMIT", 2)
    p1 = [_event(1, "A", "B", date="2030-01-01T14:00:00Z"),
          _event(2, "C", "D", date="2030-01-01T14:00:00Z")]
    p2 = [_event(3, "E", "F", date="2030-01-01T16:00:00Z"),
          _event(4, "G", "H", date="2030-01-01T18:45:00Z")]
    p3 = [_event(5, "I", "J", date="2030-01-01T20:00:00Z")]
    calls = _wire_pages(monkeypatch, [p1, p2, p3, [_event(6, "K", "L")]])
    oai.fetch_sport("soccer", api_key="k", hours_ahead=24 * 3650, max_events=2)
    assert len(calls["from"]) == 3, "la page courte (p3) arrête la lecture"
    assert calls["from"][1:] == ["2030-01-01T14:00:01Z", "2030-01-01T18:45:01Z"]


def test_la_pagination_est_bornee_et_reservee_au_foot(monkeypatch):
    """Budget chiffré (règle 13) : au plus 4 requêtes de plus par scan pour
    le football, 1 pour le football américain (2026-10-08 : la NCAA retirée
    reste rendue par `/events` et peut sortir la NFL de la page). Monter ces
    nombres ou paginer un autre sport, c'est rouvrir le budget de 400 req/j
    — pas un réglage silencieux."""
    assert oai.EVENTS_PAGES == {"soccer": 5, "americanfootball": 2}
    monkeypatch.setattr(oai, "EVENTS_LIMIT", 2)
    monkeypatch.setitem(oai.MAX_EVENTS_PAR_SPORT, "soccer", 2)

    def pleine(i):
        return [_event(10 * i + 1, f"A{i}", f"B{i}", date=f"2030-01-01T1{i}:00:00Z"),
                _event(10 * i + 2, f"C{i}", f"D{i}", date=f"2030-01-01T1{i}:30:00Z")]

    calls = _wire_pages(monkeypatch, [pleine(i) for i in range(9)])
    oai.fetch_sport("soccer", api_key="k", hours_ahead=24 * 3650)
    assert len(calls["from"]) == 5
    calls = _wire_pages(monkeypatch, [pleine(i) for i in range(9)])
    oai.fetch_sport("basketball", api_key="k", hours_ahead=24 * 3650, max_events=2)
    assert len(calls["from"]) == 1
    calls = _wire_pages(monkeypatch, [pleine(i) for i in range(9)])
    oai.fetch_sport("americanfootball", api_key="k", hours_ahead=24 * 3650, max_events=2)
    assert len(calls["from"]) == 2, "football américain : une seconde page, pas plus"


def test_une_page_suivante_en_panne_garde_les_precedentes(monkeypatch):
    monkeypatch.setattr(oai, "EVENTS_LIMIT", 2)
    p1 = [_event(1, "A", "B", date="2030-01-01T14:00:00Z"),
          _event(2, "C", "D", date="2030-01-01T15:00:00Z")]
    calls = _wire_pages(monkeypatch, [p1, {"error": "x"}])
    oai.fetch_sport("soccer", api_key="k", hours_ahead=24 * 3650, max_events=2)
    assert calls["multi"] == [["1", "2"]]


def test_un_match_a_prix_d_exchange_se_paie_d_abord(monkeypatch):
    """odds-api.io ne sert aucun book sharp : un match sans prix sharp ne
    produit pas d'edge. Le 2026-10-03, 78 matchs jouables cotés par
    Matchbook/Smarkets restaient dehors pendant qu'on payait autre chose.
    Dans la zone jouable, celui qui a son prix d'exchange passe devant une
    ligue mieux classée qui n'en a pas — mais jamais devant la zone jouable
    s'il est imminent."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    imminent = (now + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    jouable  = (now + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    evs = [_event(1, "Inter", "Milan", date=jouable),
           _event(2, "Telstar", "Dordrecht", date=jouable),
           _event(3, "Brooklyn", "Rhode Island", date=imminent)]
    evs[0]["league"] = {"name": "Italy - Serie A"}
    evs[1]["league"] = {"name": "Netherlands - Eerste Divisie"}
    evs[2]["league"] = {"name": "USA - USL, Championship"}
    prix = {"telstar_dordrecht": {"home": "Telstar", "away": "Dordrecht", "1": 2.1, "2": 3.4},
            "brooklyn_rhode island": {"home": "Brooklyn", "away": "Rhode Island",
                                      "1": 2.0, "2": 3.5}}
    calls = _wire(monkeypatch, evs, [[]])
    oai.declarer_prix_exchange(prix)
    oai.fetch_sport("soccer", api_key="k", max_events=3)
    assert calls["multi"] == [["2", "1", "3"]]
    # Sans prix déclaré, le tri d'avant : la ligue classée d'abord.
    calls = _wire(monkeypatch, evs, [[]])
    oai.fetch_sport("soccer", api_key="k", max_events=3)
    assert calls["multi"] == [["1", "2", "3"]]


def test_le_moteur_declare_les_prix_d_exchange_avant_le_tier_2():
    """Le tri ne vaut que si le moteur pose les prix AVANT d'appeler
    odds-api.io : déplacer l'appel après le harvest le rendrait muet."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "run_engine.py").read_text("utf-8")
    pose = src.index("_declarer_prix_exchange(exchange_prices)")
    assert pose < src.index("xbet_matches = fetch_matches()")
    assert pose < src.index("xbet_matches = (_odds_api_io_all(")


def test_le_cap_du_foot_est_120_les_autres_60():
    assert oai.cap_pour("soccer") == 120
    assert oai.cap_pour("tennis") == oai.cap_pour("basketball") == 60
    assert oai.EVENTS_LIMIT == 240        # honoré par le serveur, mesuré 2026-09-07


def test_event_without_moneyline_is_dropped(monkeypatch):
    ev = _odds_event(1, "A", "B", {"1xbet": [_totals([(2.5, 1.9, 1.9)])]})
    _wire(monkeypatch, [_event(1, "A", "B")], [[ev]])
    assert oai.fetch_sport("soccer", api_key="k") == []


# ── Budget et bookmakers ──────────────────────────────────────────────

def test_daily_budget_stops_before_any_call(monkeypatch, caplog):
    touched = []
    monkeypatch.setattr(oai.requests, "get", lambda *a, **k: touched.append(a))
    monkeypatch.setattr(oai.daily_quota, "spent", lambda bucket: oai.DAILY_BUDGET)
    with caplog.at_level(logging.WARNING, logger="PREDATOR.odds_api_io"):
        assert oai.fetch_sport("soccer", api_key="k") == []
    assert touched == []
    assert any("budget journalier" in r.getMessage() for r in caplog.records)


def test_budget_exhausted_mid_cycle_keeps_what_was_fetched(monkeypatch):
    events = [_event(i, f"H{i}", f"A{i}") for i in range(20)]
    batches = [[_odds_event(i, f"H{i}", f"A{i}", {"1xbet": [_ml(2.0, 3.4, 3.6)]})
                for i in range(0, 10)]]
    _wire(monkeypatch, events, batches)
    seq = iter([0, 0, oai.DAILY_BUDGET, oai.DAILY_BUDGET])
    # Le compteur TOTAL suit la séquence ; les compteurs PAR COMPTE (pool,
    # 2026-08-28) restent à zéro — c'est le total qui coupe ici.
    monkeypatch.setattr(oai.daily_quota, "spent",
                        lambda bucket: next(seq, oai.DAILY_BUDGET) if bucket == oai.QUOTA_BUCKET else 0)
    out = oai.fetch_sport("soccer", api_key="k")
    assert len(out) == 10          # le premier lot est conservé, pas jeté


def test_selected_bookmakers_come_from_the_account(monkeypatch):
    calls = _wire(monkeypatch, [], [], books=("1xbet", "Betano"))
    assert oai.selected_bookmakers("k") == ["1xbet", "Betano"]
    assert oai.selected_bookmakers("k") == ["1xbet", "Betano"]
    assert calls["selected"] == 1          # mémorisé pour le processus


def test_env_override_skips_the_lookup(monkeypatch):
    calls = _wire(monkeypatch, [], [])
    monkeypatch.setenv("ODDS_API_IO_BOOKMAKERS", "1xbet, Winamax FR")
    assert oai.selected_bookmakers("k") == ["1xbet", "Winamax FR"]
    assert calls["selected"] == 0


def test_no_selected_bookmaker_means_no_odds_call(monkeypatch, caplog):
    calls = _wire(monkeypatch, [_event(1, "A", "B")], [], books=())
    with caplog.at_level(logging.WARNING, logger="PREDATOR.odds_api_io"):
        assert oai.fetch_sport("soccer", api_key="k") == []
    assert calls["multi"] == [] and calls["events"] == 0
    assert any("aucun bookmaker" in r.getMessage() for r in caplog.records)


# ── Robustesse ────────────────────────────────────────────────────────

@pytest.mark.parametrize("status", [401, 429, 500])
def test_events_http_error_is_logged_and_empty(monkeypatch, caplog, status):
    _wire(monkeypatch, [], [], events_status=status)
    with caplog.at_level(logging.WARNING, logger="PREDATOR.odds_api_io"):
        assert oai.fetch_sport("soccer", api_key="k") == []
    assert any(f"HTTP {status}" in r.getMessage() for r in caplog.records)


def test_odds_http_error_stops_the_cycle(monkeypatch):
    events = [_event(i, f"H{i}", f"A{i}") for i in range(20)]
    calls = _wire(monkeypatch, events, [], odds_status=500)
    assert oai.fetch_sport("soccer", api_key="k") == []
    assert len(calls["multi"]) == 1        # on n'insiste pas sur les lots suivants


def test_network_error_is_swallowed(monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("réseau")
    monkeypatch.setattr(oai.requests, "get", boom)
    assert oai.fetch_sport("soccer", api_key="k") == []


def test_fetch_all_isolates_a_failing_sport(monkeypatch):
    def flaky(sport, hours_ahead=24):
        if sport == "basketball":
            raise RuntimeError("boom")
        return [{"match": f"{sport} match"}]

    monkeypatch.setattr(oai, "fetch_sport", flaky)
    out = oai.fetch_all(sports=["soccer", "basketball", "hockey"])
    assert {m["match"] for m in out} == {"soccer match", "hockey match"}


# ── Pool de comptes (2026-08-28) ──────────────────────────────────────
# Le plan gratuit se compte PAR COMPTE (500 req, 2 books). Le pool suit le
# contrat de core/odds_api.candidate_keys : ordonné, dédupliqué, compte
# refusé écarté et requête rejouée sur le suivant, budget par compte.

def _wire_pool(monkeypatch, events, odds_payload, *, refus=None, books_by_key=None):
    """refus : {clé: status HTTP} — le compte répond ce code à /odds/multi.
    books_by_key : {clé: [...]} — sélection propre à chaque compte."""
    refus = refus or {}
    books_by_key = books_by_key or {}
    calls = []          # (path, clé, bookmakers)

    def fake_get(url, timeout=None, params=None):
        key = params["apiKey"]
        path = url.rsplit("/v3/", 1)[1]
        calls.append((path, key, params.get("bookmakers")))
        if path == "bookmakers/selected":
            return _Resp({"bookmakers": list(books_by_key.get(key, ["1xbet"]))})
        if path == "events":
            return _Resp(events)
        if key in refus:
            return _Resp(None, status=refus[key])
        return _Resp(odds_payload)

    monkeypatch.setattr(oai.requests, "get", fake_get)
    oai.reset_cache()
    return calls


def test_le_pool_lit_KEYS_puis_KEY_et_dedoublonne(monkeypatch):
    monkeypatch.setattr(oai, "get_secret",
                        lambda name, **kw: {"ODDS_API_IO_KEYS": "a, b;b", "ODDS_API_IO_KEY": "c"}.get(name))
    monkeypatch.setenv("ODDS_API_IO_KEY_2", "a")
    assert oai.candidate_keys() == ["a", "b", "c"]
    assert oai.candidate_keys("z") == ["z", "a", "b", "c"]     # l'explicite d'abord


def test_un_compte_refuse_est_ecarte_et_le_meme_lot_rejoue_sur_le_suivant(monkeypatch):
    events = [_event(1, "A", "B")]
    payload = [_odds_event(1, "A", "B", {"1xbet": [_ml(2.0, 3.4, 3.6)]})]
    calls = _wire_pool(monkeypatch, events, payload, refus={"k1": 429})
    out = oai.fetch_sport("soccer", api_key="k1,k2")
    assert [m["match"] for m in out] == ["A vs B"]
    multi = [(k, b) for p, k, b in calls if p == "odds/multi"]
    assert multi == [("k1", "1xbet"), ("k2", "1xbet")], "même lot, compte suivant"
    assert "k1" in oai._dead_keys


def test_les_books_sont_ceux_du_compte_qui_sert(monkeypatch):
    events = [_event(1, "A", "B")]
    payload = [_odds_event(1, "A", "B", {"Betano": [_ml(2.0, 3.4, 3.6)]})]
    calls = _wire_pool(monkeypatch, events, payload, refus={"k1": 401},
                       books_by_key={"k1": ["1xbet", "Bet365"], "k2": ["Smarkets", "1xBet"]})
    oai.fetch_sport("soccer", api_key="k1,k2")
    multi = [(k, b) for p, k, b in calls if p == "odds/multi"]
    assert multi[-1] == ("k2", "Smarkets,1xBet")


def test_le_budget_est_tenu_par_compte(monkeypatch):
    # Compte #1 à son plafond du jour, #2 intact : le cycle part sur #2 sans
    # qu'aucune requête ne soit payée sur #1.
    events = [_event(1, "A", "B")]
    payload = [_odds_event(1, "A", "B", {"1xbet": [_ml(2.0, 3.4, 3.6)]})]
    calls = _wire_pool(monkeypatch, events, payload)
    plein = oai._bucket("k1")
    monkeypatch.setattr(oai.daily_quota, "spent",
                        lambda bucket: oai.DAILY_BUDGET if bucket == plein else 0)
    out = oai.fetch_sport("soccer", api_key="k1,k2")
    assert len(out) == 1
    assert {k for _p, k, _b in calls} == {"k2"}


def test_le_rythme_porte_sur_le_total_des_comptes(monkeypatch):
    # Deux comptes = 2 × DAILY_BUDGET : le rythme s'ouvre sur ce total.
    seen = {}
    monkeypatch.setattr(oai.daily_quota, "paced_allowance",
                        lambda budget, floor, now=None: seen.setdefault("budget", budget) and 0)
    _wire_pool(monkeypatch, [], [])
    oai.fetch_sport("soccer", api_key="k1,k2")
    assert seen["budget"] == 2 * oai.DAILY_BUDGET


def test_tous_les_comptes_refuses_rend_vide_sans_exception(monkeypatch, caplog):
    events = [_event(1, "A", "B")]
    calls = _wire_pool(monkeypatch, events, [], refus={"k1": 403, "k2": 401})
    with caplog.at_level(logging.WARNING, logger="PREDATOR.odds_api_io"):
        assert oai.fetch_sport("soccer", api_key="k1,k2") == []
    assert sum(1 for p, _k, _b in calls if p == "odds/multi") == 2
    assert sum("écarté" in r.getMessage() for r in caplog.records) == 2


def test_probe_rend_un_etat_par_compte(monkeypatch):
    _wire_pool(monkeypatch, [], [], books_by_key={"k1": ["1xbet", "Bet365"], "k2": []})
    ok, detail = oai.probe("k1,k2")
    assert ok and "2 compte(s)" in detail and "#1: books=['1xbet', 'Bet365']" in detail


# ── Une panne de `bookmakers/selected` n'est pas « aucun book » (2026-10-10) ──
# Scan de 11:10 : UN HTTP 502 → liste vide mémorisée → seul compte écarté pour
# tout le run → 0 match d'odds-api.io, scan vert, « budget atteint (136/400) ».

def _selected_en_panne(monkeypatch, pannes: int):
    """`bookmakers/selected` rend 502 `pannes` fois, puis 1xbet."""
    vus = {"selected": 0}

    def fake_get(url, timeout=None, params=None):
        assert url.endswith("/bookmakers/selected"), url
        vus["selected"] += 1
        if vus["selected"] <= pannes:
            return _Resp(None, status=502)
        return _Resp({"bookmakers": ["1xbet"]})

    monkeypatch.setattr(oai.requests, "get", fake_get)
    oai.reset_cache()
    return vus


def test_selected_502_passager_est_retente(monkeypatch):
    vus = _selected_en_panne(monkeypatch, pannes=1)
    assert oai.selected_bookmakers("k1") == ["1xbet"]
    assert vus["selected"] == 2 and oai.books_lus("k1")


def test_selected_en_panne_n_est_pas_memorise(monkeypatch):
    vus = _selected_en_panne(monkeypatch, pannes=oai._SELECTED_ESSAIS)
    assert oai.selected_bookmakers("k1") == [] and not oai.books_lus("k1")
    # La question est reposée : la panne est finie, les books reviennent.
    assert oai.selected_bookmakers("k1") == ["1xbet"]
    assert vus["selected"] == oai._SELECTED_ESSAIS + 1


def test_panne_de_selected_ne_tue_pas_le_compte(monkeypatch):
    _selected_en_panne(monkeypatch, pannes=99)
    status, body, key = oai._request(
        "events", lambda k: {"x": 1} if oai.usable_bookmakers(k) else None, ["k1"], "soccer")
    assert (status, body, key) == (0, None, None)
    assert oai.live_keys(["k1"]) == ["k1"]


def test_compte_reellement_sans_book_reste_ecarte(monkeypatch):
    def fake_get(url, timeout=None, params=None):
        return _Resp({"bookmakers": []})
    monkeypatch.setattr(oai.requests, "get", fake_get)
    oai.reset_cache()
    assert oai._request("events", lambda k: None if not oai.usable_bookmakers(k) else {},
                        ["k1"], "soccer") == (0, None, None)
    assert oai.live_keys(["k1"]) == []
