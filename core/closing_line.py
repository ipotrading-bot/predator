"""
core/closing_line.py — closing-line capture off the scan feed itself.

WHY THIS EXISTS
---------------
core/audit_engine.py's capture_closing_lines() prices signals with the
web-search oracle (core/oracle.py), which only ever returns ONE number: the
ML/DNB favourite's price. So totals_over/totals_under/spreads_home/
spreads_away were skipped before spending any budget — they could never get
a `clv_pct_real`, on any schedule. That is exactly backwards from where the
money goes: measured 2026-08-01, totals+spreads win 38.9% (n=95) against
58.1% for h2h (n=74), z=2.48. The markets that most need the closing line to
confirm or kill them were the only ones we could not measure.

The fix is not a second data source. Every scan (golden_hour/engine/
deep_scan) ALREADY downloads Pinnacle+Circa+CRIS h2h, totals AND spreads for
every event it looks at — core/odds_api.py parses all three and run_engine.py
throws away everything it doesn't emit a signal on. Golden Hour's window is
T-120min, i.e. squarely inside the closing-line neighbourhood. So capture is
a free rider on data already paid for: no extra OddsAPI request, no extra
quota, no extra scheduler to be unreliable. Whichever scan happens to be the
last one before kickoff leaves behind the closing price, per market, on the
exact line we bet.

CONTRACT
--------
  - clv_pct_real = (xbet_odd / closing_price_of_the_SAME_side_and_line − 1)
    × 100. Positive = the price we got beat the close. Same formula and sign
    convention as the oracle path, so core/learning_layer.py's _clv_stats()
    consumes both without knowing which produced a row.
  - The closing price is built with the SAME maths as the entry price in
    run_engine.py's _process_* (consensus over pinnacle/circa/cris; Power-
    devigged DNB for soccer h2h). A closing price computed differently from
    the entry price would put drift in the formula that isn't market
    movement.
  - A market whose LINE moved (Over 2.5 → Over 2.75, −1.5 → −2.0) is not the
    bet we made. We refuse to grade it rather than compare two different
    bets: nothing is written, and a LINEMOVE line is logged. Quantifying a
    line move as a price delta needs a model this repo doesn't have.
  - Writes go through update_signal_fields() (plain UPDATE). Never
    update_signal_fields() — this runs repeatedly on a still-live signal and
    delete-then-insert would expose the row to loss, and hand it a new id,
    on every single refresh.
"""
import json
import logging
import re
from datetime import datetime, timedelta, timezone

from core.constants import (CLOSING_LINE_COLS, CLOSING_LINE_WINDOW_MIN,
                            CLOSING_SRC_EXCHANGE, CLOSING_SRC_ODDSAPI)
from core.exchange_match import lookup_exchange
from core.db import update_signal_fields
from core.match_reel import fenetre_jumeau_min
from core.math_engine import calc_dnb
from core.paim_engine import calculate_consensus_price, resolve_selection_side

log = logging.getLogger("PREDATOR.closing")

# A closing price only counts if it is for the same line. 0.01 absorbs float
# noise from the "2.5" → 2.5 round trip, nothing else: a 0.25 line move is a
# different bet.
LINE_TOLERANCE = 0.01

# PostgREST `in.(...)` goes in the query string; chunk the id list so a scan
# returning many near-kickoff events can't build a URL the server rejects.
_ID_CHUNK = 40

_TRAILING_NUMBER = re.compile(r"(-?\+?\d+(?:\.\d+)?)\s*$")


# ── Pourquoi une capture n'a PAS eu lieu (2026-09-21) ─────────────────
# Mesuré sur les lignes réglées post-A6 : 105/135 en zone jouable (77,8 %) et
# 73/142 en fantôme (51,4 %) portent un `clv_pct_real`. Donc ~36 % des lignes
# réglées n'en portent aucun. Or le CLV converge ~3× plus vite que le résultat
# (core/learning_layer.py, _CLV_MIN_SAMPLES=15 contre _MIN_SAMPLES=20) et c'est
# la base du frein de dérive des seuils (_derive_excedent) : chaque capture perdue
# coûte plus cher qu'une ligne de résultat perdue.
#
# Ce module énumérait DÉJÀ quatre causes possibles dans ses logs — et n'en
# attribuait AUCUNE. On ne pouvait donc pas savoir laquelle corriger. Ici on
# COMPTE, on ne devine pas : la correction viendra après la mesure, jamais
# avant. Rien ici ne change une capture ; c'est de l'instrumentation pure.
CAUSES_NON_CAPTURE = (
    "sans_cote_exchange",       # l'exchange ne cote pas ce match (état normal)
    "ligne_illisible",          # `selection_name` ne rend pas de point exploitable
    "ligne_absente_echelle",    # la ligne pariée n'est pas un barreau de l'échelle
    "ligne_bougee",             # la ligne a bougé : ce n'est plus le même pari
    "selection_non_resolue",    # h2h dont la sélection n'est ni un côté ni l'autre
    "sans_prix_de_nul",         # h2h sans cote de nul : pas de DNB reconstituable
)

