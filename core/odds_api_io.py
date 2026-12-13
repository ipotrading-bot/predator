"""
core/odds_api_io.py — odds-api.io : cotes SOFT (1xbet & co.), 500 req/jour.

CE QUE ÇA APPORTE
-----------------
Le modèle d'edge de PREDATOR compare une référence sharp au prix d'un book
SOFT — historiquement 1xbet, via son endpoint LineFeed. Or ce LineFeed est
injoignable depuis les runners GitHub (timeout/203, vérifié le 2026-08-20) :
le côté soft ne tenait plus que sur OddsAPI, et mourait avec lui.

odds-api.io redonne accès aux mêmes books par une voie AUTHENTIFIÉE (donc
non filtrée par IP) et licenciée — ce n'est pas un contournement du blocage
LineFeed mais un accès légitime au même prix.

Vérifié en direct le 2026-08-20 avec la clé du projet :
  GET /v3/events?sport=football&from=…&to=…   → 40 matchs à venir
  GET /v3/odds/multi?eventIds=<10>&bookmakers=1xbet
    → ML  {"home","draw","away"} | Spread {"hdp","home","away"}
      Totals {"hdp","over","under"}
soit exactement les trois marchés du moteur (h2h / spreads / totals).

BUDGET — le point de conception
-------------------------------
Les cotes se demandent PAR ÉVÉNEMENT, mais `/v3/odds/multi` en accepte DIX
par appel. Un scan coûte donc 1 requête de calendrier par page + ceil(N/10)
requêtes de cotes. Le compteur partagé de core/daily_quota.py fait
respecter le plafond journalier (`DAILY_BUDGET` par compte) entre les runs — sans lui, une journée où Tier 1 est
mort suffirait à le dépasser (voir la suspension du compte api-sports).

LES BOOKS D'EXÉCUTION (2026-09-07, élargi le 2026-09-08)
--------------------------------------------------------
Seuls les prix de `core.constants.EXECUTION_BOOKS` (1xbet, Bet365) servent
de prix soft, et seuls ces books (plus un éventuel book sharp) sont demandés
à l'API. Le line shopping entre les deux slots (2026-08-27 → 2026-09-07)
produisait des lignes que l'opérateur ne pouvait pas prendre, étiquetées
« 1xbet » sans trace du book d'origine. Depuis le 2026-09-08 il est de
retour À LIGNE ÉGALE, chaque côté de chaque barreau portant son book, et le
1X2 restant un bloc par book (`core/execution_books`, `_to_match`).

LES BOOKS SÉLECTIONNÉS
----------------------
Le plan restreint le nombre de bookmakers actifs simultanément ; le compte
est interrogé à l'exécution (`/v3/bookmakers/selected`) plutôt que codé en
dur, pour qu'un changement côté odds-api.io soit pris en compte sans
toucher au code. `ODDS_API_IO_BOOKMAKERS` (CSV) permet de forcer la liste
et d'économiser cette requête.

Si l'un des books sélectionnés est un exchange ou un book sharp (voir
SHARP_NAMES), son prix ressort en `odds_pinnacle` et le match devient
exploitable sans aucune autre source.

FOOTBALL AMÉRICAIN (2026-09-29) — la seule voie exécutable de la NFL
---------------------------------------------------------------------
La NFL était payée à OddsAPI à chaque créneau depuis l'ouverture de sa
saison (2026-09-10) sans produire UN match exploitable : OddsAPI n'y cote
pas 1xbet (`ops.py books americanfootball_nfl` : 16 matchs, 20 books,
onexbet 0/16, Pinnacle 10/16). odds-api.io, si : le même jour, 98 matchs à
7 jours (95 NCAA, 2 CFL, 1 NFL déjà ouvert), 1xbet ET Bet365 en ML, Spread
et Totals. Le prix sharp vient des exchanges, déjà branchés et gratuits :
Matchbook (sport 1) et Smarkets (`american_football_match`) cotent NFL et
NCAAF — le moteur ne le leur demandait simplement pas.
Un seul slug, trois championnats : chaque match est ROUTÉ par son libellé
de ligue (`sport_de_ligue`) — NFL → `americanfootball` ; CFL, présaison et
tout le reste sont HORS PÉRIMÈTRE et écartés AVANT la coupe, donc jamais
payés.
NCAA RETIRÉE le 2026-10-06 (décision opérateur, règle 11 : « Supprimer
ncaa, garde nfl ») : elle était routée vers `college_football` et passait
après la NFL dans la coupe ; son motif est sorti de `ROUTAGE_PAR_LIGUE`,
elle est donc hors périmètre comme la CFL. Le budget ci-dessous devient un
majorant (la NFL seule remplit rarement le cap de 30).
BUDGET (règle 13) : 1 requête de calendrier + ceil(cap/10) de cotes par
scan standard, cap `ODDS_API_IO_MAX_EVENTS_AMERICANFOOTBALL` = 30 → au plus
4 req/scan, 32 req/j sur 8 scans ; mesuré le 2026-09-28 : 287/400 en fin
de journée → ≤ 319/400 (368/400 le dimanche 09-27 → ≤ 400) ; compensé
par le baseball retiré, qui n'est plus payé ici (~24 req/j rendues). Le rythme de dépense (`paced_allowance`) reste
le garde-fou.
CRITÈRE DE RETRAIT (règle 13) — à relever le 2026-10-27 : retirer
`americanfootball` de `SPORTS` si AUCUN signal `americanfootball` ni
`college_football` n'a été émis entre le 2026-09-30 et le 2026-10-27
(`SELECT count(*) FROM signals WHERE sport IN ('americanfootball',
'college_football') AND created_at >= '2026-09-30'`), ou si ces deux sports
sont sous leur point mort (Wilson, règle 7) sur 30 lignes réglées.
REVUE DU 2026-10-27, faite le 2026-12-12 (46 jours de retard : « à relever
le » n'était pas lu par `ops.py revues`) — `americanfootball` RESTE.
Première branche : 23 signaux émis du 09-30 au 10-27 (16 NFL, 7 NCAA avant
son retrait du 10-06). Seconde branche : NFL recommandés réglés depuis le
09-30, 14-9 et 1 remboursé — 61 % [Wilson 41–78 %] pour un point mort vers
53 % à la cote moyenne de 1,90 ; n=23, le seuil de 30 n'est pas atteint.
À relire à 30 recommandés réglés.

CGU : les cotes servent au CALCUL interne. Leur redistribution telle quelle
est interdite — ne pas les republier brutes sur le dashboard public.
"""
import hashlib
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from core import daily_quota
from core.constants import EXECUTION_BOOKS
from core.secret_store import get_secret
from core.execution_books import book_canonique, est_book_execution, fusionner_lignes, ordre
from core.match_reel import _meme_camp, meme_match_reel, sans_accents
from core.source_adapter import league_rank, ligue_exclue
# Borne T-2h du fantôme et marge de retard des crons — IMPORTÉES, jamais
# recopiées (règle n°6) : le Tier 1 payant s'en sert déjà pour son pré-vol
# (core/odds_api._events_in_window), et les deux sources doivent découper la
# zone jouable au même endroit.
from core.learning_layer import _PLAYABLE_MIN_MINUTES as PLAYABLE_MIN_MINUTES
from core.odds_api import PLAYABLE_MARGIN_MIN

log = logging.getLogger("PREDATOR.odds_api_io")

BASE_URL = "https://api.odds-api.io/v3"
QUOTA_BUCKET = "odds_api_io"

