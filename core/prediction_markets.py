"""
core/prediction_markets.py — Kalshi : rôle `consensus`, jamais sharp.

ÉTAT (2026-12-13) : la mesure de consensus n'a aucun lecteur (ni émission,
ni page, ni rapport) : elle n'écrit que `meta.source_scorecard_prediction_markets`
et une ligne de log. POLYMARKET EST RETIRÉ ce jour-là : HTTP 406 à chaque
appel depuis les runners (deux par scan, ~16 requêtes/jour pour rien, log du
2026-12-12), alors que la même requête rend 200 depuis un Codespace le
2026-12-13, avec un User-Agent générique comme avec un User-Agent de la même
forme que celui de production. Le refus tient vraisemblablement à l'adresse
du runner (non prouvé : la chaîne exacte de production n'a pas été rejouée).
Aucun lecteur, aucun correctif d'en-tête démontré : retiré.

CE QUE ÇA APPORTE
-----------------
Un avis indépendant de tout bookmaker : un marché de prédiction ne recopie
personne, c'est de l'argent réel posé par des gens qui n'ont pas lu la même
ligne. Il sert à DÉTECTER un prix périmé du slate (`core/free_sources`).

⚠️ LE PIÈGE KALSHI, ÉCRIT ICI POUR NE PLUS LE REPAYER
-----------------------------------------------------
Les champs entiers historiques `yes_bid` / `yes_ask` / `volume` sont rendus
**null** par l'API publique — sur 200 marchés ouverts échantillonnés (le
2026-08-22), ZÉRO en portait. Conclure « Kalshi n'a pas de prix » serait
faux : les prix sont dans les champs `*_dollars` en CHAÎNE
(`no_ask_dollars: "0.5800"`). Ne jamais lire les champs entiers.

POURQUOI `consensus` ET PAS `sharp`
------------------------------------
Ces marchés sont peu liquides hors des grandes affiches : les matchs de
présaison NFL échantillonnés portaient un écart bid/ask de 4 cents, soit
4 points de probabilité — plus large que le seuil SUSPECT_DATA lui-même. Un
prix aussi large ne peut pas servir de fair price. Il sert à DÉTECTER un
désaccord, ce qui ne demande pas la même précision. D'où : rôle `consensus`,
et un plancher de liquidité en dessous duquel le marché est ignoré.

STATUT JURIDIQUE
----------------
API publique documentée, sans scraping, lecture seule, aucune
authentification requise pour les données de marché.
"""
import json
import logging
import os
import urllib.request

from core import daily_quota
from core.source_adapter import Fixture

log = logging.getLogger("PREDATOR.prediction_markets")

KALSHI_BASE = "https://api.elections.kalshi.com/trade-api/v2"

QUOTA_BUCKET = "prediction_markets"
DAILY_BUDGET = int(os.environ.get("PREDMKT_DAILY_BUDGET", "200"))
TIMEOUT      = int(os.environ.get("PREDMKT_TIMEOUT", "20"))

# Écart bid/ask maximal toléré, en points de probabilité. Au-delà, le « prix »
# du marché est une fourchette plus large que le désaccord qu'on cherche à
# mesurer : il n'apprend rien et il ferait du bruit dans le cross-check.
MAX_SPREAD_PTS = float(os.environ.get("PREDMKT_MAX_SPREAD_PTS", "4.0"))

# ASCII pur : un en-tête HTTP accentué a déjà valu un 403 (2026-08-22).
_UA = ("PredatorPAIM/1.0 (private non-commercial sports-betting pipeline; "
       "max 1 req/2s)")
_HEADERS = {"User-Agent": _UA, "Accept": "application/json"}

# Séries Kalshi par ligue. Volontairement courte : uniquement les compétitions
# du portefeuille où un marché par match existe ET est liquide.
KALSHI_SERIES = {
    "nfl": "KXNFLGAME", "nba": "KXNBAGAME",
    "epl": "KXEPLGAME", "ucl": "KXUCLGAME",
}