_causes: dict = {}


def reset_causes() -> None:
    """Remet les compteurs à zéro.

    APPELÉ PAR L'APPELANT, UNE FOIS PAR RUN, et non par chaque passe : les
    deux passes (`capture_from_exchange` puis `capture_from_scan`) tournent
    dans le même run, et un reset par passe ferait que la seconde effacerait
    le décompte de la première. Le total d'un run est la somme des deux.
    Un run de CI est un processus neuf, donc un oubli de reset ne cumule
    jamais d'un run sur l'autre — mais les tests, eux, doivent reset."""
    _causes.clear()


def note_cause(cause: str, combien: int = 1) -> None:
    """Compte une non-capture. Lève sur une cause inconnue : un code inventé
    ne doit pas se perdre dans un compteur que personne ne relira."""
    if cause not in CAUSES_NON_CAPTURE:
        raise ValueError(f"cause de non-capture inconnue : {cause!r}")
    _causes[cause] = _causes.get(cause, 0) + combien


def causes_courantes() -> dict:
    """Copie des compteurs de la passe en cours, causes nulles omises."""
    return {c: _causes[c] for c in CAUSES_NON_CAPTURE if _causes.get(c)}


def _resume_causes() -> str:
    cc = causes_courantes()
    return " ".join(f"{c}={n}" for c, n in cc.items()) if cc else "aucune"


# Une clé `meta` PAR JOUR, sur le patron de core.source_adapter._SCORECARD_KEY
# (JSON dans `meta`, jamais de table dédiée pour un compteur). Journalière parce
# que le rapport hebdo doit pouvoir lire une fenêtre : un compteur cumulatif
# unique ne dirait jamais si la situation s'améliore.
CAUSES_KEY = "closing_causes_{jour}"


def persister_causes(sb, now: datetime | None = None) -> dict:
    """VIDANGE le décompte du run dans le total du jour (`meta`). Ne lève JAMAIS.

    Additif (lecture puis somme) et non écrasant : plusieurs runs écrivent la
    même clé dans la journée. Rend le total du jour APRÈS ajout, ou {} si rien
    n'a pu être écrit — un compteur en panne ne doit jamais faire échouer une
    capture ni un scan.

    SÉMANTIQUE DE VIDANGE, et c'est volontaire : après une écriture réussie les
    compteurs en mémoire sont remis à zéro, donc la fonction est IDEMPOTENTE.
    `run_engine.run()` a plusieurs sorties (le chemin « zéro match » sort avant
    la fin normale, et il peut suivre une capture), or il faut appeler la
    vidange à chacune sans risquer de compter deux fois. Sans cette remise à
    zéro, deux appels doubleraient le total du jour en silence."""
    cc = causes_courantes()
    if not sb or not cc:
        return {}
    jour = (now or datetime.now(timezone.utc)).strftime("%Y%m%d")
    cle = CAUSES_KEY.format(jour=jour)
    total = dict(cc)
    try:
        row = sb.table("meta").select("value").eq("key", cle).maybe_single().execute()
        if row and row.data and row.data.get("value"):
            deja = json.loads(row.data["value"])
            total = {c: int(deja.get(c, 0)) + cc.get(c, 0)
                     for c in set(deja) | set(cc)}
    except Exception as e:
        log.debug("closing causes: lecture impossible (%s)", e)
    try:
        sb.table("meta").upsert(
            {"key": cle, "value": json.dumps(total, ensure_ascii=False),
             "updated_at": datetime.now(timezone.utc).isoformat()},
            on_conflict="key").execute()
    except Exception as e:
        log.warning("closing causes: écriture impossible (%s)", e)
        return {}
    reset_causes()          # vidange : voir la docstring (idempotence)
    return total


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ── Le tennis se clôture à l'heure de l'EXCHANGE (2026-10-22) ──────────
#
# L'heure d'un match de tennis chez les fournisseurs de cotes est un « pas
# avant » : le match suit le précédent sur le court. Remesuré le 2026-10-22
# sur 27 matchs (30/09-17/10) contre ESPN : médiane +15 min, mais 5 matchs
# partis 2 h 20 à 3 h 30 après l'heure affichée (Wuhan surtout), et une source
# à +7 h 15 (Sun–Bucsa, 03/10). La capture s'arrêtant à l'heure AFFICHÉE
# (`kickoff >= now`), la clôture de ces matchs était relevée 2 à 3,5 h trop
# tôt : un CLV mesuré loin de la vraie clôture.
#
# Matchbook, lui, tient l'heure à jour : sondé le 2026-10-22 à 10:27, les
# matchs en cours portaient leur vrai début (08:50, 09:11, 09:16…) avec
# `in-running-flag`, que core/matchbook.py écarte déjà, et les matchs à venir
# une estimation à la minute. Pour le tennis seul, le coup d'envoi de la
# capture est donc celui de la ligne d'exchange appariée, borné à la fenêtre
# de jumeau du tennis (core/match_reel, 12 h) : au-delà, la ligne appariée ne
# peut pas être le même match et l'heure affichée reste la règle. Le reste du
# contrat ne bouge pas : prix pré-match seulement, `now <= kickoff <= horizon`.
_SPORTS_HEURE_EXCHANGE = frozenset({"tennis"})