# sport interne PREDATOR -> (slug odds-api.io, identifiant de récolte du
# harvester). Le nul n'a plus de drapeau : il est toujours lu (`_markets`).
SPORTS: dict[str, tuple[str, int]] = {
    "soccer":     ("football",           1),
    "tennis":     ("tennis",             3),
    "basketball": ("basketball",         4),
    "mma":        ("mixed-martial-arts", 5),
    "baseball":   ("baseball",           6),
    "hockey":     ("ice-hockey",         7),
    # Routé par ligue : voir « FOOTBALL AMÉRICAIN » en tête et sport_de_ligue.
    "americanfootball": ("american-football", 10),
}

# Sports dont le slug odds-api.io mélange plusieurs championnats : chaque
# match est rendu au sport-type du moteur par un motif de son libellé de
# ligue, DANS CET ORDRE (qui est aussi l'ordre de priorité dans la coupe).
# Un libellé qui ne matche aucun motif est hors périmètre. La présaison NFL
# était refusée avant tout jusqu'au 2026-10-06 ; DÉCISION OPÉRATEUR de ce
# jour (règle 11, « NFL présaison accepté ») : `_HORS_SAISON` est vide, et
# « USA - NFL Preseason » suit le motif « nfl » comme la saison régulière.
ROUTAGE_PAR_LIGUE: dict[str, tuple[tuple[str, str], ...]] = {
    # NCAA (« USA - College », « USA - NCAA ») RETIRÉE le 2026-10-06, décision
    # opérateur (règle 11, core.odds_api.LIGUES_RETIREES) : sans motif, ses
    # matchs sont hors périmètre comme la CFL — ni listés, ni payés.
    "americanfootball": (("nfl", "americanfootball"),),
}
_HORS_SAISON: tuple[str, ...] = ()


def _route(sport: str, league: str) -> tuple[int, str | None]:
    """(rang du motif, sport-type) — (0, sport) pour un sport non routé."""
    routes = ROUTAGE_PAR_LIGUE.get(sport)
    if routes is None:
        return 0, sport
    low = (league or "").lower()
    if any(m in low for m in _HORS_SAISON):
        return len(routes), None
    for rang, (motif, cible) in enumerate(routes):
        if motif in low:
            return rang, cible
    return len(routes), None


def sport_de_ligue(sport: str, league: str) -> str | None:
    """Sport-type du moteur pour ce libellé de ligue, ou None s'il est hors
    périmètre (« Canada - CFL », NCAA)."""
    return _route(sport, league)[1]

# Plan gratuit : 500 requêtes/jour. On garde une marge : le settlement et
# d'éventuels appels manuels passent par le même compte.
DAILY_BUDGET = int(os.environ.get("ODDS_API_IO_DAILY_BUDGET", "400"))

# ── RYTHME DE DÉPENSE (2026-08-27) ────────────────────────────────────
# Troisième source du stack à tomber sur la même panne, et c'est celle qui
# fait le plus mal : odds-api.io porte le côté SOFT, et le moteur ne peut
# pas calculer d'edge sur un match dont il n'a qu'un côté.
# Relevé le 2026-08-27 à 20:05 : « budget journalier atteint (400/400) » sur
# mma, baseball et hockey, puis 408/400 en fin de soirée. Le budget partait
# premier arrivé, premier servi — les crons du matin le raflaient et les
# scans du soir, quand le slate européen entre dans la zone jouable 2-24 h,
# repartaient sans prix soft.
# Le budget n'est pas augmenté : il est étalé (core/daily_quota).
CYCLE_COST = int(os.environ.get("ODDS_API_IO_CYCLE_COST", "12"))
MULTI_BATCH  = 10          # maximum accepté par /v3/odds/multi
MAX_EVENTS   = int(os.environ.get("ODDS_API_IO_MAX_EVENTS", "60"))

# ── CALENDRIER ENTIER, MAJEURES D'ABORD, CAP PAR SPORT (2026-09-07) ───
# `/events` coûte 1 requête quelle que soit la limite, et le serveur honore
# 240 (mesuré le 2026-09-07 : 240 rendus, 235 à venir sur 24 h). Jusque-là
# on lui demandait `limit=60` : les 60 PREMIERS PAR HEURE — Iran, Bulgarie
# D2, Arabie U21, NCAA — et Serie A comme LaLiga du soir restaient dehors
# (même défaut que titan007 le 2026-08-28, « position 62 »). On lit donc le
# calendrier en entier, on trie par priorité de ligue puis par heure
# (`source_adapter.league_rank`), et on ne PAIE les cotes que pour `cap`.
# Foot : 120. Coût : +1 requête par tranche de 10 matchs et par scan, 8 scans
# par jour → +48 req/j, soit ~290/400 sur la base de la veille (242). 240
# aurait donné ~386/400, trop juste pour le tennis et le basket qui passent
# après (règle 13 : budget chiffré ; retrait si la ligne de bilan dépasse
# 360/400 deux jours de suite).
EVENTS_LIMIT = int(os.environ.get("ODDS_API_IO_EVENTS_LIMIT", "240"))
MAX_EVENTS_PAR_SPORT = {
    "soccer": int(os.environ.get("ODDS_API_IO_MAX_EVENTS_SOCCER", "120")),
    # Budget chiffré dans l'en-tête (« FOOTBALL AMÉRICAIN ») : ≤ 4 req/scan.
    "americanfootball": int(os.environ.get("ODDS_API_IO_MAX_EVENTS_AMERICANFOOTBALL", "30")),
}


def cap_pour(sport: str) -> int:
    """Nombre maximal de matchs dont on PAIE les cotes pour ce sport."""
    return MAX_EVENTS_PAR_SPORT.get(sport, MAX_EVENTS)


# ── CALENDRIER PAGINÉ, PRIX D'EXCHANGE D'ABORD (2026-10-03) ───────────
# `/events` rend les 240 matchs les PLUS PROCHES, pas le calendrier : un
# samedi le football en compte ~940 sur 24 h, et le seul créneau de 14:00 UTC
# plus de 240. Mesuré le samedi 2026-10-03 : aux scans de 11:10 et 13:10 les
# 120 matchs payés étaient TOUS sous T-150 min (97/120 à 09:10), 0 signal ;
# 78 matchs jouables portant un prix sharp chez Matchbook/Smarkets n'ont
# jamais été lus (Eerste Divisie, J2, USL, Primera B, amicaux…). Le tri
# « zone jouable d'abord » du 09-09 ne peut rien quand les 240 rendus sont
# tous imminents : il ne trie que ce qu'on lui donne.
#   1. Le calendrier se lit en plusieurs pages (le serveur honore `from`,
#      vérifié le même jour) : la suivante repart de la dernière date rendue
#      + 1 s, tant que la page est pleine. Football, puis football
#      américain (voir plus bas) — les autres sports tiennent dans une page.
#   2. Les matchs qui ont un prix d'exchange (`declarer_prix_exchange`, posé
#      par le moteur avant le Tier 2) se paient en premier : odds-api.io ne
#      sert aucun book sharp, un match sans prix sharp ne produit pas d'edge.
# Budget (règle 13) : au plus EVENTS_PAGES − 1 = 4 requêtes de plus par scan
# standard, 8 scans → ≤ +32 req/j le samedi (~+8 en semaine, où le calendrier
# tient en deux pages), soit ≤ ~340/400. Critère de retrait,
# à relever le 2026-10-17 (samedi) : revenir à une page si la ligne de bilan
# dépasse 360/400 deux jours de suite, ou si « dont N avec prix d'exchange »
# reste à 0 sur les scans de 09 h à 13 h des deux samedis.
# REVUE DU 2026-10-17, faite le 2026-10-22 — LES 5 PAGES RESTENT. Scans du 11
# au 22/10 : 0 match de football payé sous T-150 min (120/120 le 10-03), 27 à
# 120 matchs avec prix d'exchange par scan, pic 357/400 le vendredi 16/10
# puis 325 — jamais au-dessus de 360 deux jours de suite.
# Limite connue : un créneau de plus de 240 matchs à la MÊME seconde perd
# son surplus (la page suivante repart une seconde plus tard).
# FOOTBALL AMÉRICAIN, 2 pages (2026-10-08, décision opérateur « ajouter
# maintenant »). La NCAA est hors périmètre depuis le 10-06 mais toujours
# RENDUE par `/events` : relevé le 10-08 sur 7 jours, 235 matchs College/CFL
# pour 1 seul match NFL dans la page de 240. Le samedi, les matchs
# universitaires du jour peuvent donc sortir ceux de la NFL du dimanche de
# la page, à l'entrée de la zone des 24 h. NON MESURÉ sur un scan réel : la
# seconde page ne coûte que si la première est pleine.
# Budget (règle 13) : au plus +1 req par scan standard, le samedi seulement
# (une page non pleine arrête la lecture) → ≤ +8 req/j. Critère de retrait,
# à relever le samedi 2026-10-24 : revenir à une page si la ligne de bilan
# « en N page(s) » du football américain n'affiche jamais 2 les samedis 10,
# 17 et 24/10, ou si la seconde page n'y ajoute aucun match NFL.
# REVUE DU 2026-10-24, faite le 2026-12-12 (49 jours de retard : « à relever
# le » n'était pas lu par `ops.py revues`) — LA SECONDE PAGE RESTE. Logs de
# neuf scans standard des trois samedis (13 h, 16 h, 19 h) : « en 2 page(s) »
# aux scans de 16 h des 17 et 24/10 (1 match NFL rendu chaque fois), « en
# 1 page(s) » à 19 h (8 à 9 matchs). La première branche n'est pas atteinte.
# La seconde ne se tranche pas au log : la ligne ne dit pas de QUELLE page
# vient le match. Coût constaté : 1 requête, un scan par samedi.
EVENTS_PAGES = {
    "soccer": int(os.environ.get("ODDS_API_IO_EVENTS_PAGES_SOCCER", "5")),
    "americanfootball": int(os.environ.get("ODDS_API_IO_EVENTS_PAGES_AMERICANFOOTBALL", "2")),
}
_prix_exchange: dict = {}