def _get_json(url: str):
    """GET JSON best-effort. Rend None sur toute panne — jamais d'exception."""
    try:
        req = urllib.request.Request(url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        log.warning("prediction_markets: %s — %s", url.split("/")[2], e)
        return None


def _dollars(rec: dict, field: str) -> float | None:
    """Lit un champ `*_dollars` (CHAÎNE) et rend une probabilité 0..1.

    Les champs entiers homonymes (`yes_bid`…) sont rendus null par l'API et ne
    doivent jamais être lus — voir le docstring du module.
    """
    raw = rec.get(field)
    if raw in (None, ""):
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if 0.0 < v < 1.0 else None


def _mid_from_kalshi(rec: dict) -> tuple:
    """(probabilité milieu, spread en points) pour un marché binaire Kalshi.

    Kalshi cote le OUI ; le NON est l'autre côté du même carnet. Quand un côté
    manque, on reconstruit par complément — c'est exact pour un marché binaire
    et ça sauve les marchés cotés d'un seul côté.
    """
    yb, ya = _dollars(rec, "yes_bid_dollars"), _dollars(rec, "yes_ask_dollars")
    nb, na = _dollars(rec, "no_bid_dollars"),  _dollars(rec, "no_ask_dollars")
    if yb is None and na is not None:
        yb = 1.0 - na
    if ya is None and nb is not None:
        ya = 1.0 - nb
    if yb is None or ya is None or ya < yb:
        return None, None
    return (yb + ya) / 2, (ya - yb) * 100


def fetch_kalshi(league: str, limit: int = 60) -> list:
    """Marchés Kalshi d'une ligue → Fixtures avec `odds` en cotes décimales.

    Un événement Kalshi = un match, éclaté en un marché binaire par issue. On
    les regroupe par `event_ticker`, ce qui reconstitue le 1X2 (ou le
    moneyline à deux issues) sans jamais lire un nom d'équipe.
    """
    series = KALSHI_SERIES.get(league)
    if not series:
        return []
    if daily_quota.spent(QUOTA_BUCKET) >= DAILY_BUDGET:
        log.warning("kalshi: budget journalier atteint — cycle ignoré")
        return []

    data = _get_json(f"{KALSHI_BASE}/markets?series_ticker={series}"
                     f"&status=open&limit={int(limit)}")
    daily_quota.add(QUOTA_BUCKET, 1)
    if not data or not isinstance(data.get("markets"), list):
        return []

    events: dict = {}
    for rec in data["markets"]:
        ev = rec.get("event_ticker")
        if not ev:
            continue
        prob, spread = _mid_from_kalshi(rec)
        if prob is None:
            continue
        if spread is not None and spread > MAX_SPREAD_PTS:
            continue                                  # carnet trop large
        events.setdefault(ev, {"legs": [], "close": rec.get("occurrence_datetime")
                                                    or rec.get("expected_expiration_time")})
        events[ev]["legs"].append((rec.get("ticker", ""), prob, rec.get("yes_sub_title") or ""))

    out = []
    for ev, blob in events.items():
        legs = blob["legs"]
        if len(legs) < 2:
            continue                                  # une seule issue cotée
        # Le TIE de Kalshi est le nul : il va au MILIEU, comme le X du 1X2
        # attendu par le moteur.
        tie    = [l for l in legs if l[0].endswith("-TIE")]
        others = [l for l in legs if not l[0].endswith("-TIE")]
        if tie:
            # Un marché à 3 issues dont une seule branche a été écartée (carnet
            # trop large) laisserait un vecteur à 2 issues qui RESSEMBLE à un
            # moneyline. Apparié par structure contre un vrai moneyline, il
            # produirait une correspondance fausse et crédible. On exige donc
            # les trois pattes, ou rien.
            if len(others) != 2:
                continue
            legs = [others[0], tie[0], others[1]]
        elif len(legs) != 2:
            continue                                  # ni 1X2 complet, ni moneyline
        odds = [round(1 / p, 4) for _, p, _ in legs if p > 0]
        if len(odds) != len(legs):
            continue
        kickoff = blob["close"]
        out.append(Fixture(
            source="kalshi", match_id=ev, kickoff=kickoff, league=league,
            home=legs[0][2], away=legs[-1][2], odds=odds, lang="en",
            raw={"tickers": [l[0] for l in legs]},
        ))
    log.info("kalshi[%s]: %d matchs cotés", league, len(out))
    return out


def fetch_consensus(league: str) -> list:
    """Le marché de prédiction d'une ligue (Kalshi seul depuis le
    2026-12-13). Best-effort."""
    return fetch_kalshi(league)


def probe() -> tuple:
    """(joignable ?, détail) — pour scripts/ops.py sources."""
    k = _get_json(f"{KALSHI_BASE}/exchange/status")
    return bool(k), "kalshi ok" if k else "kalshi injoignable"