def _sport_a_heure_exchange(m: dict) -> bool:
    return (m.get("sport") or "").lower() in _SPORTS_HEURE_EXCHANGE


def _kickoff_de_cloture(m: dict, row: dict | None, annonce: datetime | None) -> datetime | None:
    """Coup d'envoi qui borne la capture : l'heure de l'exchange pour le
    tennis quand elle est plausible pour CE match, l'heure affichée sinon."""
    if not annonce or not _sport_a_heure_exchange(m):
        return annonce
    exch = _parse_time((row or {}).get("commence_time"))
    if not exch:
        return annonce
    if abs((exch - annonce).total_seconds()) > fenetre_jumeau_min(m.get("sport")) * 60:
        return annonce
    return exch


def _selection_point(selection_name: str) -> float | None:
    """The line embedded in a selection: "Over 2.5" → 2.5, "PSG -1.5" → -1.5.

    run_engine._emit stores the line only inside this string (there is no
    dedicated column), so this is the only way to tell whether the closing
    market is still quoting the bet we made. Returns None when no number is
    present — the caller must then refuse to grade rather than assume.
    """
    m = _TRAILING_NUMBER.search(selection_name or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace("+", ""))
    except ValueError:
        return None


def _consensus(sources: dict, sport: str) -> float:
    """Weighted sharp consensus, falling back to Pinnacle alone.

    run_engine discards a VOLATILE market (sources disagree beyond the CV
    limit) because it will not BET into one. Here the bet already exists and
    we are only measuring where it closed — Pinnacle on its own is still a
    valid closing reference, and dropping the measurement would silently
    reintroduce the "no CLV for this market" hole this module exists to fill.
    """
    price, _, is_volatile, _ = calculate_consensus_price(sources, sport)
    if price > 1.01 and not is_volatile:
        return price
    pin = float(sources.get("pinnacle") or 0.0)
    return pin if pin > 1.01 else 0.0


def _sources_for(event: dict, prefix: str, side_key: str) -> dict:
    """{"pinnacle": 1.95, "circa": 1.97, ...} for one side of one market."""
    out: dict = {}
    for src in ("pinnacle", "circa", "cris"):
        block = event.get(f"{prefix}_{src}") or {}
        price = float(block.get(side_key, 0) or 0)
        if price > 1.01:
            out[src] = price
    return out