def declarer_prix_exchange(prices: dict | None) -> None:
    """Le moteur pose ici les prix d'exchange du scan (format de
    `core.exchange_match.lookup_exchange`) AVANT le Tier 2 ; `fetch_sport`
    paie alors en premier les matchs qui en portent un. Vide ou None :
    le tri redevient celui d'avant."""
    _prix_exchange.clear()
    _prix_exchange.update(prices or {})


# ── LIGUES EXCLUES PAR L'OPÉRATEUR : jamais payées (2026-12-01) ──────────
# `meta.perimetre_ligues_exclues` (Argentine 09-08, WNBA 09-24, NCAA 11-13,
# football brésilien 12-01) n'était lu qu'à l'ÉMISSION, par
# run_engine._filtrer_perimetre : `league_rank` classait toujours ces matchs,
# ils prenaient leur place dans le cap, étaient payés, puis jetés. Le retrait
# d'une clé de core.odds_api.LIGUES_RETIREES ne coupe que l'achat OddsAPI.
# Instruction opérateur du 2026-12-01 (« empêcher odds-api.io de payer les
# matchs brésiliens ») : le moteur pose ici les motifs AVANT le Tier 2, et
# `fetch_sport` écarte ces matchs avant la coupe — la place rendue va aux
# matchs suivants du même sport. Même fonction qu'à l'émission
# (source_adapter.ligue_exclue), une seule définition (règle 6). Sans motif
# posé (base muette, appel hors moteur), rien n'est écarté : le filtre
# d'émission reste le seul juge, comme avant.
_ligues_exclues: list[str] = []


# ── RELECTURE DU PRIX AVANT ENVOI (2026-12-01) ────────────────────────────
# core.constants.RELECTURE_AVANT_ENVOI : pourquoi, mesure, budget, revue.
# `_calendrier` garde, par sport, les matchs à venir LISTÉS par ce scan
# (payés ou non) : il sert à retrouver l'identifiant odds-api.io d'un match
# venu d'une AUTRE source (OddsAPI), pour pouvoir relire son prix soft plus
# tard sans relire tout le calendrier (5 requêtes au football).
# 16 par jour, et aucune relecture dès qu'il reste moins de 80 requêtes sur le
# plan gratuit : les jours de pointe (357/400 relevés) les scans passent avant.
RELECTURE_BUDGET_JOUR = int(os.environ.get("ODDS_API_IO_RELECTURE_BUDGET", "16"))
RELECTURE_RESERVE = int(os.environ.get("ODDS_API_IO_RELECTURE_RESERVE", "80"))
RELECTURE_BUCKET = "odds_api_io_relecture"
_calendrier: dict[str, list[dict]] = {}


def evenement_io(match: dict) -> tuple[str, str] | None:
    """(identifiant odds-api.io, clé de `SPORTS`) du MÊME match réel dans le
    calendrier listé par ce scan, ou None. Même appariement que la garde
    inter-sources (`core.match_reel.meme_match_reel` : sport, coup d'envoi,
    deux camps). Zéro ou PLUSIEURS candidats → None : on ne devine pas, un
    prix relu sur le mauvais match retirerait un vrai pari.

    ⚠️ MÊME SENS exigé. `meme_match_reel` accepte un match listé à l'envers
    (« B vs A », terrain neutre, tennis) : c'est voulu pour la garde
    inter-sources, mais le prix relu est POSITIONNEL (« 1 » = le premier
    nommé chez odds-api.io). Rejoué sur le domicile/extérieur de l'autre
    source, il comparerait le prix d'un camp à la probabilité de l'autre.
    Un match inversé n'a donc pas d'identifiant : il part sans relecture. Pur."""
    cible = {"match": match.get("match"), "sport": match.get("sport"),
             "match_time": match.get("commence_time") or match.get("match_time")}
    sport_cible = (cible["sport"] or "").lower()

    def _camps(libelle):
        texte = sans_accents(libelle or "")
        return tuple(p.strip() for p in texte.split(" vs ", 1)) if " vs " in texte else None

    camps = _camps(cible["match"])
    if camps is None:
        return None
    trouves = []
    for sport, evenements in _calendrier.items():
        for e in evenements:
            autres = _camps(e.get("match"))
            if (autres and meme_match_reel(cible, e, par_identifiant=False)
                    and _meme_camp(sport_cible, camps[0], autres[0])
                    and _meme_camp(sport_cible, camps[1], autres[1])):
                trouves.append((e["id"], sport))
    return trouves[0] if len(trouves) == 1 else None


def relire_prix(par_sport: dict, api_key: str | None = None) -> dict[str, dict]:
    """Prix soft FRAIS de matchs désignés par leur identifiant odds-api.io :
    {identifiant: match au format de `fetch_sport`}. `par_sport` : sport
    odds-api.io → identifiants. Une requête par lot de MULTI_BATCH. Rend ce
    qu'il a pu lire — {} sans clé, hors budget ou sur panne — et ne lève
    jamais : l'appelant envoie alors le pari comme avant."""
    out: dict[str, dict] = {}
    try:
        keys = candidate_keys(api_key)
        if not keys or not par_sport:
            return out
        budget_total = DAILY_BUDGET * len(keys)
        for sport, ids in par_sport.items():
            cfg = SPORTS.get(sport)
            if cfg is None:
                continue
            ids = sorted({str(i) for i in ids if i})
            for i in range(0, len(ids), MULTI_BATCH):
                if daily_quota.spent(RELECTURE_BUCKET) >= RELECTURE_BUDGET_JOUR:
                    log.info("odds-api.io relecture : plafond du jour atteint (%d) — "
                             "le reste part sans relecture", RELECTURE_BUDGET_JOUR)
                    return out
                if (daily_quota.spent(QUOTA_BUCKET) >= budget_total - RELECTURE_RESERVE
                        or not live_keys(keys)):
                    log.info("odds-api.io relecture : moins de %d requêtes restantes ou aucun "
                             "compte vivant — le reste part sans relecture", RELECTURE_RESERVE)
                    return out
                lot = ",".join(ids[i:i + MULTI_BATCH])

                def _params(k: str, lot: str = lot):
                    books = usable_bookmakers(k)
                    return {"eventIds": lot, "bookmakers": ",".join(books)} if books else None

                daily_quota.add(RELECTURE_BUCKET, 1)
                status, body, _key = _request("odds/multi", _params, keys, sport)
                if status != 200 or not isinstance(body, list):
                    continue
                for ev in body:
                    m = _to_match(ev, sport)
                    if m:
                        out[str(ev.get("id"))] = m
    except Exception as e:                                        # noqa: BLE001
        log.warning("odds-api.io relecture : %s — les paris partent sans relecture", e)
    return out


def declarer_ligues_exclues(motifs) -> None:
    """Le moteur pose ici les motifs de libellé exclus par l'opérateur AVANT
    le Tier 2 ; `fetch_sport` ne paie alors aucun match de ces ligues. Vide
    ou None : rien n'est écarté."""
    _ligues_exclues[:] = [str(m).strip() for m in (motifs or ()) if str(m).strip()]
TIMEOUT      = int(os.environ.get("ODDS_API_IO_TIMEOUT", "25"))

SHARP_NAMES = ("pinnacle", "betfair exchange", "smarkets", "matchbook")

# ── POOL DE COMPTES (2026-08-28) ──────────────────────────────────────
# Le plan gratuit fait 500 req/jour et 2 bookmakers PAR COMPTE. Avec un seul
# compte, tennis/basketball/mma/hockey sortaient en « rythme de dépense » à
# chaque tick (mesuré le 2026-08-28 : 221/400 à 13:00, tout pour le foot).
# `ODDS_API_IO_KEYS` (CSV — app_secrets d'abord, puis l'environnement) ajoute
# des comptes ; `ODDS_API_IO_KEY` reste lue et forme le premier.
# Même contrat que core/odds_api.candidate_keys : ordonné, dédupliqué ; un
# compte refusé (401/403/429) est écarté pour le PROCESSUS et la MÊME
# requête est rejouée sur le suivant. Le budget est tenu PAR COMPTE (chaque
# compte a son propre plafond) ; le rythme de dépense porte sur le TOTAL et
# reste celui de core/daily_quota — aucune copie.
# ⚠️ Un compte suspendu pour abus l'est pour de bon (api-sports, 2026-08-20) :
# DAILY_BUDGET reste 400 sur 500 PAR compte, la marge ne se mange pas. Les
# bookmakers se choisissent compte par compte (scripts/odds_api_io_books.py
# --compte N) : une réponse est toujours servie par UN compte, donc les
# deux slots de chaque compte doivent porter des books utiles à eux seuls.
POOL_SECRET = "ODDS_API_IO_KEYS"
_REFUS = (401, 403, 429)          # le compte, pas la requête
_selected_cache: dict[str, list[str]] = {}
_dead_keys: dict[str, str] = {}


def _split_keys(raw: str | None) -> list[str]:
    return [k.strip() for k in re.split(r"[,;\s]+", raw or "") if k.strip()]


def candidate_keys(explicit: str | None = None) -> list[str]:
    """Pool ordonné et dédupliqué — voir le bloc de commentaire ci-dessus."""
    out: list[str] = []

    def add(raw: str | None) -> None:
        for k in _split_keys(raw):
            if k not in out:
                out.append(k)

    add(explicit)
    add(get_secret(POOL_SECRET))
    add(get_secret("ODDS_API_IO_KEY"))
    # L'environnement rejoint TOUJOURS le pool, même quand app_secrets a une
    # valeur (même leçon qu'OddsAPI : une clé neuve en env restait invisible
    # derrière une clé périmée en table).
    add(os.environ.get(POOL_SECRET))
    add(os.environ.get("ODDS_API_IO_KEY"))
    for i in range(2, 10):
        add(os.environ.get(f"ODDS_API_IO_KEY_{i}"))
    return out


def _bucket(key: str) -> str:
    """Compteur journalier PAR COMPTE — une empreinte, jamais la clé : le
    nom du bucket finit dans la table meta."""
    return f"{QUOTA_BUCKET}_{hashlib.sha1(key.encode()).hexdigest()[:8]}"


def live_keys(keys: list[str]) -> list[str]:
    """Comptes ni refusés ce processus, ni à leur plafond du jour."""
    return [k for k in keys
            if k not in _dead_keys and daily_quota.spent(_bucket(k)) < DAILY_BUDGET]


def mark_dead(key: str, reason: str) -> None:
    _dead_keys[key] = reason


def _get(path: str, key: str, params: dict) -> tuple[int, object]:
    """(status, corps) — ne lève jamais. Compte la requête au budget du jour,
    au total ET au compte."""
    try:
        r = requests.get(f"{BASE_URL}/{path}", timeout=TIMEOUT,
                         params={**params, "apiKey": key})
    except Exception as e:
        log.warning("odds-api.io %s: %s", path, e)
        return 0, None
    daily_quota.add(QUOTA_BUCKET, 1)
    daily_quota.add(_bucket(key), 1)
    if r.status_code != 200:
        body = (r.text or "")[:160]
        log.warning("odds-api.io %s: HTTP %d %s", path, r.status_code, body)
        return r.status_code, None
    try:
        return 200, r.json()
    except Exception as e:
        log.warning("odds-api.io %s: réponse illisible (%s)", path, e)
        return 200, None


_SELECTED_ESSAIS = 3
_SELECTED_PAUSE_S = 2.0


def selected_bookmakers(key: str, *, force: bool = False) -> list[str]:
    """Books actifs sur CE compte. `ODDS_API_IO_BOOKMAKERS` court-circuite
    l'appel réseau (pour tous les comptes) ; sinon le résultat est mémorisé
    par compte pour le processus."""
    forced = os.environ.get("ODDS_API_IO_BOOKMAKERS", "").strip()
    if forced:
        return [b.strip() for b in forced.split(",") if b.strip()]
    if key in _selected_cache and not force:
        return _selected_cache[key]
    # Une réponse ILLISIBLE n'est pas « aucun book » (2026-10-10). Le scan de
    # 11:10 a reçu UN HTTP 502 ici (« Application failed to respond ») : la
    # liste vide était mémorisée, le seul compte écarté pour tout le run, et
    # les cinq autres sports loggés « budget journalier atteint (136/400) ».
    # Scan vert, 0 match d'odds-api.io, 0 signal. On retente, et un échec
    # n'est PAS mémorisé : la requête suivante reposera la question.
    body = None
    for essai in range(_SELECTED_ESSAIS):
        status, body = _get("bookmakers/selected", key, {})
        if status == 200 and body is not None:
            break
        if status in _REFUS:
            # Compte refusé : écarté ICI, sinon `_request` prendrait ce refus
            # pour une panne de lecture et abandonnerait sans essayer le
            # compte suivant.
            mark_dead(key, f"HTTP {status} sur bookmakers/selected")
            return []
        body = None
        if essai + 1 < _SELECTED_ESSAIS:
            time.sleep(_SELECTED_PAUSE_S)
    if body is None:
        return []
    books: list[str] = []
    if isinstance(body, dict):
        books = [str(b) for b in (body.get("bookmakers") or [])]
    elif isinstance(body, list):
        books = [str(b) for b in body]
    _selected_cache[key] = books
    return books