def capture_from_exchange(sb, matches: list[dict], exchange_prices: dict,
                          now: datetime | None = None,
                          window_min: int = CLOSING_LINE_WINDOW_MIN) -> int:
    """Price active h2h signals off the exchange prices this scan already
    downloaded. Returns the number of signals updated.

    WHY. capture_from_scan() above rides the OddsAPI payload — dead since
    2026-08-26 (ODDS_API_ENABLED defaults to 0), so the only remaining path
    was audit_engine's web-search oracle: h2h favourite only, on the scans'
    own Groq budget. Meanwhile every scan, REPRICE included, already fetches
    sharp Matchbook prices for the edge computation and throws them away for
    closing purposes. This is a free, exact, hourly closing price.

    ⚠️ IT TAKES THE RAW PRICE DICT, NOT THE ENRICHED MATCHES, AND THAT IS THE
    WHOLE POINT. run_engine._enrich_from_exchange only overwrites
    `odds_pinnacle` on matches that have NO sharp price:

        if pin["1"] > 1.01 and pin["2"] > 1.01 and not m["_estimated"]: continue

    When this was written (August 2026) api-sports served Pinnacle on every
    football fixture (source removed on 2026-09-03) — so on precisely the
    matches that carried signals, `odds_pinnacle` was still the entry
    Pinnacle price and `_exchange` was never set. The same holds today for
    any match whose sharp price came with the harvest. Reading the enriched match would therefore store the ENTRY
    price as the closing price: clv_pct_real ≈ 0 on every row, a green run,
    and a silent lie. We look the market up ourselves instead.

    h2h, TOTALS AND SPREADS. Until 2026-09-08 this path was h2h only, on the
    grounds that the exchange payload did not carry the LINE we bet. It does
    now: core/matchbook.py and core/smarkets.py return the whole ladder
    (`totals.ladder` / `spreads.ladder`, one rung per point, mid prices), so
    `_exchange_line_close` looks up the EXACT rung of our bet (LINE_TOLERANCE)
    and refuses when it is absent — same contract as _line_market_close,
    never a neighbouring line. Measured 2026-09-08 19:30: 6 active signals
    past kickoff without a close, all totals/spreads from Tier 2.
    """
    if not sb or not matches or not exchange_prices:
        return 0
    now = now or datetime.now(timezone.utc)
    horizon = now + timedelta(minutes=window_min)

    # `kickoff >= now` is load-bearing, same as capture_from_scan: once the
    # match has started the exchange quotes an in-play price. Au tennis, ce
    # kickoff est celui de l'exchange (voir _kickoff_de_cloture) : l'heure
    # affichée peut être passée alors que le match n'a pas commencé.
    in_window: dict[str, tuple] = {}
    sans_cote = 0
    for m in matches:
        annonce = _parse_time(m.get("commence_time"))
        if not annonce:
            continue
        en_fenetre = now <= annonce <= horizon
        if not en_fenetre and not _sport_a_heure_exchange(m):
            continue
        if not en_fenetre:
            marge = timedelta(minutes=fenetre_jumeau_min(m.get("sport")))
            if not (now - marge <= annonce <= horizon + marge):
                continue
        mid = str(m.get("id") or "")
        if not mid:
            continue
        row = lookup_exchange(m, exchange_prices)
        if not (row and float(row.get("1") or 0) > 1.01 and float(row.get("2") or 0) > 1.01):
            if not en_fenetre:
                continue      # hors fenêtre affichée : rien à compter
            # Branche muette jusqu'au 2026-09-02 : un signal MLB à T-20 min
            # a perdu sa clôture ici sans une ligne de log, alors que le
            # scan venait d'apparier le même match sur Matchbook. Un compte
            # agrégé suffit — logger chaque match sans cote spammerait
            # (l'exchange ne cote pas tout, c'est l'état normal).
            sans_cote += 1
            continue
        kickoff = _kickoff_de_cloture(m, row, annonce)
        if not (now <= kickoff <= horizon):
            continue
        if kickoff != annonce:
            log.info("CLOSE HEURE | %s — heure exchange %s, affichée %s",
                     m.get("match") or mid, kickoff.strftime("%H:%M"),
                     annonce.strftime("%H:%M"))
        in_window[mid] = (m, row, kickoff)
    if sans_cote:
        note_cause("sans_cote_exchange", sans_cote)
        log.info("CLOSE SKIP | %d match(s) en fenêtre sans cote exchange "
                 "exploitable (appariement raté ou marché non coté)", sans_cote)
    if not in_window:
        return 0

    signals = _fetch_signals(sb, list(in_window))
    if not signals:
        return 0

    captured = 0
    for sig in signals:
        mk = sig.get("market_key") or ""
        if mk != "h2h" and not mk.startswith(("totals_", "spreads_")):
            continue
        entry = in_window.get(str(sig.get("match_id") or ""))
        if not entry:
            continue
        match, row, kickoff = entry
        try:
            price = (_exchange_h2h_close(sig, match, row) if mk == "h2h"
                     else _exchange_line_close(sig, row))
        except Exception as e:                          # never let one odd
            log.warning("exchange close [%s]: %s", sig.get("match"), e)   # payload kill the scan
            continue
        if not price:
            continue

        xbet_odd = float(sig.get("xbet_odd") or 0.0)
        if xbet_odd <= 1.01:
            continue
        clv_real = round((xbet_odd / price - 1) * 100, 2)

        ok = update_signal_fields(sb, sig["id"], {
            "closing_pinnacle_price": round(float(price), 4),
            "clv_pct_real":           clv_real,
            "closing_captured_at":    now.isoformat(),
            "closing_source":         CLOSING_SRC_EXCHANGE,
        }, optional_cols=frozenset(CLOSING_LINE_COLS))
        if ok:
            captured += 1
            log.info("CLOSING LINE | %s | %s %s | bet %.3f -> close %.3f | CLV_real %+.2f%% "
                     "| T-%s | %s", sig.get("match"), mk, sig.get("selection_name"),
                     xbet_odd, price, clv_real, _lead_time(kickoff, now),
                     row.get("_source", "exchange"))
        else:
            log.error("Failed to persist exchange closing line for signal %s", sig.get("id"))

    if captured:
        log.info("📉 Closing line (exchange): %d signal(s) priced — 0 extra request", captured)
    log.info("CLOSING CAUSES (exchange) | %s", _resume_causes())
    return captured