def books_lus(key: str) -> bool:
    """Les books de ce compte ont-ils été réellement LUS (ou forcés) ? Faux
    après une panne de `bookmakers/selected` : rien n'est alors connu."""
    return bool(os.environ.get("ODDS_API_IO_BOOKMAKERS", "").strip()) or key in _selected_cache


def usable_bookmakers(key: str) -> list[str]:
    """Les books du compte qu'on DEMANDE : le book d'exécution et les books
    sharp, rien d'autre.

    Le second slot (Bet365, posé le 2026-08-27 pour la couverture) entrait
    dans un line shopping avec 1xbet : le 2026-09-07, « Al-Adalah +0.5 @ 1.85 »
    en est sorti alors que 1xbet ne cotait que +0.25 et +0.75 — une ligne
    que l'opérateur ne pouvait pas prendre, sous une fiche « 1XBET ». Un prix
    inexécutable n'est pas un edge. Sans book d'exécution parmi les slots,
    rien n'est demandé : payer le calendrier pour des prix qu'on ne peut pas
    jouer n'a pas de sens."""
    books = selected_bookmakers(key)
    if books and not any(est_book_execution(b) for b in books):
        log.warning("odds-api.io: aucun book d'exécution (%s) parmi les slots du compte (%s) — "
                    "aucun prix exécutable à demander", ", ".join(EXECUTION_BOOKS), ",".join(books))
        return []
    return [b for b in books if est_book_execution(b) or _is_sharp(b)]


def reset_cache() -> None:
    """Oublie les books mémorisés et les comptes écartés (tests, rotation)."""
    _selected_cache.clear()
    _dead_keys.clear()
    _prix_exchange.clear()
    _ligues_exclues.clear()
    _calendrier.clear()


def _request(path: str, params_for, keys: list[str], sport: str) -> tuple[int, object, str | None]:
    """Une requête servie par le premier compte vivant ; un compte refusé est
    écarté et la MÊME requête rejouée sur le suivant. `params_for(key)` rend
    les paramètres (les books sont par compte), ou None si ce compte n'est
    pas exploitable. Rend (status, corps, compte utilisé)."""
    while True:
        vivants = live_keys(keys)
        if not vivants:
            return 0, None, None
        key = vivants[0]
        num = keys.index(key) + 1
        params = params_for(key)
        if key in _dead_keys:
            # Refusé (401/403/429) par `bookmakers/selected` pendant
            # `params_for` : même traitement qu'un refus sur la requête.
            log.warning("odds-api.io[%s]: compte #%d écarté (%s) — requête rejouée sur le "
                        "suivant (%d compte(s) vivant(s))",
                        sport, num, _dead_keys[key], len(live_keys(keys)))
            continue
        if params is None and not books_lus(key):
            # Panne de lecture, pas un compte vide : on ne l'écarte pas, le
            # sport suivant reposera la question.
            log.warning("odds-api.io[%s]: compte #%d : books illisibles (panne passagère de "
                        "bookmakers/selected) — requête abandonnée, compte gardé", sport, num)
            return 0, None, None
        if params is None:
            mark_dead(key, "aucun bookmaker sélectionné")
            log.warning("odds-api.io[%s]: compte #%d : aucun bookmaker sélectionné — écarté "
                        "(scripts/odds_api_io_books.py --compte %d)", sport, num, num)
            continue
        status, body = _get(path, key, params)
        if status in _REFUS:
            mark_dead(key, f"HTTP {status}")
            log.warning("odds-api.io[%s]: compte #%d écarté (HTTP %d) — requête rejouée "
                        "sur le suivant (%d compte(s) vivant(s))",
                        sport, num, status, len(live_keys(keys)))
            continue
        return status, body, key


def _odd(val) -> float:
    try:
        f = float(val)
        return f if f > 1.01 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _is_sharp(book: str) -> bool:
    low = book.lower()
    return any(s in low for s in SHARP_NAMES)


def echelle(lines: list, a_key: str, b_key: str) -> list[dict]:
    """TOUTES les lignes cotées des deux côtés, la plus équilibrée en tête.

    POURQUOI L'ÉCHELLE ENTIÈRE, ET PLUS SEULEMENT LA LIGNE PRINCIPALE
    ----------------------------------------------------------------
    Le book publie une douzaine de handicaps (hdp -3.75 à +3.75) et autant de
    totaux. Ce module n'en gardait qu'UN : celui dont les deux prix sont les
    plus proches — bonne heuristique pour désigner la ligne de référence du
    marché, mais elle s'applique ICI, sans rien savoir de ce que cote le book
    sharp en face. `core/matchbook.py` faisait exactement la même chose de son
    côté. Les deux sources choisissaient donc leur ligne principale
    SÉPARÉMENT, puis `run_engine._meme_ligne` refusait la paire dès que les
    deux choix différaient — ce qu'il DOIT faire (deux handicaps différents
    sont deux paris différents, cf. A6), mais sur une divergence que personne
    n'avait besoin de subir : le book cote aussi la ligne du sharp, on venait
    juste de la jeter.

    Mesuré le 2026-08-27 sur les matchs communs aux deux sources : 1 total sur
    2 et 0 spread sur 2 survivaient à cette comparaison.

    La ligne principale reste `echelle(...)[0]` — même heuristique, même
    résultat qu'avant quand aucun alignement n'est nécessaire. Ce qui change,
    c'est que le reste de l'échelle n'est plus perdu, et que
    `run_engine._aligner_sur_meme_ligne` peut y retrouver la ligne que le
    sharp cote vraiment.
    """
    out: list[dict] = []
    for row in lines or []:
        a, b = _odd(row.get(a_key)), _odd(row.get(b_key))
        if not a or not b:
            continue
        try:
            point = float(row.get("hdp"))
        except (TypeError, ValueError):
            continue
        out.append({a_key: a, b_key: b, "point": point})
    out.sort(key=lambda r: abs(r[a_key] - r[b_key]))
    return out


_H2H_DEUX_ISSUES = ("ml", "moneyline")
_H2H_TROIS_ISSUES = ("1x2", "match winner")


def _markets(entries: list, nul_lu: bool, obs: list | None = None) -> dict:
    """Convertit les marchés d'un book vers la forme attendue par le moteur
    (voir core/odds_api.py : `odds_*`, `spreads_*`, `totals_*`).

    Hors football (`nul_lu` faux), le nul est effacé et la DERNIÈRE entrée
    h2h du book est retenue, comme avant le 2026-12-13.

    EN OBSERVATION (2026-12-13, règle opérateur du 2026-12-01) : un nul coté
    hors football est la signature d'un 1X2 de temps réglementaire
    (INCIDENTS.md « 1xbet cote le hockey en temps réglementaire »). Effacé
    ici, il passe pour une moneyline. Le correctif — nul toujours lu, donc
    refusé par `core.math_engine.nul_cote` ; une « ml » jamais écrasée par
    un « 1x2 » — changerait l'envoi, et la relecture a vu son risque : une
    « ML » à trois issues de 1xbet en NFL ou en MMA (nul à ~21 ou ~51)
    ferait perdre tout le h2h de ces sports. Chaque cas qu'il changerait est
    noté dans `obs` et journalisé par `_to_match` (« OBSERVATION 1X2 »)."""
    out: dict = {}
    noms_h2h: list[str] = []
    for m in entries or []:
        name = str(m.get("name", "")).strip().lower()
        rows = m.get("odds") or []
        if name in _H2H_DEUX_ISSUES + _H2H_TROIS_ISSUES and rows:
            r = rows[0]
            o1, o2 = _odd(r.get("home")), _odd(r.get("away"))
            if o1 and o2:
                nul = _odd(r.get("draw"))
                if nul and not nul_lu and obs is not None:
                    obs.append(f"nul {nul:.2f} effacé sur « {name} » ({o1:.2f}/{o2:.2f})")
                out["h2h"] = {"1": o1, "X": nul if nul_lu else 0.0, "2": o2}
                noms_h2h.append(name)
        elif name == "spread":
            ech = echelle(rows, "home", "away")
            if ech:
                out["spreads"] = {**ech[0], "away_point": -ech[0]["point"],
                                  "ladder": [{**r, "away_point": -r["point"]} for r in ech]}
        elif name in ("totals", _TOTAUX_TENNIS):
            # Tennis : le total du MATCH s'appelle « Totals (Games) » (mesuré
            # le 2026-10-01 : 11 lignes chez 1xbet sur chaque simple ATP).
            # Jusque-là seul « totals » était lu : aucun total de tennis
            # n'entrait par cette source. Les totaux d'aces, de doubles
            # fautes, de set ou de joueur portent d'autres noms et restent
            # dehors ; le handicap de jeux aussi (OddsAPI ne le sert pas au
            # tennis, `_MARKETS_BY_SPORT` : h2h,totals).
            ech = echelle(rows, "over", "under")
            if ech:
                out["totals"] = {**ech[0], "ladder": ech}
    if obs is not None and len({n in _H2H_DEUX_ISSUES for n in noms_h2h}) == 2:
        obs.append("moneyline et 1X2 publiés tous deux (" + " puis ".join(noms_h2h)
                   + ") : le dernier est retenu")
    return out


_TOTAUX_TENNIS = "totals (games)"


def nom_tennis(nom: str) -> str:
    """« Munar, Jaume » → « Jaume Munar ». odds-api.io écrit les joueurs du
    circuit principal et des Challengers NOM D'ABORD, virgule, prénom ; OddsAPI,
    Matchbook, Smarkets et ESPN écrivent prénom puis nom. Sans ce retournement
    aucun rapprochement ne tient (mesuré le 2026-10-01 : « Chidekh, Clement »
    contre « Clement Chidekh », similarité 0,64 — refusé).

    Une paire de double (« Galloway R / Goransson A ») ou un nom sans virgule
    (ITF : « Max Sheldon ») ne bouge pas ; plus d'une virgule non plus — on
    ne devine pas. Pur."""
    brut = (nom or "").strip()
    if "/" in brut or brut.count(",") != 1:
        return brut
    famille, prenom = (p.strip() for p in brut.split(","))
    return f"{prenom} {famille}" if famille and prenom else brut


# Sports INDIVIDUELS qu'odds-api.io écrit « Nom, Prénom ». Le MMA y est depuis
# le 2026-10-08 : mesuré ce jour-là sur la carte UFC du 10/10, 33 combats
# rendus avec un prix 1xbet, 12 cotés par Matchbook, 0 apparié (« Kareckaite,
# Ernesta » contre « Ernesta Kareckaite ») et 32 « non réglables » chez ESPN
# pour la même raison — un seul signal MMA émis depuis le 1er septembre.
SPORTS_NOM_VIRGULE = frozenset({"tennis", "mma"})


# HORS JEU au tennis, jamais payés : l'ITF et l'UTR (règle opérateur du
# 2026-10-08, maintenue le 2026-11-10 — aucun prix sharp de toute façon) et
# les doubles (le règlement les refuse). Deux motifs de libellé, pas une liste
# de tournois : tout le reste est au périmètre depuis le 2026-11-10.
_TENNIS_HORS_JEU = re.compile(r"\b(itf|utr)\b|doubles?\b", re.I)


def _tennis_hors_jeu(e: dict) -> bool:
    """ITF, UTR ou double — au libellé de ligue, ou à la paire « A / B »."""
    ligue = str((e.get("league") or {}).get("name", ""))
    return bool(_TENNIS_HORS_JEU.search(ligue)
                or "/" in str(e.get("home", "")) or "/" in str(e.get("away", "")))


def _tennis_au_perimetre(a_venir: list) -> tuple[list, set, int]:
    """(matchs de tennis à payer, ids des matchs des tournois RETENUS, nombre
    d'écartés). Les retenus passent DEVANT dans la coupe (`fetch_sport`).

    2026-10-01 — le calendrier tennis d'odds-api.io fait ~225 matchs sur 30 h,
    à 90 % des ITF, UTR et Challengers ; on en payait les 60 PREMIERS PAR
    HEURE. Mesuré : 46 matchs rendus, 0 exploitable, et les 7 simples ATP de
    Tokyo et Pékin jamais lus, parce qu'ils se jouaient 13 h plus tard. Seuls
    les matchs appariés au pré-vol gratuit d'un tournoi retenu se payaient.

    2026-11-17 — DÉCISION OPÉRATEUR du 2026-11-10 (« inclus les autres ligues
    de tennis ») rendue EFFECTIVE. Elle avait ouvert le règlement (LiveScore)
    mais ce filtre-ci écartait toujours 250, Challengers et WTA 125 AVANT
    paiement, dès qu'un tournoi retenu était au pré-vol — c'est-à-dire dès
    l'après-midi du 10/11 (Masters de fin de saison). Mesuré sur les logs du
    20/10 au 17/11 : 201 scans filtrés, 1,5 à 12 matchs payés par scan pour
    ~180 écartés ; les 24 scans SANS tournoi retenu payaient 34 à 53 matchs,
    dont 20 à 49 avec un prix d'exchange, et l'un d'eux a sorti le seul
    signal hors grand tournoi (Stockholm, 11-10, gagné). L'opérateur : « tennis
    est toujours pauvre, aucun impact malgré l'ajout de ligues ».

    Désormais : tout simple hors ITF/UTR se paie, les tournois retenus
    D'ABORD (leur prix sharp vient du Tier 1), puis ceux qui ont un prix
    d'exchange, dans la limite de `cap_pour("tennis")`. BUDGET : au plus
    cap/MULTI_BATCH = 6 requêtes par scan, le régime des jours sans tournoi
    retenu — 254 à 295 requêtes/jour mesurées ces jours-là, contre 259 en
    médiane les jours filtrés (plafond 400). CE QUE ÇA NE PROMET PAS : sur ces
    tournois le meilleur EV médian est de −4,1 % (semaine du 09/11) contre
    −2,5 % sur le circuit principal — plus de matchs évalués, peu de signaux.
    REVUE le 2026-12-17 : refermer si odds-api.io dépasse 360/400 deux jours
    de suite, ou si aucun signal hors tournoi retenu n'est sorti.

    Un match est « retenu » s'il s'apparie (les deux joueurs, candidat unique,
    coups d'envoi à moins de 12 h) à un match du pré-vol gratuit d'un tournoi
    de `TENNIS_TOURNAMENTS` : aucune liste de villes à tenir. Pré-vol absent
    (Tier 1 éteint) : aucun retenu, le reste est payé quand même."""
    from core.odds_api import matchs_prevol_tennis, _ecart_h, _MEME_MATCH_H
    from core.exchange_match import lookup_exchange
    index = matchs_prevol_tennis()
    retenus: set = set()
    for e in a_venir if index else []:
        hit = lookup_exchange({"home": nom_tennis(str(e.get("home", ""))),
                               "away": nom_tennis(str(e.get("away", "")))}, index)
        if not hit:
            continue
        ecart = _ecart_h(str(e.get("date", "")), hit.get("commence_time", ""))
        if ecart is not None and ecart > _MEME_MATCH_H:
            continue
        retenus.add(e.get("id"))
    gardes = [e for e in a_venir if e.get("id") in retenus or not _tennis_hors_jeu(e)]
    return gardes, retenus, len(a_venir) - len(gardes)