def _exchange_line_close(sig: dict, row: dict) -> float | None:
    """Closing mid price of a totals/spreads side, from the exchange LADDER.

    The bet's line lives only in `selection_name` ("Over 2.5", "Moss FK -1.5"
    — the TEAM's own line, i.e. `point` for spreads_home, `away_point` for
    spreads_away, exactly as run_engine labelled it). The rung must match
    within LINE_TOLERANCE, else no CLV: a neighbouring line is another bet.
    `lookup_exchange` already flipped the row (sign included) when the
    exchange named the match the other way round."""
    mk = sig.get("market_key") or ""
    bet_point = _selection_point(sig.get("selection_name") or "")
    if bet_point is None:
        note_cause("ligne_illisible")
        log.info("CLOSE SKIP | %s %s — ligne illisible dans '%s'",
                 sig.get("match"), mk, sig.get("selection_name"))
        return None
    marche, side = mk.split("_", 1)
    bloc = row.get(marche) or {}
    rungs = bloc.get("ladder") or ([bloc] if bloc else [])
    for r in rungs:
        try:
            if marche == "totals":
                pt = abs(float(r.get("point")))
                cible = abs(bet_point)
            elif side == "home":
                pt, cible = float(r.get("point")), bet_point
            else:
                pt = float(r["away_point"]) if r.get("away_point") is not None else -float(r.get("point"))
                cible = bet_point
        except (TypeError, ValueError):
            continue
        if abs(pt - cible) <= LINE_TOLERANCE:
            price = float(r.get(side) or 0.0)
            return price if price > 1.01 else None
    note_cause("ligne_absente_echelle")
    log.info("LINEMOVE | %s %s — ligne %s absente de l'échelle exchange (%d barreau(x)) — no CLV",
             sig.get("match"), mk, bet_point, len(rungs))
    return None