def _to_match(ev: dict, sport: str) -> dict | None:
    home = str(ev.get("home", "")).strip()
    away = str(ev.get("away", "")).strip()
    if not home or not away:
        return None
    if sport in SPORTS_NOM_VIRGULE:
        home, away = nom_tennis(home), nom_tennis(away)
    par_book: dict = {}          # book d'exécution canonique → marchés parsés
    sharp: dict = {}
    nul_lu = sport == "soccer"
    for book, entries in (ev.get("bookmakers") or {}).items():
        obs: list[str] = []
        parsed = _markets(entries, nul_lu, obs if not nul_lu else None)
        if obs:
            log.info("OBSERVATION 1X2 | %s vs %s [%s, %s] — %s (sans effet ; "
                     "le correctif en observation changerait ce bloc h2h)",
                     home, away, sport, book, " ; ".join(obs))
        if not parsed:
            continue
        if _is_sharp(str(book)):
            if not sharp:
                sharp = parsed
            continue
        canon = book_canonique(str(book))
        if canon and canon not in par_book:
            par_book[canon] = parsed
        # Tout autre book soft est ignoré : son prix n'est pas exécutable
        # (voir `usable_bookmakers` — normalement il n'est même pas demandé).

    # 1X2 : un bloc par book, jamais un maximum par issue (les deux jambes
    # du DNB partent chez le même book) ; `odds_1xbet` = bloc du book de
    # référence, le moteur départage sur le prix final (core/execution_books).
    h2h_par_book = {b: p["h2h"] for b, p in par_book.items() if p.get("h2h")}
    if h2h_par_book:
        soft_h2h = h2h_par_book[min(h2h_par_book, key=ordre)]
    else:
        soft_h2h = sharp.get("h2h") or {}       # repli sharp, comme avant
    if not soft_h2h:
        return None

    out = {
        "id":            f"oai_{ev.get('id')}",
        "match":         f"{home} vs {away}",
        "home":          home,
        "away":          away,
        "league":        str((ev.get("league") or {}).get("name", "Unknown")),
        "sport":         sport_de_ligue(sport, str((ev.get("league") or {}).get("name", ""))) or sport,
        "commence_time": str(ev.get("date", "")),
        "odds_1xbet":    soft_h2h,
        "_soft_source":  "odds-api.io",
        # Pour relire CE match plus tard (`relire_prix`) : son identifiant et
        # le sport sous lequel odds-api.io le sert.
        "_io_id":        str(ev.get("id")),
        "_io_sport":     sport,
    }
    if h2h_par_book:
        out["h2h_par_book"] = h2h_par_book
    # Handicaps et totaux : fusion À LIGNE ÉGALE entre books d'exécution,
    # chaque barreau portant le book de chaque côté (`books`).
    for marche in ("spreads", "totals"):
        if par_book:
            fused = fusionner_lignes({b: p[marche] for b, p in par_book.items() if p.get(marche)}, marche)
        else:
            fused = sharp.get(marche)
        if fused:
            out[f"{marche}_1xbet"] = fused
    if sharp.get("h2h"):
        out["odds_pinnacle"] = sharp["h2h"]
        if sharp.get("spreads"):
            out["spreads_pinnacle"] = sharp["spreads"]
        if sharp.get("totals"):
            out["totals_pinnacle"] = sharp["totals"]
    return out