def _exchange_h2h_close(sig: dict, match: dict, row: dict) -> float | None:
    """Closing price of the side this h2h signal backs, from an exchange row.

    Same contract as _h2h_close: resolve our selection against the match's own
    team names, then re-derive the price the way _process_h2h did at ENTRY —
    DNB for football, raw ML otherwise. An exchange row carries a single book,
    so there is no consensus to compute; the price IS the reference.

    ⚠️ FOOTBALL WITHOUT A DRAW PRICE IS REFUSED, NOT DOWNGRADED. Matchbook
    quotes 1/X/2 (core/matchbook.py, one_x_two market) but the enrichment path
    tolerates X = 0.0, and calc_dnb returns 0.0 on a missing draw. Falling back
    to the raw moneyline would compare a DNB entry price against an ML close —
    a wrong CLV, silently, on the sport that carries every signal we have.
    """
    side = resolve_selection_side(sig.get("selection_name") or "",
                                  match.get("home", ""), match.get("away", ""))
    if side is None:
        note_cause("selection_non_resolue")
        log.info("CLOSE SKIP | %s h2h — selection '%s' resolves to neither side",
                 sig.get("match"), sig.get("selection_name"))
        return None

    ours, theirs = ("1", "2") if side else ("2", "1")
    sport = (sig.get("sport") or match.get("sport") or "").lower()
    if sport == "soccer":
        draw = float(row.get("X") or 0.0)
        if draw <= 1.01:
            note_cause("sans_prix_de_nul")
            log.info("CLOSE SKIP | %s h2h — exchange sans prix de nul, un DNB ne peut "
                     "pas se comparer à un moneyline", sig.get("match"))
            return None
        price = calc_dnb(float(row.get(ours) or 0.0), float(row.get(theirs) or 0.0), draw)
    else:
        price = float(row.get(ours) or 0.0)
    return price if price > 1.01 else None


def _h2h_close(sig: dict, event: dict, sport: str) -> float | None:
    """Closing price of the side this h2h signal actually backs.

    Resolves our selection against the event's own two team names rather
    than trusting position, and re-derives the price the same way
    _process_h2h did at entry (DNB for soccer, raw ML otherwise). Unlike the
    oracle path this does NOT care whether our side is still the favourite —
    both sides are in the payload, so a flipped favourite is priced normally
    instead of yielding clv_pct_real=None.
    """
    side = resolve_selection_side(sig.get("selection_name") or "",
                                  event.get("home", ""), event.get("away", ""))
    if side is None:
        note_cause("selection_non_resolue")
        log.info("CLOSE SKIP | %s h2h — selection '%s' resolves to neither side",
                 sig.get("match"), sig.get("selection_name"))
        return None

    ours, theirs = ("1", "2") if side else ("2", "1")
    if sport == "soccer":
        sources = {}
        for src in ("pinnacle", "circa", "cris"):
            block = event.get(f"odds_{src}") or {}
            dnb = calc_dnb(float(block.get(ours, 0) or 0),
                           float(block.get(theirs, 0) or 0),
                           float(block.get("X", 0) or 0))
            if dnb > 1.01:
                sources[src] = dnb
    else:
        sources = _sources_for(event, "odds", ours)
    price = _consensus(sources, sport)
    return price or None


def _line_market_close(sig: dict, event: dict, sport: str,
                       prefix: str, side_key: str, point_key: str) -> float | None:
    """Closing price for a totals/spreads side, refusing a moved line."""
    pin = event.get(f"{prefix}_pinnacle") or {}
    if not pin:
        return None

    bet_point   = _selection_point(sig.get("selection_name") or "")
    close_point = pin.get(point_key)
    if close_point is None and point_key == "away_point":
        # _extract_spreads only records away_point when both sides were
        # present; the away line is the mirror of the home one.
        home_point = pin.get("point")
        close_point = -float(home_point) if home_point is not None else None
    if bet_point is None or close_point is None:
        note_cause("ligne_illisible")
        log.info("CLOSE SKIP | %s %s — line unknown (bet=%s close=%s)",
                 sig.get("match"), sig.get("market_key"), bet_point, close_point)
        return None
    if abs(float(close_point) - bet_point) > LINE_TOLERANCE:
        note_cause("ligne_bougee")
        log.info("LINEMOVE | %s %s — bet %.2f closed %.2f, not the same bet — no CLV",
                 sig.get("match"), sig.get("market_key"), bet_point, float(close_point))
        return None

    price = _consensus(_sources_for(event, prefix, side_key), sport)
    return price or None


def closing_price_for(sig: dict, event: dict) -> float | None:
    """Sharp closing price for this signal's exact market/side/line, or None
    when the scan payload cannot answer for that bet."""
    sport = sig.get("sport") or event.get("sport") or "soccer"
    mkey  = sig.get("market_key") or ""
    if mkey == "h2h":
        return _h2h_close(sig, event, sport)
    if mkey in ("totals_over", "totals_under"):
        return _line_market_close(sig, event, sport, "totals",
                                  mkey.split("_")[1], "point")
    if mkey in ("spreads_home", "spreads_away"):
        side = mkey.split("_")[1]
        return _line_market_close(sig, event, sport, "spreads", side,
                                  "point" if side == "home" else "away_point")
    return None


def _fetch_signals(sb, match_ids: list[str]) -> list[dict]:
    rows: list[dict] = []
    for i in range(0, len(match_ids), _ID_CHUNK):
        chunk = match_ids[i:i + _ID_CHUNK]
        try:
            res = (sb.table("signals")
                   .select("*")
                   .eq("status", "active")
                   .in_("match_id", chunk)
                   .limit(200)
                   .execute())
            rows.extend(res.data or [])
        except Exception as e:
            log.warning("closing-line signal fetch: %s", e)
    return rows


def _lead_time(kickoff: datetime | None, now: datetime) -> str:
    """"37min" / "2h14" — how far ahead of kickoff this price was taken.
    Logged on every capture so a sparse run is visible in the job output
    rather than hidden behind a column called closing_pinnacle_price."""
    if not kickoff:
        return "?"
    mins = int((kickoff - now).total_seconds() // 60)
    if mins < 0:
        return "?"
    return f"{mins}min" if mins < 60 else f"{mins // 60}h{mins % 60:02d}"


def capture_from_scan(sb, events: list[dict], now: datetime | None = None,
                      window_min: int = CLOSING_LINE_WINDOW_MIN) -> int:
    """Price every active signal whose event is in this scan and kicks off
    within `window_min`. Returns the number of signals updated.

    Called from run_engine.run() right after fetch_odds(), on the raw event
    list (not the MAX_MATCHES-truncated one, and not the portfolio-balanced
    signals): measuring a bet we already placed has nothing to do with how
    many new bets this scan is allowed to emit.

    Re-running is the point, not a waste: each scan overwrites the previous
    price, so the last scan before kickoff wins and the stored value
    converges on the true close. `closing_captured_at` records when the
    surviving price was taken, so a consumer can tell a T-10min close from a
    T-3h price instead of trusting the column name.
    """
    if not sb or not events:
        return 0
    now = now or datetime.now(timezone.utc)
    horizon = now + timedelta(minutes=window_min)

    # `kickoff >= now` is load-bearing: once a match has started the feed
    # carries live/in-play prices, which are not a closing line.
    in_window = {}
    for ev in events:
        kickoff = _parse_time(ev.get("commence_time"))
        if not kickoff or not (now <= kickoff <= horizon):
            continue
        if ev.get("id"):
            in_window[str(ev["id"])] = (ev, kickoff)
    if not in_window:
        return 0

    signals = _fetch_signals(sb, list(in_window))
    if not signals:
        return 0

    captured = 0
    for sig in signals:
        entry = in_window.get(str(sig.get("match_id") or ""))
        if not entry:
            continue
        event, kickoff = entry
        try:
            price = closing_price_for(sig, event)
        except Exception as e:                      # never let one odd payload
            log.warning("closing price [%s %s]: %s",                # kill the scan
                        sig.get("match"), sig.get("market_key"), e)
            continue
        if not price:
            continue

        xbet_odd = float(sig.get("xbet_odd") or 0.0)
        if xbet_odd <= 1.01:
            continue
        clv_real = round((xbet_odd / price - 1) * 100, 2)

        ok = update_signal_fields(sb, sig["id"], {
            "closing_pinnacle_price": round(float(price), 4),
            "clv_pct_real":           clv_real,
            "closing_captured_at":    now.isoformat(),
            "closing_source":         CLOSING_SRC_ODDSAPI,
        }, optional_cols=frozenset(CLOSING_LINE_COLS))
        if ok:
            captured += 1
            log.info("CLOSING LINE | %s | %s %s | bet %.3f -> close %.3f | CLV_real %+.2f%% | T-%s",
                     sig.get("match"), sig.get("market_key"), sig.get("selection_name"),
                     xbet_odd, price, clv_real, _lead_time(kickoff, now))
        else:
            log.error("Failed to persist closing line for signal %s", sig.get("id"))

    if captured:
        log.info("📉 Closing line (scan feed): %d signal(s) priced — 0 extra OddsAPI credits",
                 captured)
    log.info("CLOSING CAUSES (scan feed) | %s", _resume_causes())
    return captured