def fetch_sport(sport: str, api_key: str | None = None, hours_ahead: int = 24,
                max_events: int | None = None) -> list[dict]:
    """Matchs à venir + cotes pour UN sport. Rend [] sans clé, hors budget,
    ou sur panne — jamais d'exception, toujours une ligne de log."""
    cfg = SPORTS.get(sport)
    if cfg is None:
        return []
    # Un sport RETIRÉ par l'opérateur (baseball, 2026-09-17) ne se paie plus
    # ici non plus : ~3 req/scan, ~24 req/j jetées par le moteur de toute
    # façon (filtre de périmètre du Tier 2). Elles financent le football
    # américain sur le même compte de 400 (2026-09-29). Dérivé de SPORT_KEYS.
    from core.odds_api import sports_au_perimetre
    if sport not in sports_au_perimetre():
        log.info("odds-api.io[%s]: sport hors périmètre (retiré du scan) — 0 requête", sport)
        return []
    slug = cfg[0]
    keys = candidate_keys(api_key)
    if not keys:
        log.debug("odds-api.io: pas de clé (ODDS_API_IO_KEY / ODDS_API_IO_KEYS) — source ignorée")
        return []

    budget_total = DAILY_BUDGET * len(keys)
    used_before = daily_quota.spent(QUOTA_BUCKET)
    if used_before < budget_total and not live_keys(keys):
        # Dire la vraie cause : « budget atteint (136/400) » a masqué le 10/10
        # un compte écarté sur une panne.
        log.warning("odds-api.io[%s]: aucun compte vivant (%s) — cycle ignoré", sport,
                    " ; ".join(f"#{keys.index(k) + 1} {_dead_keys.get(k, '?')}" for k in keys))
        return []
    if used_before >= budget_total:
        log.warning("odds-api.io[%s]: budget journalier atteint (%d/%d, %d compte(s)) "
                    "— cycle ignoré", sport, used_before, budget_total, len(keys))
        return []
    ouverture = daily_quota.paced_allowance(budget_total, CYCLE_COST)
    if used_before >= ouverture:
        log.info("odds-api.io[%s]: rythme de dépense — %d/%d dépensées, "
                 "l'ouverture de cette heure est %d. Le reste est gardé pour "
                 "les scans du soir : sans prix soft, un match sharp ne "
                 "produit aucun edge.", sport, used_before, budget_total, ouverture)
        return []

    now   = datetime.now(timezone.utc)
    until = now + timedelta(hours=hours_ahead)
    cap   = max_events or cap_pour(sport)
    limite = max(cap, EVENTS_LIMIT)
    fin = until.strftime("%Y-%m-%dT%H:%M:%SZ")
    depuis = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    body: list = []
    vus: set = set()
    n_pages = 0
    # Voir « CALENDRIER PAGINÉ » en tête : une page = 1 requête.
    for _ in range(max(1, EVENTS_PAGES.get(sport, 1))):
        if n_pages and daily_quota.spent(QUOTA_BUCKET) >= budget_total:
            break

        def _params_events(k: str, depuis: str = depuis):
            # Vérifié AVANT le calendrier : un compte sans bookmaker ne peut
            # rien demander, autant ne pas lui payer la requête /events.
            if not usable_bookmakers(k):
                return None
            return {"sport": slug, "from": depuis, "to": fin, "limit": str(limite)}

        status, page, _ = _request("events", _params_events, keys, sport)
        if status != 200 or not isinstance(page, list):
            if not n_pages:
                return []
            break               # une page suivante en panne ne jette pas les autres
        n_pages += 1
        for e in page:
            if e.get("id") not in vus:
                vus.add(e.get("id"))
                body.append(e)
        dates = sorted(d for d in (str(e.get("date", "")) for e in page) if len(d) >= 19)
        if len(page) < limite or not dates:
            break
        try:
            depuis = (datetime.strptime(dates[-1][:19], "%Y-%m-%dT%H:%M:%S")
                      + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            break
        if depuis >= fin:
            break

    # `pending` = à venir. Les statuts live/settled/cancelled n'ont rien à
    # faire dans un scan pré-match.
    a_venir = [e for e in body if str(e.get("status", "")).lower() == "pending"]
    # Hors périmètre (CFL, présaison…) : écarté AVANT la coupe, jamais payé.
    hors = [e for e in a_venir
            if sport_de_ligue(sport, str((e.get("league") or {}).get("name", ""))) is None]
    if hors:
        a_venir = [e for e in a_venir if e not in hors]
        log.info("odds-api.io[%s]: %d match(s) hors périmètre écarté(s) avant paiement (%s)",
                 sport, len(hors), ", ".join(sorted({str((e.get("league") or {}).get("name", "?"))
                                                     for e in hors})))
    # Calendrier listé par ce scan (payé ou non), pour `evenement_io`.
    _calendrier[sport] = []
    for e in a_venir:
        h, a = str(e.get("home", "")), str(e.get("away", ""))
        if sport in SPORTS_NOM_VIRGULE:
            h, a = nom_tennis(h), nom_tennis(a)
        _calendrier[sport].append({
            "id": str(e.get("id")), "match": f"{h} vs {a}", "match_time": str(e.get("date", "")),
            "sport": sport_de_ligue(sport, str((e.get("league") or {}).get("name", ""))) or sport})
    # Ligues exclues par l'opérateur : écartées AVANT la coupe, jamais payées
    # — voir « LIGUES EXCLUES PAR L'OPÉRATEUR ».
    if _ligues_exclues:
        exclus = {id(e): str((e.get("league") or {}).get("name", "?")) for e in a_venir
                  if ligue_exclue(str((e.get("league") or {}).get("name", "")), _ligues_exclues)}
        if exclus:
            a_venir = [e for e in a_venir if id(e) not in exclus]
            log.info("odds-api.io[%s]: %d match(s) de ligue exclue par l'opérateur "
                     "écarté(s) avant paiement (%s)", sport, len(exclus),
                     ", ".join(sorted(set(exclus.values()))))
    # Tennis : les tournois retenus d'abord, puis les autres simples ; ITF,
    # UTR et doubles ne se paient jamais — voir `_tennis_au_perimetre`.
    prioritaires: set = set()
    if sport == "tennis":
        a_venir, prioritaires, ecartes = _tennis_au_perimetre(a_venir)
        log.info("odds-api.io[tennis]: %d match(s) des tournois retenus, %d autre(s) "
                 "simple(s) au périmètre, %d écarté(s) avant paiement (ITF, UTR, doubles)",
                 len(prioritaires), len(a_venir) - len(prioritaires), ecartes)
    # ── ZONE JOUABLE D'ABORD (2026-09-09) ─────────────────────────────
    # Le tri était (ligue, heure) et la coupe à `cap` prenait donc, dans les
    # ligues bien classées, les coups d'envoi les PLUS PROCHES — exactement
    # ceux qui sortiront en fantôme sous T-2h et ne seront jamais envoyés.
    # Mesuré ce jour-là sur le football depuis le 09-03 : 94 fantômes sur 119
    # lignes côté harvester (79 %), pour un délai moyen de 105 min, contre
    # 4 sur 23 (17 %) et 308 min côté Tier 1 payant — qui, lui, applique
    # déjà cette borne dans son pré-vol. Les matchs imminents ne sont PAS
    # jetés : ils passent en fin de file et remplissent le cap s'il reste de
    # la place, donc la mesure des fantômes reste possible (règle n°9).
    seuil = (now + timedelta(minutes=PLAYABLE_MIN_MINUTES + PLAYABLE_MARGIN_MIN)
             ).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _fantome(e) -> int:
        """1 si le coup d'envoi est déjà sous la borne. Une date illisible
        vaut 0 : on ne relègue pas un match qu'on n'a pas su dater."""
        d = str(e.get("date", ""))
        return 1 if len(d) >= 19 and d < seuil else 0

    # Prix d'exchange d'abord (2026-10-03, voir « CALENDRIER PAGINÉ ») :
    # dans la zone jouable comme en fin de file, un match qui a déjà son
    # prix sharp passe devant ceux qui n'en auront pas.
    from core.exchange_match import lookup_exchange
    avec_prix: set = set()
    if _prix_exchange:
        for e in a_venir:
            h, a = str(e.get("home", "")), str(e.get("away", ""))
            if sport in SPORTS_NOM_VIRGULE:
                h, a = nom_tennis(h), nom_tennis(a)
            if lookup_exchange({"home": h, "away": a}, _prix_exchange):
                avec_prix.add(e.get("id"))

    a_venir.sort(key=lambda e: (_fantome(e),
                                0 if e.get("id") in prioritaires else 1,
                                0 if e.get("id") in avec_prix else 1,
                                _route(sport, str((e.get("league") or {}).get("name", "")))[0],
                                league_rank(str((e.get("league") or {}).get("name", ""))),
                                str(e.get("date", ""))))
    events = a_venir[:cap]
    n_fantomes = sum(_fantome(e) for e in events)
    n_exchange = sum(1 for e in events if e.get("id") in avec_prix)
    if not events:
        log.info("odds-api.io[%s]: 0 match à venir dans les %dh", sport, hours_ahead)
        return []

    matches: list[dict] = []
    book_param = ""
    for i in range(0, len(events), MULTI_BATCH):
        if daily_quota.spent(QUOTA_BUCKET) >= budget_total or not live_keys(keys):
            log.warning("odds-api.io[%s]: budget épuisé en cours de cycle — "
                        "%d matchs conservés", sport, len(matches))
            break
        batch = events[i:i + MULTI_BATCH]
        ids = ",".join(str(e.get("id")) for e in batch)

        def _params(k: str, ids: str = ids):
            books = usable_bookmakers(k)
            return {"eventIds": ids, "bookmakers": ",".join(books)} if books else None

        status, body, key = _request("odds/multi", _params, keys, sport)
        if status != 200 or not isinstance(body, list):
            break
        book_param = ",".join(usable_bookmakers(key))
        for ev in body:
            m = _to_match(ev, sport)
            if m:
                matches.append(m)

    n_sharp = sum(1 for m in matches if m.get("odds_pinnacle"))
    log.info("odds-api.io[%s]: %d matchs (%d avec prix sharp) / %d à venir en %d page(s) "
             "(%d lus, dont %d sous T-%dmin, dont %d avec prix d'exchange) | books=%s | "
             "comptes=%d/%d | %d/%d req au total aujourd'hui",
             sport, len(matches), n_sharp, len(a_venir), n_pages, len(events), n_fantomes,
             PLAYABLE_MIN_MINUTES + PLAYABLE_MARGIN_MIN, n_exchange, book_param,
             len(live_keys(keys)), len(keys),
             daily_quota.spent(QUOTA_BUCKET), budget_total)
    return matches


def fetch_all(hours_ahead: int = 24, sports: list[str] | None = None) -> list[dict]:
    """Tous les sports demandés ; l'échec de l'un n'emporte pas les autres."""
    out: list[dict] = []
    # Par défaut TOUS les sports de SPORTS, dérivés — jamais une liste tenue
    # à la main (règle 6) : celle-ci avait oublié tennis, MMA et le football
    # américain sur le chemin de repli du harvest.
    for sport in (sports or list(SPORTS)):
        try:
            out.extend(fetch_sport(sport, hours_ahead=hours_ahead))
        except Exception as e:
            log.error("odds-api.io[%s]: %s", sport, e)
    return out


def probe(api_key: str | None = None) -> tuple[bool, str]:
    """(utilisable ?, détail) — pour scripts/ops.py sources. Un compte par
    ligne : un compte sans bookmaker ou refusé se voit ici, pas au scan."""
    keys = candidate_keys(api_key)
    if not keys:
        return False, "pas de clé (ODDS_API_IO_KEY / ODDS_API_IO_KEYS)"
    parts, ok_any = [], False
    for i, key in enumerate(keys, 1):
        status, body = _get("bookmakers/selected", key, {})
        if status != 200:
            parts.append(f"#{i}: HTTP {status}")
            continue
        ok_any = True
        books = (body or {}).get("bookmakers") if isinstance(body, dict) else body
        parts.append(f"#{i}: books={books} | {daily_quota.spent(_bucket(key))}/{DAILY_BUDGET}")
    total = daily_quota.spent(QUOTA_BUCKET)
    return ok_any, (f"{'OK' if ok_any else 'KO'} — {len(keys)} compte(s) · "
                    + " · ".join(parts)
                    + f" | total {total}/{DAILY_BUDGET * len(keys)} req aujourd'hui")
