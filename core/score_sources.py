"""
core/score_sources.py — scores finals STRUCTURÉS, sans aucune IA (2026-09-02).

POURQUOI CE MODULE. Jusqu'au 2026-09-02, le repli du settlement était une
recherche web (Groq compound-mini + Tavily) : deux quotas gratuits qui ont
lâché ENSEMBLE deux fois en une semaine (2026-08-26 et 2026-09-01, « AUDIT
STÉRILE — 0 réglé sur 3 éligibles »). Un score est une DONNÉE STRUCTURÉE
publiée par des API gratuites ; le demander à un LLM, c'est payer deux quotas
et un parseur de JSON approximatif pour une information qui existe en champ.
Décision opérateur du 2026-09-02 : Groq et Tavily sont SUPPRIMÉS du pipeline,
le settlement est déterministe de bout en bout.

LES SOURCES, dans l'ordre de `fetch_score` (api-sports est retirée depuis le
2026-09-03) :

  1. MLB statsapi (statsapi.mlb.com) — officiel, sans clé, une requête par
     journée pour tout le slate. Ne sert que le baseball MLB.
  1bis. ESPN (site.api.espn.com, 2026-09-03) — scoreboard public SANS CLÉ,
     ni compte, ni quota publié. `soccer/all` rend TOUTES les ligues de foot
     du monde en UNE requête par JOUR (mesuré : ~240 événements par jour, de
     la Premier League à la J.League ; la plage de dates est refusée depuis
     le 2026-09-15, voir `_espn_jour`) ; les autres
     sports ont un slug par compétition (`_ESPN_PATHS`). Décision opérateur :
     « pour les résultats chercher sources open, pas TheSportsDB » — ESPN
     passe AVANT TheSportsDB, qui reste en dernier recours. Statut TERMINÉ =
     `status.type.completed` ET `state == "post"` ET un nom de statut de
     `_ESPN_TERMINES`. MMA et tennis sont réglés au drapeau `winner` ; la
     boxe, absente de la table, saute cette voie.
  1ter. LiveScore puis 365scores (football) — une journée par requête, voir
     leurs sections plus bas.
  2. TheSportsDB — clé publique gratuite « 123 » (surchargée par
     THESPORTSDB_API_KEY pour un compte Patreon). ⚠️ La requête « tous les
     matchs du jour » (eventsday) est PLAFONNÉE À 3 ÉVÉNEMENTS en gratuit —
     mesuré le 2026-09-02 — donc inutilisable. La voie qui marche est PAR
     ÉQUIPE : searchteams → eventslast, qui a retrouvé du premier coup les
     deux signaux en souffrance du jour (Hapoel Akko 0-3 Bnei Yehuda, ligue
     israélienne D2 — FT).
     ⚠️ PLAFONDS de la clé gratuite, mesurés le 2026-09-02 et confirmés par
     la doc officielle : eventslast rend UN seul résultat (10 en premium) et
     searchteams UNE seule équipe (100 en premium). Dès qu'une équipe a
     rejoué, le match du signal sort donc de la fenêtre et devient
     introuvable par cette voie — cause n°1 des `expired` de ligues mineures,
     que le compte Patreon (~9 $/mois) lèverait sans toucher au code.

LE MÊME CONTRAT POUR CHAQUE VOIE, ET IL NE SE DISCUTE PAS :
  - appariement `strict_team_match` sur les DEUX équipes du MÊME événement.
    La recherche d'équipe seule ne suffit PAS : mesuré le 2026-09-02,
    searchteams("AD Pasto") rend « Pastoreo » (sans ligue) et
    strict_team_match les accepte par containment. C'est l'événement complet
    (les deux noms + la date) qui décide, jamais un nom isolé ;
  - candidat UNIQUE exigé : deux prétendants → REFUS. Un WIN/LOSS faux au
    ledger est définitif, l'attente ne l'est pas ;
  - seuls les statuts TERMINÉS règlent. TheSportsDB publie des scores en
    direct : régler sur un score à la 70e minute écrirait un résultat faux ;
  - toute panne réseau → None + log, jamais d'exception (convention dépôt).

BUDGETS. Compteurs partagés `daily_quota` (comme toute source), SANS rythme
horaire : ces fonctions ne servent que le settlement, et l'incident du
2026-08-28 a établi qu'étaler le settlement est une faute — un match déjà
joué ne se règle pas mieux plus tard, il sort en `expired`.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from core import daily_quota, net
from core.match_reel import coup_d_envoi
from core.paim_engine import strict_team_match

log = logging.getLogger("PREDATOR.score_sources")

MLB_URL = "https://statsapi.mlb.com/api/v1/schedule"
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports"
TSDB_BASE = "https://www.thesportsdb.com/api/v1/json"

# Clé publique documentée par TheSportsDB pour les tests/le gratuit. Un compte
# Patreon la remplace par THESPORTSDB_API_KEY (plus de requêtes, eventsday
# complet) sans toucher au code.
_TSDB_PUBLIC_KEY = "123"

# Budgets journaliers PRUDENTS côté PREDATOR (leçon api-sports, compte
# suspendu le 2026-08-20 : on bascule avant de se faire couper). statsapi ne
# publie pas de limite ; TheSportsDB gratuit tolère ~30 req/min.
MLB_DAILY_BUDGET = int(os.environ.get("MLB_STATSAPI_DAILY_BUDGET", "80"))
# ESPN ne publie aucune limite. Depuis le 2026-09-15 il refuse la PLAGE de
# dates (HTTP 400) : une requête = UN jour × UN chemin (`_espn_jour`), donc
# une fenêtre de 3 jours en coûte 3. Chiffrage (compteurs `quota_espn_results`
# du 2026-09-03 au 09-17) : 61 à 76 requêtes/jour en lecture par plage, pointe
# à 317 le 09-07 (US Open, déjà lu jour par jour) → au plus ~3× la part hors
# tennis, soit ~650 le jour le plus chargé. Borne à 1200 : le double de cette
# pointe, et toujours de quoi arrêter une boucle folle (≈30 par run sur les
# ~40 runs quotidiens).
ESPN_DAILY_BUDGET = int(os.environ.get("ESPN_DAILY_BUDGET", "1200"))
TSDB_DAILY_BUDGET = int(os.environ.get("THESPORTSDB_DAILY_BUDGET", "150"))
# LiveScore rend TOUTE une journée d'un sport en UNE requête (273 matchs de
# football pour le 2026-09-04, mesuré ; ESPN en rend 115 le même jour). Un
# audit en consomme donc au plus 3 par sport — la fenêtre `_jours`. Borne
# large, elle ne peut pas être atteinte par un fonctionnement normal.
# 120 → 300 le 2026-11-10, avec le tennis et le hockey (`_LS_SPORTS`). MESURÉ
# football seul : 62 requêtes le 2026-11-09, 26 à 15:00 le 2026-11-10. Trois
# sports au lieu d'un : ~190/jour attendus ; borne haute par sport et par
# jour = 32 runs de scan × 2 journées + 8 audits × 3 journées = 88, soit 264.
# Budget épuisé = journée lue VIDE : rien ne se règle faux, mais le football
# attendrait aussi — d'où la marge.
LIVESCORE_DAILY_BUDGET = int(os.environ.get("LIVESCORE_DAILY_BUDGET", "300"))
# API officielle de l'EuroLeague : la saison ENTIÈRE (380 matchs) en UNE requête,
# mise en cache pour le run. Un scan standard et un audit la lisent une fois
# chacun → ~16 requêtes/jour à cadence nominale (8 + 8) ; borne à 60 pour
# couvrir les rattrapages du chien de garde sans laisser tourner une boucle.
EUROLEAGUE_DAILY_BUDGET = int(os.environ.get("EUROLEAGUE_DAILY_BUDGET", "60"))
# 365scores rend TOUTE une journée de football en UNE requête, mise en cache
# pour le run, et n'est lu que pour ce qu'ESPN et LiveScore n'ont pas réglé.
# Borne haute : 8 audits × (lot de relance de 6 lignes × 3 journées) = 144,
# plus les signaux frais restés sans score (≤ 3 journées par audit = 24).
SCORES365_DAILY_BUDGET = int(os.environ.get("SCORES365_DAILY_BUDGET", "200"))
_MLB_BUCKET = "mlb_results"
_ESPN_BUCKET = "espn_results"
_TSDB_BUCKET = "tsdb_results"
_LS_BUCKET = "livescore_results"
_EL_BUCKET = "euroleague_results"
_S365_BUCKET = "scores365_results"

# Pseudo-chemin de l'Euroleague : pas un scoreboard ESPN, l'API officielle de
# la ligue rendue sous la même forme (`_euroleague_jour`, « 1ter » plus bas).
EUROLEAGUE_PATH = "euroleague/E"

# Sport interne → chemins de scoreboard ESPN à interroger, dans l'ordre.
# `soccer/all` couvre toutes les ligues de football en une requête ; les
# autres sports n'ont pas d'agrégat et se listent par compétition (vérifiés
# un à un le 2026-09-03 : chacun rend des événements terminés avec score).
# Un sport absent saute la voie ESPN (la boxe).
_ESPN_PATHS = {
    "soccer":                ["soccer/all"],
    "basketball":            ["basketball/nba", "basketball/wnba"],
    # PAS le scoreboard ESPN : `basketball/euroleague` y répond 200 avec ZÉRO
    # événement, y compris sur une date de la saison passée (mesuré le
    # 2026-10-01 sur 5 dates). Pseudo-chemin servi par l'API officielle de la
    # ligue — voir « 1ter. EuroLeague » plus bas.
    "euroleague_basketball": [EUROLEAGUE_PATH],
    "hockey":                ["hockey/nhl"],
    "baseball":              ["baseball/mlb"],
    "americanfootball":      ["football/nfl"],
    "college_football":      ["football/college-football"],
    "aussierules":           ["australian-football/afl"],
    "rugbyleague":           ["rugby-league/3"],          # NRL
    # MMA : une carte = un événement, chaque combat = une « competition » à
    # deux ATHLÈTES (pas de homeAway) avec un drapeau `winner` une fois
    # terminé. Réglé 1-0 / 0-1 dans l'ordre des combattants du signal.
    "mma":                   ["mma/ufc"],
    # Tennis : le scoreboard rend le TOURNOI comme unique événement, avec ses
    # tableaux dans `groupings[].competitions[]` (2×239 matchs à l'US Open),
    # chaque match daté, à deux athlètes, drapeau `winner`. Les deux chemins
    # rendent le même tournoi mixte ; les matchs sont dédoublonnés par id.
    "tennis":                ["tennis/atp", "tennis/wta"],
}
# User-Agent ESPN. MESURÉ le 2026-09-03 depuis ce Codespace : « PREDATOR/1.0 »
# et un UA de navigateur reçoivent 403, « curl/8.5.0 », « Python-urllib/3.11 »
# et un UA de la forme « produit/version (+url) » reçoivent 200. Le pare-feu
# d'ESPN filtre donc sur la FORME de l'en-tête, pas sur l'adresse (les runners
# GitHub sont sur Azure comme ce Codespace). Surchargeable par l'env si la
# règle change encore — sans redéploiement.
_ESPN_USER_AGENT = os.environ.get(
    "ESPN_USER_AGENT", "predator-settlement/1.0 (+https://github.com/ipotrading-bot/predator)")
_SOURCE_HEADERS = {"espn": {"User-Agent": _ESPN_USER_AGENT}}

_TIMEOUT = int(os.environ.get("SCORE_SOURCES_TIMEOUT", "15"))

# Requêtes par SIGNAL sur la voie par équipe : 2 searchteams + au plus 4
# eventslast. Sans ce plafond, un slate de 25 signaux introuvables viderait le
# budget du jour sur des recherches d'équipes fantômes.
_TSDB_TEAMS_PER_SIDE = 2

# Statuts TERMINÉS. TheSportsDB n'a pas de vocabulaire unique : le football
# rend « FT »/« AET »/« PEN », d'autres sports « Match Finished » ou « Final ».
# Un statut ABSENT ne règle PAS (score possiblement en direct) — la ligne
# repassera au prochain audit, et l'attente est le comportement correct.
_TSDB_FINISHED = frozenset({"ft", "aet", "pen", "match finished", "finished", "final"})
# Statuts « après prolongation / tirs au but » : le score publié n'est pas
# celui des 90 minutes, seul que mesurent nos marchés de football. Refusés au
# football (même règle qu'ESPN et LiveScore), gardés ailleurs.
_TSDB_APRES_PROLONGATION = frozenset({"aet", "pen"})

# Sport interne → libellé strSport de TheSportsDB. Un sport absent de cette
# table passe la voie TSDB sans filtre de sport (l'appariement des deux noms
# + la date reste seul juge) — mieux qu'une table qu'on croit exhaustive.
_TSDB_SPORTS = {
    "soccer": "Soccer",
    "basketball": "Basketball",
    "euroleague_basketball": "Basketball",
    "baseball": "Baseball",
    "hockey": "Ice Hockey",
    "americanfootball": "American Football",
    "college_football": "American Football",
    "rugbyleague": "Rugby",
    "aussierules": "Australian Football",
    "mma": "Fighting",
    "boxing": "Fighting",
    "tennis": "Tennis",
}

# Caches de RUN (un audit règle des dizaines de matchs de la même journée).
_CACHE_MLB: dict[str, list] = {}
_CACHE_ESPN: dict[tuple[str, str], list] = {}
_CACHE_TSDB_TEAMS: dict[str, list] = {}
_CACHE_TSDB_EVENTS: dict[str, list] = {}
_CACHE_LS: dict[tuple[str, str], list] = {}
_CACHE_EL: dict[str, list] = {}
_CACHE_S365: dict[str, list] = {}


def reset_cache() -> None:
    """Vide les caches de run (tests, runs longs)."""
    _CACHE_MLB.clear()
    _CACHE_ESPN.clear()
    _CACHE_TSDB_TEAMS.clear()
    _CACHE_TSDB_EVENTS.clear()
    _CACHE_LS.clear()
    _CACHE_EL.clear()
    _CACHE_S365.clear()


# Compteur de RUN des requêtes de score, tenu au point de passage unique
# `_get_json` : réponses obtenues / requêtes en échec (panne réseau, HTTP
# refusé, JSON illisible OU budget journalier atteint). L'audit le lit pour
# distinguer « les sources n'ont pas répondu » (stérile) de « elles ont
# répondu, rien n'était réglable » (core/audit_engine.run).
_REQUETES = {"reponses": 0, "echecs": 0}


def requetes_du_run() -> dict:
    """{"reponses": n, "echecs": n} depuis la dernière remise à zéro."""
    return dict(_REQUETES)


def remettre_requetes_a_zero() -> None:
    """Remet le compteur de run à zéro (début d'audit, tests)."""
    _REQUETES["reponses"] = 0
    _REQUETES["echecs"] = 0


def _get_json(url: str, bucket: str, budget: int, source: str | None = None) -> dict | None:
    """GET JSON avec budget partagé. None sur toute panne — jamais d'exception.

    `source` (ex. « espn ») route la requête par `core.net` : proxy
    `{SOURCE}_PROXY` / `FREE_SOURCES_PROXY` s'il est configuré (le relais
    Cloudflare est retiré depuis le 2026-09-10) — la
    parade documentée si les runners GitHub se font refuser (leçon
    ESPN/SofaScore, INCIDENTS.md). Sans `source`, chemin direct inchangé."""
    if daily_quota.spent(bucket) >= budget:
        _REQUETES["echecs"] += 1
        log.warning("score_sources[%s]: budget journalier atteint (%d) — requête sautée",
                    bucket, budget)
        return None
    try:
        headers = dict(_SOURCE_HEADERS.get(source or "", {"User-Agent": "PREDATOR/1.0"}))
        if source:
            url_reelle, headers = net.prepare(source, url, headers)
            req = urllib.request.Request(url_reelle, headers=headers)
            with net.open_with_retry(source, req, _TIMEOUT) as resp:
                body = resp.read()
        else:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                body = resp.read()
        daily_quota.add(bucket, 1)
        data = json.loads(body.decode("utf-8", errors="replace"))
        _REQUETES["reponses"] += 1
        return data
    except Exception as e:                                        # noqa: BLE001
        _REQUETES["echecs"] += 1
        daily_quota.add(bucket, 1)
        log.warning("score_sources[%s]: %s — %s", bucket, url.split("?")[0], e)
        return None


def _split(match_name: str) -> tuple[str, str] | None:
    if " vs " not in (match_name or ""):
        return None
    home, away = (p.strip() for p in match_name.split(" vs ", 1))
    if len(home) < 3 or len(away) < 3:
        return None
    return home, away


def _jours(match_date: str) -> list[str]:
    """[jour, lendemain, veille] — un coup d'envoi tardif bascule de journée UTC."""
    if not match_date:
        return []
    try:
        d = datetime.fromisoformat(match_date)
    except ValueError:
        return [match_date]
    return [match_date,
            (d + timedelta(days=1)).strftime("%Y-%m-%d"),
            (d - timedelta(days=1)).strftime("%Y-%m-%d")]


# ── 1. MLB statsapi ───────────────────────────────────────────────────

def _mlb_du_jour(jour: str) -> list:
    if jour not in _CACHE_MLB:
        data = _get_json(f"{MLB_URL}?sportId=1&date={jour}", _MLB_BUCKET, MLB_DAILY_BUDGET)
        rows = []
        for day in (data or {}).get("dates", []):
            for g in day.get("games", []):
                st = (g.get("status") or {}).get("abstractGameState", "")
                teams = g.get("teams") or {}
                home = (teams.get("home") or {})
                away = (teams.get("away") or {})
                rows.append({
                    "home": ((home.get("team") or {}).get("name") or ""),
                    "away": ((away.get("team") or {}).get("name") or ""),
                    "home_score": home.get("score"),
                    "away_score": away.get("score"),
                    "final": st == "Final",
                    # Coup d'envoi UTC : `date=` est le jour LOCAL américain,
                    # seul `gameDate` rattache la ligne au match du signal.
                    "date": g.get("gameDate") or "",
                    "pk": g.get("gamePk"),
                })
        _CACHE_MLB[jour] = rows
    return _CACHE_MLB[jour]


# Écart maximal entre le coup d'envoi du signal et celui que DATE la source
# (statsapi `gameDate`, ESPN `date`, LiveScore `Esd`). Le match suivant d'une
# série ou d'un doublé de week-end se joue ~un jour plus tard : il sort. Les
# deux matchs d'un doubleheader restent dedans tous les deux : refus.
_ECART_COUP_D_ENVOI_MAX_H = 12

# Sports SANS garde de coup d'envoi sur ESPN et LiveScore : l'heure d'un match
# de tennis est un « pas avant » (le match suit le précédent sur le court,
# reports au lendemain mesurés — core/closing_line, « heure de l'EXCHANGE »),
# et un match reporté dans le tournoi reste le même pari pour le book. Deux
# joueurs ne se rejouent pas en trois jours : la garde n'y protège de rien.
_SANS_GARDE_COUP_D_ENVOI = frozenset({"tennis"})


def _mlb_du_creneau(r: dict, match_date: str, match_time: str) -> bool:
    """La ligne statsapi est-elle le match du signal ? Avec l'heure du signal :
    à _ECART_COUP_D_ENVOI_MAX_H près. Sans elle : même jour UTC. `gameDate`
    absent ou illisible : non."""
    t = coup_d_envoi(r.get("date")) if r.get("date") else None
    if t is None:
        return False
    ref = coup_d_envoi(match_time) if match_time else None
    if ref is not None:
        return abs((t - ref).total_seconds()) <= _ECART_COUP_D_ENVOI_MAX_H * 3600
    return t.strftime("%Y-%m-%d") == match_date


def _garde_coup_d_envoi(sport: str | None, match_time: str) -> bool:
    """La garde de coup d'envoi s'applique-t-elle (heure du signal connue,
    sport à camps fixes) ?"""
    return bool(match_time) and (sport or "").lower() not in _SANS_GARDE_COUP_D_ENVOI


def _au_coup_d_envoi(date_source, match_time: str, sport: str | None) -> bool:
    """Le candidat d'une source est-il daté au coup d'envoi du signal, à
    _ECART_COUP_D_ENVOI_MAX_H près ? True quand la garde ne s'applique pas
    ou qu'une des deux heures manque : le contrat d'avant (fenêtre de trois
    jours, candidat unique) reste alors seul juge — la garde ne fait que
    retirer des candidats datés ailleurs, jamais en inventer.

    Le défaut qu'elle ferme (même racine que la série MLB du 2026-12-12) :
    un match reporté ou pas encore terminé, avec un voisin TERMINÉ dans la
    fenêtre entre les deux mêmes équipes (séries NHL/NBA, doublé AHL du
    week-end), se réglait sur le voisin."""
    if not _garde_coup_d_envoi(sport, match_time):
        return True
    ref = coup_d_envoi(match_time)
    t = coup_d_envoi(date_source) if date_source else None
    if ref is None or t is None:
        return True
    return abs((t - ref).total_seconds()) <= _ECART_COUP_D_ENVOI_MAX_H * 3600


def result_from_mlb(match_name: str, match_date: str, match_time: str = "") -> dict | None:
    """Score final MLB depuis l'API officielle. Baseball seulement.

    Deux noms appariés, match DATÉ au coup d'envoi du signal (`gameDate`,
    `_mlb_du_creneau`), candidat unique, et seul `abstractGameState ==
    "Final"` règle (statsapi publie les scores en live). Les trois jours
    locaux de `_jours` sont lus EN ENTIER avant de décider : rendre au
    premier jour qui porte un candidat réglait un pari sur le match de la
    veille ou du lendemain de la même série.

    Rend None si statsapi ne connaît pas le match (la chaîne continue), et
    `{"completed": False}` s'il le connaît sans score final réglable (reporté,
    en cours, doubleheader) : statsapi fait alors foi et `fetch_score`
    s'arrête, sinon ESPN ou TheSportsDB régleraient sur un autre match de la
    série.
    """
    parts = _split(match_name)
    if not parts or not match_date:
        return None
    home, away = parts
    vus: dict = {}
    for jour in _jours(match_date):
        for r in _mlb_du_jour(jour):
            # Un nom vide chez la source n'apparie rien.
            if not (r["home"] and r["away"]):
                continue
            if not (strict_team_match(home, r["home"])
                    and strict_team_match(away, r["away"])):
                continue
            if not _mlb_du_creneau(r, match_date, match_time):
                continue
            cle = r.get("pk") or id(r)
            # Match suspendu puis repris : même gamePk sur deux jours, la
            # ligne finale l'emporte.
            if cle not in vus or r["final"]:
                vus[cle] = r
    if not vus:
        return None
    if len(vus) > 1:
        log.info("SETTLE SKIP | %s — %d matchs MLB correspondent, on ne devine pas",
                 match_name, len(vus))
        return {"completed": False, "source": "mlb_statsapi"}
    r = next(iter(vus.values()))
    if not (r["final"] and r["home_score"] is not None and r["away_score"] is not None):
        log.info("SETTLE SKIP | %s — match MLB connu, pas terminé", match_name)
        return {"completed": False, "source": "mlb_statsapi"}
    log.info("SETTLE mlb_statsapi | %s | %d-%d (0 appel IA)",
             match_name, int(r["home_score"]), int(r["away_score"]))
    return {"home_score": int(r["home_score"]), "away_score": int(r["away_score"]),
            "completed": True, "source": "mlb_statsapi"}


# ── 1bis. ESPN (scoreboard public, sans clé) ─────────────────────────

def _espn_fenetre(match_date: str) -> str | None:
    """Fenêtre `AAAAMMJJ-AAAAMMJJ` : veille → lendemain autour de la date ;
    None sans date (rien n'est cherché, voir `fetch_score`). Elle n'est PAS
    envoyée telle quelle : `_espn_events` la lit jour par jour (`_espn_jour`)."""
    try:
        d = datetime.fromisoformat(match_date)
    except (TypeError, ValueError):
        return None
    return f"{d - timedelta(days=1):%Y%m%d}-{d + timedelta(days=1):%Y%m%d}"


def _espn_jour(path: str, jour: str) -> list:
    """Les événements ESPN d'UN jour (`dates=AAAAMMJJ`), en cache pour le run.

    ⛔ Jamais de plage `dates=A-B` : ESPN la refuse par un HTTP 400 depuis le
    2026-09-15 (~21:30 UTC ; mesuré le 2026-09-17 sur soccer/all,
    basketball/nba, basketball/wnba, baseball/mlb — le même chemin sur un
    jour seul rend 200). Le tennis se lisait déjà ainsi depuis le 09-05 : la
    plage n'y rendait rien. C'est désormais la règle pour tous les chemins.

    Cache par JOUR et non par fenêtre : l'audit ouvre une fenêtre autour de
    chaque date de match et deux fenêtres voisines partagent leurs jours —
    une requête par jour et par chemin pour tout le run."""
    if path == EUROLEAGUE_PATH:
        return _euroleague_jour(jour)
    cle = (path, jour)
    if cle not in _CACHE_ESPN:
        url = f"{ESPN_BASE}/{path}/scoreboard?dates={jour}&limit=1000"
        data = _get_json(url, _ESPN_BUCKET, ESPN_DAILY_BUDGET, source="espn") or {}
        _CACHE_ESPN[cle] = list(data.get("events") or [])
    return _CACHE_ESPN[cle]


# ── 1ter. EuroLeague — API officielle de la ligue (2026-10-01) ────────
#
# POURQUOI. L'Euroleague était ACHETÉE à OddsAPI (3 crédits par achat, 1xbet
# et Pinnacle y cotent h2h, totaux et handicaps) et chacun de ses matchs
# sortait « NON RÉGLABLE — ESPN muet sur ce sport » : le scoreboard ESPN
# `basketball/euroleague` existe mais ne liste rien. Saison 2026-27 ouverte le
# 2026-09-24, 380 matchs jusqu'au 2027-04-16, du MARDI au VENDREDI : deux
# journées entières payées pour rien avant la mesure du 2026-10-01.
#
# LA SOURCE. `api-live.euroleague.net`, l'API publique de la ligue, sans clé
# ni compte : `/v2/competitions/E/seasons/E<année>/games` rend la saison
# entière, chaque match avec `utcDate`, `played`, et `local`/`road`
# (`club.name`, `score`). Mesuré le 2026-10-01 : 380 matchs, 20 joués, scores
# des journées 1 et 2 présents.
#
# COMMENT ELLE ENTRE. Chaque match est rendu sous la FORME d'un événement
# ESPN (`competitions[].competitors[]`, `status.type`), servi par
# `_espn_jour` sous le pseudo-chemin `EUROLEAGUE_PATH`. Tout l'étage ESPN
# s'applique donc tel quel : les DEUX noms appariés strictement, candidat
# UNIQUE, statut terminé seul, couverture au périmètre (`fixtures_espn`).
# Aucune seconde copie de ces règles.
#
# LES NOMS. Les clubs portent un sponsor qui change (« Armani Olimpia Milan »
# chez la ligue, « Pallacanestro Olimpia Milano » chez OddsAPI) : le nom long
# ne suffit pas, le nom court de l'API (« Milan ») est nécessaire. Mais deux
# noms courts d'un mot peuvent se ressembler assez pour s'apparier — mesuré :
# « Žalgiris » ≈ « Paris » et « Partizan » ≈ « Paris » (ratio 0,62). La règle
# est DÉRIVÉE du calendrier lu, aucune liste à la main : quand les noms
# courts de deux clubs s'apparient, le plus COURT des deux n'est pas exposé
# (`_euroleague_noms_courts`) — « Paris » sort, « Paris Basketball » reste.
# Rejeu du 2026-10-01 sur les 20 noms d'OddsAPI × 20 clubs : chaque nom
# désigne UN club (tests/test_euroleague_scores.py porte ce tableau). Et le
# contrat de l'étage tient le reste : les DEUX camps sur un candidat unique.
#
# RÈGLE 13. Budget : EUROLEAGUE_DAILY_BUDGET (1 requête par run, ~16/jour).
# RETRAIT si, à la revue du 2026-11-15, moins de 8 signaux Euroleague sur 10
# émis depuis le 2026-10-01 ont été réglés par cette voie, ou si l'API refuse
# les runners (HTTP ≠ 200 sur trois audits de suite) : remettre alors le
# chemin à vide et sortir la ligue de l'achat (modèle de la boxe,
# `core.odds_api.LIGUES_RETIREES`). Gardien : tests/test_euroleague_scores.py.
# REVUE DU 2026-11-15, faite le 2026-11-18 — LA VOIE RESTE : 43 signaux
# Euroleague sur 43 émis depuis le 2026-10-01 sont réglés (28 recommandés,
# 15 fantômes), et `meta.quota_euroleague_results_<jour>` montre 1 à 21
# requêtes servies par jour de match pour un budget de 60. Le second critère
# (HTTP ≠ 200 sur trois audits de suite) reste en vigueur sans date ;
# prochaine relecture à la fin de la saison, le 2027-04-16.
EUROLEAGUE_BASE = "https://api-live.euroleague.net/v2/competitions/E/seasons"
# La saison change de code à l'été : un match d'octobre 2026 comme un match
# d'avril 2027 appartiennent à « E2026 ».
_EL_MOIS_DE_BASCULE = 8


def _euroleague_saison(jour: str) -> str:
    """Code de saison (« E2026 ») du jour AAAAMMJJ. Pur."""
    annee, mois = int(jour[:4]), int(jour[4:6])
    return f"E{annee if mois >= _EL_MOIS_DE_BASCULE else annee - 1}"


def _euroleague_noms_courts(matchs: list) -> dict[str, list[str]]:
    """{code du club: noms courts SÛRS à exposer}, dérivé des matchs lus —
    voir « LES NOMS » ci-dessus. Pur."""
    longs: dict[str, str] = {}
    courts: dict[str, list[str]] = {}
    for match in matchs:
        for cle in ("local", "road"):
            club = (match.get(cle) or {}).get("club") or {}
            code = str(club.get("code") or club.get("name") or "")
            if not code or code in longs:
                continue
            longs[code] = (club.get("name") or "").strip()
            vus: list[str] = []
            for n in (club.get("abbreviatedName"), club.get("editorialName")):
                n = (n or "").strip()
                if n and n != longs[code] and n not in vus:
                    vus.append(n)
            courts[code] = vus
    paires = [(code, n) for code, noms in courts.items() for n in noms]
    retires: set[tuple[str, str]] = set()
    for i, (c1, a) in enumerate(paires):
        for c2, b in paires[i + 1:]:
            if c1 == c2 or not (_apparie(a, b) or _apparie(b, a)):
                continue
            if len(a) <= len(b):
                retires.add((c1, a))
            if len(b) <= len(a):
                retires.add((c2, b))
    return {code: [n for n in noms if (code, n) not in retires]
            for code, noms in courts.items()}


def _euroleague_evenement(match: dict, courts: dict | None = None) -> dict | None:
    """Un match de l'API EuroLeague sous la forme d'un événement ESPN. None
    s'il manque un camp ou la date. Un match n'est TERMINÉ que si l'API le dit
    (`played`) ET que les deux scores sont posés : jamais un score en cours.
    `courts` : noms courts sûrs par club (`_euroleague_noms_courts`)."""
    date = match.get("utcDate") or ""
    camps = []
    for cle, cote in (("local", "home"), ("road", "away")):
        camp = match.get(cle) or {}
        club = camp.get("club") or {}
        nom = (club.get("name") or "").strip()
        if not nom:
            return None
        surs = list((courts or {}).get(str(club.get("code") or nom)) or [])
        camps.append({"homeAway": cote, "score": camp.get("score"),
                      "team": {"displayName": nom,
                               "shortDisplayName": surs[0] if surs else None,
                               "name": surs[1] if len(surs) > 1 else None}})
    if not date:
        return None
    try:
        scores = [int(c["score"]) for c in camps]
    except (TypeError, ValueError):
        scores = [0, 0]
    termine = bool(match.get("played")) and min(scores) > 0
    for c, sc in zip(camps, scores):
        c["score"] = str(sc) if termine else None
    ident = str(match.get("identifier") or match.get("id") or date)
    phase = ((match.get("phaseType") or {}).get("name") or "").lower()
    return {"id": ident, "date": date,
            "season": {"type": 2 if "regular" in phase else 3},
            "competitions": [{
                "id": ident, "date": date, "competitors": camps,
                "status": {"type": {"completed": termine,
                                    "state": "post" if termine else "pre",
                                    "name": "STATUS_FINAL" if termine else "STATUS_SCHEDULED"}}}]}


def _euroleague_matchs(saison: str) -> list:
    """Tous les matchs de la saison, en cache pour le run. [] sur panne."""
    if saison not in _CACHE_EL:
        data = _get_json(f"{EUROLEAGUE_BASE}/{saison}/games?limit=500",
                         _EL_BUCKET, EUROLEAGUE_DAILY_BUDGET) or {}
        matchs = data.get("data") if isinstance(data, dict) else None
        _CACHE_EL[saison] = list(matchs or [])
        log.info("score_sources[euroleague]: %d match(s) lus pour %s (%d joués) | "
                 "%d/%d req aujourd'hui", len(_CACHE_EL[saison]), saison,
                 sum(1 for m in _CACHE_EL[saison] if m.get("played")),
                 daily_quota.spent(_EL_BUCKET), EUROLEAGUE_DAILY_BUDGET)
    return _CACHE_EL[saison]


def _euroleague_jour(jour: str) -> list:
    """Les matchs d'Euroleague du jour UTC `AAAAMMJJ`, en événements de forme
    ESPN. La saison est lue une fois par run, le tri par jour est local."""
    cible = f"{jour[:4]}-{jour[4:6]}-{jour[6:8]}"
    out = []
    matchs = _euroleague_matchs(_euroleague_saison(jour))
    courts = _euroleague_noms_courts(matchs)
    for match in matchs:
        if str(match.get("utcDate") or "")[:10] != cible:
            continue
        ev = _euroleague_evenement(match, courts)
        if ev:
            out.append(ev)
    return out


def _jours_de_fenetre(fenetre: str, plafond: int = 10) -> list[str]:
    """Les jours AAAAMMJJ d'une fenêtre `A-B` (ou `A`), au plus `plafond`."""
    debut, _, fin = fenetre.partition("-")
    fin = fin or debut
    try:
        a, b = datetime.strptime(debut, "%Y%m%d"), datetime.strptime(fin, "%Y%m%d")
    except ValueError:
        return []
    if b < a:
        a, b = b, a
    return [(a + timedelta(days=i)).strftime("%Y%m%d")
            for i in range(min((b - a).days + 1, plafond))]


def _espn_events(path: str, fenetre: str) -> list:
    """Les événements du chemin sur la fenêtre, un jour de requête à la fois
    (`_espn_jour`). Un même match rendu par deux jours voisins — ESPN date au
    fuseau américain, un coup d'envoi tardif en UTC bascule — n'est gardé
    qu'une fois."""
    events: list = []
    vus_ev: set = set()
    vus_comp: set = set()
    for jour in _jours_de_fenetre(fenetre):
        for ev in _espn_jour(path, jour):
            # Les tournois (tennis) rendent leurs tableaux entiers quelle que
            # soit la date demandée : on borne les competitions AU JOUR
            # demandé. Copie de l'événement — celui du cache sert aux autres
            # fenêtres du run.
            if ev.get("groupings"):
                comps = []
                for comp in _espn_competitions(ev, jour):
                    cid = comp.get("id")
                    if cid and cid in vus_comp:
                        continue
                    if cid:
                        vus_comp.add(cid)
                    comps.append(comp)
                events.append(dict(ev, competitions=comps, groupings=[]))
                continue
            eid = str(ev.get("id") or "")
            if eid and eid in vus_ev:
                continue
            if eid:
                vus_ev.add(eid)
            events.append(ev)
    return events


def _espn_noms(competitor: dict) -> list[str]:
    """Les libellés sous lesquels ESPN désigne une équipe (displayName,
    shortDisplayName, name, location) ou un athlète (fullName, displayName,
    shortName) — l'appariement strict en essaie un."""
    team = competitor.get("team") or {}
    ath = competitor.get("athlete") or {}
    return [n for n in (team.get("displayName"), team.get("shortDisplayName"),
                        team.get("name"), team.get("location"),
                        ath.get("fullName"), ath.get("displayName"), ath.get("shortName")) if n]


def _dans_fenetre(date_iso: str | None, fenetre: str) -> bool:
    """`date_iso` (ESPN, ex. 2026-08-24T15:05Z) tombe-t-elle dans
    `AAAAMMJJ-AAAAMMJJ` ? Une date illisible n'est pas gardée."""
    try:
        jour = datetime.fromisoformat(str(date_iso)[:10]).strftime("%Y%m%d")
        debut, _, fin = fenetre.partition("-")
        return debut <= jour <= (fin or debut)
    except (TypeError, ValueError):
        return False


def _espn_competitions(ev: dict, fenetre: str | None = None) -> list:
    """Un événement d'équipe porte UNE competition ; une carte MMA en porte
    une par combat ; un tournoi de tennis les range dans `groupings` (un par
    tableau) et le scoreboard rend TOUT le tournoi quelle que soit la date
    demandée — on ne garde alors que les matchs datés DANS la fenêtre."""
    out = list(ev.get("competitions") or [])
    for g in ev.get("groupings") or []:
        for comp in g.get("competitions") or []:
            if fenetre and not _dans_fenetre(comp.get("date"), fenetre):
                continue
            out.append(comp)
    return out


# Lettres que NFKD ne DÉCOMPOSE pas : ce ne sont pas « une lettre + un accent »
# mais des lettres à part entière, que le retrait des diacritiques laisse donc
# intactes. Le 2026-12-03, « Bitlis 1916 Futbol Spor Kulubu vs Kasimpasa
# Istanbul » (Coupe de Turquie, signal 14091) est resté ACTIF 25 h : LiveScore
# publiait le match, FT 0-3, sous « Bitlis 1916 vs Kasımpaşa ». Le « ş » se
# décompose (s + cédille), le « ı » sans point (U+0131) non : « kasımpasa » ≠
# « kasimpasa », un seul camp reconnu, rien réglé. ESPN écrit « Kasimpasa » :
# le défaut ne se voit que sur un match que LiveScore est SEUL à lister.
# MESURÉ sur trois journées LiveScore (2026-12-01 au 03, 892 noms de camps) :
# le « ı » est la SEULE lettre qui survit au pliage, 1 nom sur 892.
# ⛔ N'y entre qu'une lettre VUE sur une affiche réelle (règle « toujours
# vérifier les noms ») : « ø », « ł », « ß » n'y sont pas, aucun nom mesuré
# n'en porte. Gardien : tests/test_pliage_lettres.py.
_LETTRES_SANS_DECOMPOSITION = str.maketrans({"ı": "i"})


def _fold(s: str) -> str:
    """Sans diacritiques, en minuscules : « Tepatitlán » = « Tepatitlan ».
    ESPN accentue (ou pas) à sa façon ; les sources de cotes aussi.
    Les lettres sans décomposition Unicode (« ı » turc) sont ramenées à leur
    lettre latine par `_LETTRES_SANS_DECOMPOSITION`."""
    return "".join(c for c in unicodedata.normalize("NFKD", s or "")
                   if not unicodedata.combining(c)
                   ).lower().translate(_LETTRES_SANS_DECOMPOSITION)


# ── Exonymes : la même ville, deux langues ───────────────────────────
#
# Le 2026-09-19, Hamburger SV vs 1. FC Köln (Bundesliga) n'a pas pu être
# réglé : ESPN publiait « FC Cologne at Hamburg SV », terminé, et LiveScore
# « Hamburger SV vs FC Cologne ». Les deux sources traduisent le nom de la
# ville, la source de cotes ne le fait pas — aucun rapprochement textuel ne
# peut franchir Köln → Cologne. Le signal est resté actif, l'audit s'est
# déclaré STÉRILE (2 éligibles, 0 réglé) et la purge a été repoussée.
#
# Ce n'est PAS un pont d'alias appris (celui-là avait appris 4 alias faux sur
# 5, INCIDENTS.md « Le pont d'alias ») : c'est une table FIXE d'exonymes de
# villes, vérifiable mot à mot, sans apprentissage ni budget. Elle n'assouplit
# rien : elle ajoute une VARIANTE du nom servi par la source, que
# `strict_team_match` juge ensuite exactement comme avant — « 1. FC Köln » vs
# « Viktoria Köln » reste refusé, et les deux voies exigent toujours les DEUX
# camps sur un candidat UNIQUE.
#
# Le mot est remplacé ENTIER (« cologne » ≠ « colognes ») et dans les deux
# sens, pour ne dépendre ni de la langue de la source ni de celle du book.
# Gardien : tests/test_exonymes.py.
_EXONYMES: dict[str, str] = {
    # Allemagne — Big 5 et coupes d'Europe
    "cologne":    "koln",
    "munich":     "munchen",
    "nuremberg":  "nurnberg",
    # Italie
    "milan":      "milano",
    "turin":      "torino",
    "naples":     "napoli",
    "rome":       "roma",
    "florence":   "firenze",
    "genoa":      "genova",
    "venice":     "venezia",
    # Espagne / Portugal
    "seville":    "sevilla",
    "lisbon":     "lisboa",
    # Reste de l'Europe des coupes
    "prague":     "praha",
    "vienna":     "wien",
    "warsaw":     "warszawa",
    "copenhagen": "kobenhavn",
    "moscow":     "moskva",
    "belgrade":   "beograd",
    "bucharest":  "bucuresti",
    "athens":     "athina",
    "brussels":   "bruxelles",
    "the hague":  "den haag",
}
_EXONYMES_BIDIR = {**_EXONYMES, **{v: k for k, v in _EXONYMES.items()}}


# ── Alias de clubs : le même club, deux NOMS ─────────────────────────
#
# Le 2026-10-02, « CD Inca vs Municipal Limeno » (Primera salvadorienne,
# bet365) n'a pas pu être réglé alors que LiveScore publiait le match, terminé
# 2-1, sous « Inca Aruba vs Municipal Limeno » — même ligue, même coup d'envoi.
# Le club porte son nom de sponsor chez la source de scores : aucun
# rapprochement textuel ne franchit « CD Inca » → « Inca Aruba », la sonde
# `_journal_alias` s'est tue (5 événements à un seul camp reconnu) et l'audit
# est sorti STÉRILE. Même jour, même mécanisme : « Reilac Shiga FC » (1xbet)
# est « MIO Biwako Shiga », son ancien nom, chez LiveScore.
#
# Comme les exonymes, ce n'est PAS un pont d'alias appris (INCIDENTS.md « Le
# pont d'alias ») : c'est une table FIXE, chaque ligne promue À LA MAIN après
# avoir vu les DEUX écritures sur la même affiche (ligue, adversaire, heure) —
# la « décision humaine » que `_journal_alias` réserve. Elle n'assouplit rien :
# elle ajoute une VARIANTE au nom servi par la source, jugée ensuite par
# `strict_team_match` comme avant, et le règlement exige toujours les DEUX
# camps sur un candidat UNIQUE.
#
# Le nom est remplacé ENTIER (« inca aruba » oui, « inca aruba ii » non), dans
# les deux sens, et les deux écritures comptent au moins deux mots : un mot nu
# s'apparierait par containment à n'importe quel voisin.
# ⛔ N'y entre qu'un alias VU sur une affiche réelle, jamais un alias déduit.
# Gardien : tests/test_alias_clubs.py.
_ALIAS_CLUBS: dict[str, str] = {
    # nom chez le book        : nom chez la source de scores
    "cd inca":         "inca aruba",          # Salvador, vu le 2026-10-02
    "reilac shiga fc": "mio biwako shiga",    # Japon J3, vu le 2026-10-02
}
_ALIAS_CLUBS_BIDIR = {**_ALIAS_CLUBS, **{v: k for k, v in _ALIAS_CLUBS.items()}}


# ── Noms de PAYS : anglais, local, français ──────────────────────────
#
# Les books écrivent « Czech Republic », « USA », « United Arab Emirates » ;
# ESPN et LiveScore écrivent « Czechia », ESPN « United States », LiveScore
# « UAE ». Aucun rapprochement textuel ne franchit ces écarts, et une source
# peut écrire en français (« Allemagne », « Pays-Bas »).
#
# MESURÉ le 2026-10-02 sur les journées réelles du 01 au 06/10 (trêve
# internationale, 150 sélections chez ESPN, 157 chez LiveScore) contre les
# noms de sélections relevés en base côté book : NON appariés — « Czech
# Republic » / « Czechia » (les deux sources), « USA » / « United States »
# (ESPN), « United Arab Emirates » / « UAE » (LiveScore), « Kyrgyzstan »
# (LiveScore) / « Kyrgyz Republic » (ESPN). Appariés sans aide : « Turkey » /
# « Türkiye », « China PR » / « China », « Congo DR » / « DR Congo », les
# « St. » / « Saint ». En français, `strict_team_match` laisse passer 28 noms
# sur 39 essayés ; les 11 refusés sont ci-dessous.
#
# Même statut que les exonymes de villes : une table FIXE, vérifiable mot à
# mot dans un dictionnaire, sans apprentissage. Chaque ligne est un GROUPE
# d'écritures du même pays ; la première est celle des books. Le nom est
# reconnu ENTIER (« Czechia » oui, « Czechia Praha » non), son étage éventuel
# (« U21 », « W ») est reporté tel quel, et le règlement exige toujours les
# DEUX camps sur un candidat UNIQUE.
# ⚠️ Cette table ne RESSERRE rien : `strict_team_match` rapproche toujours
# « Australia » et « Austria », « Slovenia » et « Slovakia », « Iraq » et
# « Israel » sur un seul camp. Rejoué le 2026-10-02 : sur 129 matchs de
# sélections A, aucun n'avait un autre événement apparié sur les deux camps —
# c'est le contrat qui protège, pas la finesse du nom.
# Gardien : tests/test_alias_pays.py.
_ALIAS_PAYS: tuple[tuple[str, ...], ...] = (
    ("czech republic", "czechia", "republique tcheque", "tchequie"),
    ("usa", "united states", "united states of america", "etats unis"),
    ("united arab emirates", "uae", "emirats arabes unis"),
    ("kyrgyzstan", "kyrgyz republic", "kirghizistan"),
    ("south korea", "republic of korea", "korea republic", "coree du sud"),
    ("ivory coast", "cote d'ivoire"),
    ("turkey", "turkiye", "turquie"),
    ("germany", "allemagne"),
    ("england", "angleterre"),
    ("netherlands", "holland", "pays bas"),
    ("switzerland", "suisse"),
    ("norway", "norvege"),
    ("wales", "pays de galles"),
    ("scotland", "ecosse"),
    ("hungary", "hongrie"),
)
_PAYS_GROUPE = {ecriture: groupe for groupe in _ALIAS_PAYS for ecriture in groupe}
# Étage porté en fin de nom par une sélection (« Czechia U21 », « England W ») :
# reconnu pour être reporté sur la variante, jamais pour être deviné.
_PAYS_ETAGE = re.compile(r"^(?P<pays>.+?)(?P<etage>(?:\s+(?:u\d{2}|w|women|femmes))+)$")


def _cle_pays(plie: str) -> str:
    """Forme de recherche d'un nom de pays déjà plié : tirets et points
    deviennent des espaces (« Pays-Bas », « États-Unis », « U.S.A »)."""
    return " ".join(plie.replace("-", " ").replace(".", " ").replace("’", "'").split())


def _variantes_pays(plie: str) -> list[str]:
    """Les autres écritures du pays que désigne `plie` (nom ENTIER, étage
    éventuel reporté), [] si ce n'est pas un pays de la table."""
    cle = _cle_pays(plie)
    etage = ""
    if cle not in _PAYS_GROUPE:
        m = _PAYS_ETAGE.match(cle)
        if not m or m.group("pays") not in _PAYS_GROUPE:
            return []
        cle, etage = m.group("pays"), m.group("etage")
    return [autre + etage for autre in _PAYS_GROUPE[cle] if autre != cle]


def _variantes(nom: str) -> list[str]:
    """`nom` plié, plus son alias de club (nom ENTIER, voir `_ALIAS_CLUBS`),
    les autres écritures de son pays (`_ALIAS_PAYS`) et ses traductions
    d'exonyme quand il en contient une.

    Un seul mot est traduit à la fois (aucun nom réel n'en porte deux) et
    seulement en MOT ENTIER : « FC Cologne » devient « FC Koln », « Colognes »
    ne bouge pas.

    Un libellé d'UN SEUL mot n'est jamais traduit. ESPN sert aussi des formes
    nues (`name`/`shortDisplayName` = « Cologne ») et `strict_team_match`
    accepte le containment : « Viktoria Köln » aurait alors été apparié à
    « Cologne », donc au 1. FC. La forme longue (`displayName` = « FC
    Cologne ») suffit à régler le match, et ce refus garde les voisins de
    ville hors d'atteinte — mesuré par tests/test_exonymes.py.
    """
    plie = _fold(nom)
    mots = plie.split()
    sorties = [plie]
    alias = _ALIAS_CLUBS_BIDIR.get(" ".join(mots))
    if alias:
        sorties.append(alias)
    sorties.extend(_variantes_pays(plie))
    if len(mots) < 2:
        return sorties
    for i, mot in enumerate(mots):
        autre = _EXONYMES_BIDIR.get(mot)
        if autre:
            sorties.append(" ".join(mots[:i] + [autre] + mots[i + 1:]))
    return sorties


def _apparie(nom_signal: str, nom_source: str, restes: bool = True) -> bool:
    """Le nom du signal et celui de la source désignent-ils la même équipe ?
    Même jugement qu'avant ; les exonymes n'ajoutent que des variantes."""
    plie_signal = _fold(nom_signal)
    return any(strict_team_match(plie_signal, v, restes=restes)
               for v in _variantes(nom_source))


# ── Franchises : un SURNOM ou une VILLE seuls ne désignent pas une équipe ──
#
# Le 2026-11-11, « South Florida Bulls vs Saint Josephs Hawks » (basket
# universitaire, odds-api.io « USA - NCAA ») a été émis en RECOMMANDÉ : le
# scoreboard NBA listait « Atlanta Hawks at Chicago Bulls » le 14, et ESPN
# publie pour chaque franchise son surnom nu (`name` = « Bulls », « Hawks »)
# et sa ville nue (`location`). Le containment de `strict_team_match` les
# trouvait dans le nom du signal, des DEUX côtés : la garde « deux camps »
# de `_reglable` (2026-10-01) passait, sur deux homonymes. Signal 12558
# jamais réglable, quatre audits de suite en échec le 12. Le règlement lit les mêmes
# noms : joué le même jour, il aurait écrit le score de la NBA (et « Texas
# Stars vs Iowa Wild », AHL admise le 2026-11-10, celui de Dallas–Minnesota).
#
# Règle : quand ESPN nomme l'équipe « <ville> <surnom> » (structure LUE dans
# sa réponse, aucune liste — règle 6), une forme courte ne vaut que si ce
# qui RESTE du nom du signal ne contredit pas l'autre moitié du nom entier :
# « South Florida » contredit « Chicago », « LA » (sigle, 3 lettres au plus)
# ou rien ne contredisent pas. Elle ne fait que REFUSER. Les clubs dont
# ESPN répète le nom entier dans `name` et `location` (tout le football) et
# les athlètes ne sont pas concernés. Gardien : tests/test_homonymes_franchise.py.
_MOT = re.compile(r"[a-z0-9]+")
_FRANCHISE_SEUIL = 0.60          # le seuil de `strict_team_match`
_FRANCHISE_LIAISONS = frozenset({"the", "of", "de", "la", "le", "and"})


def _mots(nom: str) -> list[str]:
    return _MOT.findall(_fold(nom))


def _contredit(nom_signal: str, court: str, entier: str) -> bool:
    """Le nom du signal, apparié à la forme courte `court`, porte-t-il un
    reste PLEIN qui ne ressemble pas au reste du nom `entier` ? Pur."""
    pris = set(_mots(court))
    reste_signal = " ".join(t for t in _mots(nom_signal)
                            if t not in pris and t not in _FRANCHISE_LIAISONS)
    reste_source = " ".join(t for t in _mots(entier)
                            if t not in pris and t not in _FRANCHISE_LIAISONS)
    if len(reste_signal) <= 3 or len(reste_source) <= 3:
        return False                     # sigle ou rien : aucune preuve du contraire
    return difflib.SequenceMatcher(None, reste_signal, reste_source).ratio() < _FRANCHISE_SEUIL


def _franchise(competitor: dict) -> str | None:
    """Le nom entier si ESPN nomme l'équipe « <ville> <surnom> », None sinon
    (club de football, athlète, réponse incomplète)."""
    team = competitor.get("team") or {}
    entier, ville, surnom = (team.get(k) or "" for k in ("displayName", "location", "name"))
    if ville and surnom and _mots(entier) == _mots(ville) + _mots(surnom):
        return entier
    return None


def _meme_equipe(nom_signal: str, competitor: dict, restes: bool = True) -> bool:
    entier = _franchise(competitor)
    if entier is None:
        return any(_apparie(nom_signal, n, restes=restes)
                   for n in _espn_noms(competitor))
    # Nom entier : la règle des restes TOUJOURS — son exemption à l'émission
    # (`restes=False`) a été mesurée sur le football seul (2026-09-15).
    if _apparie(nom_signal, entier, restes=True):
        return True
    return any(_apparie(nom_signal, n, restes=restes) and not _contredit(nom_signal, n, entier)
               for n in _espn_noms(competitor) if n != entier)


def _espn_cotes(comp: dict, home: str, away: str,
                restes: bool = True) -> tuple[int, dict, dict] | None:
    """(nombre de côtés appariés, compétiteur domicile, extérieur) pour le
    meilleur ordre — par `homeAway` quand ESPN le donne, sinon (athlètes)
    dans les deux ordres ; None si la competition n'a pas deux compétiteurs."""
    comps = comp.get("competitors") or []
    dom, ext = _espn_camp(comp, "home"), _espn_camp(comp, "away")
    if dom and ext:
        paires = [(dom, ext)]
    elif len(comps) == 2:
        paires = [(comps[0], comps[1]), (comps[1], comps[0])]
    else:
        return None
    meilleur = None
    for a, b in paires:
        n = int(_meme_equipe(home, a, restes)) + int(_meme_equipe(away, b, restes))
        if meilleur is None or n > meilleur[0]:
            meilleur = (n, a, b)
    return meilleur


# Sports dont le « score » n'est PAS un décompte : ESPN ne publie pas de
# score chiffré pour un combat ni pour un match de tennis, seulement un
# drapeau `winner` — d'où le 1-0 / 0-1 de `_espn_candidat`. Un tel couple
# règle un h2h, JAMAIS un total ni un handicap : 1+0 = 1 donnerait « Moins
# de » gagnant et « Plus de » perdant à tous les coups (mesuré le 2026-09-17,
# trois totaux tennis du ledger portaient déjà cette signature). Le décompte
# réel, quand il existe, voyage à part (`decompte`).
SPORTS_SCORE_DRAPEAU = frozenset({"tennis", "mma"})


def _espn_decompte(a: dict, b: dict) -> tuple[int, int] | None:
    """Décompte réel des deux camps depuis les `linescores` ESPN — pour le
    tennis, les JEUX set par set (mesuré le 2026-09-17 : Shelton-Tsitsipas
    6-2 6-3 6-4 = 27 jeux, Sabalenka-Pegula 7-5 6-2 = 20). None si l'un des
    deux camps n'a pas de ligne de score : on ne complète pas un décompte."""
    out = []
    for camp in (a, b):
        lignes = camp.get("linescores")
        if not lignes:
            return None
        try:
            out.append(int(sum(float(l.get("value") or 0) for l in lignes)))
        except (TypeError, ValueError):
            return None
    return (out[0], out[1])


def _espn_paire(comp: dict, home: str, away: str) -> tuple[dict, dict] | None:
    """(compétiteur domicile, compétiteur extérieur) si les DEUX noms du
    signal s'apparient strictement (accents repliés) ; None sinon. C'est le
    contrat du RÈGLEMENT : un seul nom ne règle jamais (leçon Pastoreo)."""
    cotes = _espn_cotes(comp, home, away)
    if cotes and cotes[0] == 2:
        return cotes[1], cotes[2]
    return None


def _espn_camp(competition: dict, camp: str) -> dict | None:
    for c in competition.get("competitors") or []:
        if c.get("homeAway") == camp:
            return c
    return None


def _espn_apres_prolongation(statut: dict, sport: str | None = None) -> bool:
    """Match de football conclu après prolongation ou aux tirs au but
    (`STATUS_FINAL_AET`, `STATUS_FINAL_PEN`) : ESPN n'en publie que le score
    FINAL, alors qu'un pari se règle à 90 minutes. Refusé ici, le match passe
    à l'étage suivant — LiveScore lit le score à 90 min depuis le 2026-09-24.
    Audit du 2026-09-24 : 5 FINAL_PEN en 5 jours dans soccer/all, et le
    correctif LiveScore était contourné dès qu'ESPN connaissait le match.
    Les prolongations des sports US comptent pour le pari et ne sont PAS
    concernées — ESPN les rend d'ailleurs en `STATUS_FINAL` simple (relevé
    du 2026-12-13 : 110 matchs NBA/NHL/NFL sur cinq dates, aucun `_OT`).
    `STATUS_FINAL_OT` et `STATUS_FINAL_2OT` n'ont été vus que dans
    `soccer/all` (3 matchs sur 1 028, football nord-américain à
    prolongation) : pour le football, même refus que `_AET`."""
    nom = (statut.get("name") or "").upper()
    if nom.endswith("_AET") or nom.endswith("_PEN"):
        return True
    return sport == "soccer" and nom.endswith("OT")


# Statuts ESPN d'un match JOUÉ jusqu'au bout. `completed` + `post` ne suffit
# pas : relevé le 2026-12-12 (atp/wta, nhl, nba, nfl, ufc, soccer/all, mlb),
# `STATUS_RETIRED` (abandon, 45 matchs) et `STATUS_WALKOVER` (forfait, 20)
# sont eux aussi `completed`/`post`, avec un vainqueur déclaré. Un abandon ou
# un forfait ne se règle pas comme un match joué (LiveScore refuse déjà
# « Ret. » et « W.O. »). Tout statut absent de cette liste attend.
# `_FINAL_AET`/`_FINAL_PEN` sont refusés à part (`_espn_apres_prolongation`).
_ESPN_TERMINES = frozenset({"STATUS_FINAL", "STATUS_FULL_TIME", "STATUS_FINAL_OT",
                            "STATUS_FINAL_AET", "STATUS_FINAL_PEN"})


def _espn_candidat(ev: dict, home: str, away: str, sport: str | None = None,
                   match_time: str = "") -> tuple[int, int, tuple | None] | None:
    """(home_score, away_score, décompte) si UNE competition de l'événement est
    TERMINÉE et que ses deux compétiteurs s'apparient strictement aux deux noms
    du signal ; None sinon. Sans score chiffré (combat MMA, match de tennis),
    le drapeau `winner` donne 1-0 / 0-1 — un combat sans vainqueur déclaré
    (no contest, nul) ne règle pas. Le `décompte` est le compte réel des
    `linescores` quand ESPN les publie (jeux du tennis) : c'est LUI qui règle
    un total, jamais le drapeau. Une même competition rendue deux fois (même
    id, deux chemins ou deux tableaux) ne compte qu'une fois. Une competition
    datée loin du coup d'envoi du signal n'est pas son match
    (`_au_coup_d_envoi`)."""
    trouves = []
    vus_ids: set = set()
    for comp in _espn_competitions(ev):
        if not _au_coup_d_envoi(comp.get("date") or ev.get("date"), match_time, sport):
            continue
        statut = (comp.get("status") or {}).get("type") or {}
        if not (statut.get("completed") and statut.get("state") == "post"):
            continue
        if (statut.get("name") or "").upper() not in _ESPN_TERMINES:
            continue
        if _espn_apres_prolongation(statut, sport):
            continue
        paire = _espn_paire(comp, home, away)
        if not paire:
            continue
        if comp.get("id") in vus_ids:
            continue
        if comp.get("id"):
            vus_ids.add(comp["id"])
        a, b = paire
        decompte = _espn_decompte(a, b)
        try:
            trouves.append((int(a.get("score")), int(b.get("score")), decompte))
            continue
        except (TypeError, ValueError):
            pass
        if a.get("winner") is True and not b.get("winner"):
            trouves.append((1, 0, decompte))
        elif b.get("winner") is True and not a.get("winner"):
            trouves.append((0, 1, decompte))
    return trouves[0] if len(trouves) == 1 else None


def _espn_fenetre_entre(date_min: str, date_max: str) -> str | None:
    """Fenêtre `AAAAMMJJ-AAAAMMJJ` couvrant [date_min − 1 j, date_max + 1 j],
    lue jour par jour par `_espn_events`."""
    try:
        a = datetime.fromisoformat(date_min[:10]) - timedelta(days=1)
        b = datetime.fromisoformat(date_max[:10]) + timedelta(days=1)
    except (TypeError, ValueError):
        return None
    if b < a:
        a, b = b, a
    return f"{a:%Y%m%d}-{b:%Y%m%d}"


def fixtures_espn(sport: str, date_min: str, date_max: str) -> list | None:
    """Tous les événements ESPN (à venir, en cours, terminés) du sport sur la
    fenêtre — une requête par chemin ET PAR JOUR (`_espn_jour` : la plage de
    dates est refusée depuis le 2026-09-15). None si le sport n'a pas de
    chemin ESPN (aucune vérification possible), [] si ESPN n'a rien rendu."""
    chemins = _ESPN_PATHS.get((sport or "").lower())
    fenetre = _espn_fenetre_entre(date_min, date_max)
    if not chemins or not fenetre:
        return None
    out: list = []
    for path in chemins:
        out.extend(_espn_events(path, fenetre))
    return out


# Sports réglés sans ESPN, par une voie officielle propre : le périmètre les
# accepte sans interroger le scoreboard (run_engine._reglable) et un run ne
# paie pas leurs fixtures ESPN. Une seule liste, lue des deux côtés.
SPORTS_SANS_ESPN = frozenset({"baseball"})          # MLB statsapi, sans clé


def sports_reglables() -> frozenset:
    """Les sports pour lesquels au moins UNE voie de règlement existe :
    MLB statsapi (baseball) ou un chemin ESPN. Un sport absent d'ici — boxe —
    ne peut pas être réglé : le périmètre le refuse à l'émission
    (run_engine._reglable) et la politique de dépense ne paie plus ses cotes
    (core/scan_windows.SpendPolicy) — un crédit OddsAPI sur un match qu'on ne
    saura jamais régler est un crédit perdu deux fois. (api-sports, qui
    réglait ses propres fixtures, est retiré depuis le 2026-09-03.)"""
    return frozenset(_ESPN_PATHS) | {"baseball"}


def fixture_connue(match_name: str, events: list, min_sides: int = 1) -> bool:
    """Le match figure-t-il dans ces événements ESPN, quel que soit leur état ?
    C'est le test de COUVERTURE d'une ligue par nos outils, pas un règlement :
    par défaut UN nom apparié strictement (accents repliés) dans la fenêtre
    suffit. Mesuré le 2026-09-03 (scan de 19:43) : avec les deux noms exigés,
    « VfB Stuttgart vs 1. FC Köln » était refusé comme « ligue non couverte »
    parce qu'ESPN écrit « FC Cologne » — un faux négatif sur la Bundesliga.
    Le règlement ESPN, lui, exige toujours les deux noms (`_espn_paire`).
    `min_sides=2` redonne le test strict.

    Comparaison des noms SANS la règle des restes (2026-09-15) : le rejeu a
    montré qu'elle retirait ici −4 % des matchs foot que LiveScore réglait
    juste. Le comportement d'émission reste celui d'avant le correctif."""
    parts = _split(match_name)
    if not parts:
        return False
    home, away = parts
    for ev in events:
        for comp in _espn_competitions(ev):
            cotes = _espn_cotes(comp, home, away, restes=False)
            if cotes and cotes[0] >= max(1, min_sides):
                return True
    return False


def diagnostic_noms(match_name: str, events_espn: list | None,
                     lignes_livescore: list | None) -> dict:
    """Ce match se réglera-t-il PAR SON NOM ? Pur — aucune requête.

    Compte, dans des événements ESPN et une journée LiveScore DÉJÀ lus, les
    candidats appariés sur les DEUX camps (le contrat du règlement) et nomme
    ceux qui n'en reconnaissent qu'UN : c'est là que se voient un nom de
    sponsor (« CD Inca » / « Inca Aruba »), un ordre de mots, une autre langue
    (« Czech Republic » / « Czechia »). Règle opérateur du 2026-10-02 :
    toujours vérifier les noms entre sources — `scripts/ops.py noms` l'appelle
    sur les signaux actifs.

    Rend {"espn": n, "livescore": n, "proches": [libellés à un seul camp]} ;
    une source non lue (None) compte 0. Un et un seul candidat = réglable."""
    parts = _split(match_name)
    out = {"espn": 0, "livescore": 0, "proches": []}
    if not parts:
        return out
    home, away = parts
    vus: set = set()
    for ev in events_espn or []:
        for comp in _espn_competitions(ev):
            cotes = _espn_cotes(comp, home, away)
            if not cotes:
                continue
            ident = str(comp.get("id") or id(comp))
            if cotes[0] == 2 and ident not in vus:
                vus.add(ident)
                out["espn"] += 1
            elif cotes[0] == 1:
                noms = [(_espn_noms(c) or ["?"])[0] for c in cotes[1:]]
                out["proches"].append(f"espn : {noms[0]} vs {noms[1]}")
    vus_ls: set = set()
    for ev in lignes_livescore or []:
        dom, ext = _ls_camp(ev["home"], home), _ls_camp(ev["away"], away)
        libelle = (f"{' / '.join(n for n in ev['home'] if n)} vs "
                   f"{' / '.join(n for n in ev['away'] if n)}")
        if dom and ext:
            if (ev.get("id") or libelle) not in vus_ls:
                vus_ls.add(ev.get("id") or libelle)
                out["livescore"] += 1
        elif dom != ext:
            out["proches"].append(f"livescore : {libelle}")
    out["proches"] = sorted(set(out["proches"]))
    return out


# Type de saison ESPN (`event.season.type`) : 1 présaison, 2 saison
# régulière, 3 séries. Décision opérateur du 2026-09-30 : « NHL seulement
# saison régulière » (run_engine._nhl_hors_saison).
ESPN_PRESAISON = 1


def saison_espn(match_name: str, events: list) -> int | None:
    """Type de saison ESPN du match (voir ESPN_PRESAISON), None s'il n'est pas
    trouvé ou que le champ manque. Les DEUX noms appariés strictement
    (`_espn_paire`) : un seul nom pourrait prêter au match la saison d'un
    autre. Pur."""
    parts = _split(match_name)
    if not parts:
        return None
    home, away = parts
    for ev in events or []:
        for comp in _espn_competitions(ev):
            if _espn_paire(comp, home, away) is not None:
                try:
                    return int((ev.get("season") or {}).get("type"))
                except (TypeError, ValueError):
                    return None
    return None


def _espn_cle(ev: dict, home: str, away: str, path: str) -> str:
    for comp in _espn_competitions(ev):
        if comp.get("id") and _espn_paire(comp, home, away) is not None:
            return str(comp["id"])
    return str(ev.get("id") or f"{path}|{ev.get('date')}")


def result_from_espn(match_name: str, sport: str, match_date: str,
                     match_time: str = "") -> dict | None:
    """Score final via le scoreboard public ESPN — même contrat que les autres
    voies : les DEUX noms appariés strictement, candidat UNIQUE, statut
    terminé seulement, None sur panne. `match_time` : seul le candidat daté
    au coup d'envoi du signal compte (`_au_coup_d_envoi`)."""
    parts = _split(match_name)
    if not parts:
        return None
    home, away = parts
    chemins = _ESPN_PATHS.get((sport or "").lower())
    fenetre = _espn_fenetre(match_date)
    if not chemins or not fenetre:
        return None
    vus: dict[str, tuple[int, int, tuple | None]] = {}
    source = "espn"
    for path in chemins:
        for ev in _espn_events(path, fenetre):
            score = _espn_candidat(ev, home, away, sport, match_time)
            if score is not None:
                # Clé = id de la competition appariée quand elle en a un (tennis :
                # atp et wta rendent le même tournoi), sinon celui de l'événement.
                vus[_espn_cle(ev, home, away, path)] = score
                # Le résultat dit QUI l'a fourni : l'étage est commun, la
                # source ne l'est pas (retrait de la voie Euroleague, règle 13).
                source = "euroleague" if path == EUROLEAGUE_PATH else "espn"
    if len(vus) == 1:
        hs, as_, decompte = next(iter(vus.values()))
        log.info("SETTLE %s | %s | %d-%d%s (0 appel IA)", source, match_name, hs, as_,
                 f" | décompte {decompte[0]}-{decompte[1]}" if decompte else "")
        out = {"home_score": hs, "away_score": as_, "completed": True, "source": source}
        if decompte:
            # Total/handicap : c'est ce décompte qui compte, pas le drapeau —
            # voir SPORTS_SCORE_DRAPEAU et settlement._paire_comptable.
            out["decompte"] = decompte
        return out
    if len(vus) > 1:
        log.info("SETTLE SKIP | %s — %d événements ESPN correspondent, on ne devine pas",
                 match_name, len(vus))
    return None


# ── 2. LiveScore ──────────────────────────────────────────────────────
#
# POURQUOI cette voie existe (2026-09-05). ESPN est large mais pas universel :
# mesuré sur le 2026-09-04, `soccer/all` rend 115 événements quand LiveScore
# en rend 273 pour la même journée. Les 158 de différence sont exactement les
# lignes qui tombaient sur TheSportsDB — dernier étage, budget de 150/jour,
# saturé les 02, 03 et 04 septembre. Un exemple vérifié : Bali United 2-1 PSS
# Sleman (Indonésie), invisible d'ESPN, présent ici en `FT`.
#
# Une requête = TOUTE la journée d'un sport, donc cette voie SOULAGE le
# budget étroit au lieu d'en créer un second : elle s'intercale entre ESPN et
# TheSportsDB pour que le troisième étage ne serve plus qu'à la traîne.
#
# ⚠️ TEMPS RÉGLEMENTAIRE SEULEMENT. LiveScore publie aussi « AP » (après tirs
# au but), « AET » (après prolongation) et les minutes en direct. Sur ces
# deux statuts, `Tr1`/`Tr2` portent le score APRÈS prolongation (ou celui de
# la séance), jamais celui des 90 minutes, seul que nos marchés 1X2, totaux
# et handicaps mesurent : régler dessus écrirait un WIN/LOSS faux et
# DÉFINITIF. Ils ne règlent donc que sur `Tr1OR`/`Tr2OR` (« ordinary »),
# le score à 90 minutes, et restent refusés quand LiveScore ne le publie pas.
#
# MESURÉ le 2026-09-24 sur la journée du 23 : `OR` présent sur les 4 « AP »
# et le « AET » ; Kladno–Ostrava (AET) Tr 1-2, OR 1-1 ; Grorud–Moss (AP)
# Tr 1-1, OR 1-1, séance `Trp` 6-5. Avant ce jour, SEUL « FT » réglait :
# chaque match de coupe décidé en prolongation ou aux tirs au but restait
# `active` jusqu'à expirer, et chaque audit entre-temps sortait STÉRILE
# (Grorud–Moss, Fernando de la Mora–Libertad : 3 audits rouges).
_LS_URL = "https://prod-public-api.livescore.com/v1/api/app/date"
# Sport interne → segment d'URL LiveScore. Sondés le 2026-09-05 pour le
# 2026-09-04 : soccer 273 événements, tennis 79, hockey 31, cricket 16,
# basketball 8 ; baseball/volleyball/handball rendent HTTP 410.
# Le football SEUL est câblé : c'est là qu'est l'écart avec ESPN (115 contre
# 273) et c'est 411 des 473 lignes du ledger. Sur les autres sports ESPN
# passe d'abord et couvre déjà (NBA/WNBA, NHL, tableaux ATP/WTA), et le
# tennis rend des ATHLÈTES — une structure que cet adaptateur ne sait pas
# lire. Ajouter une ligne ici sans la mesurer serait une liste qu'on croit
# exhaustive (règle n°6).
#
# TENNIS ET HOCKEY câblés le 2026-11-10 (DÉCISION OPÉRATEUR, règle 11 :
# « inclus les autres ligues de tennis et de hockey »). ESPN ne règle que les
# tableaux ATP/WTA et la NHL ; tout le reste sortait « NON RÉGLABLE ».
# MESURÉ ce jour-là (journées LiveScore des 09, 10 et 11/11, appariement
# strict `_apparie` du dépôt) sur les 34 matchs écartés des quatre scans
# standard : tennis 27/27 (Challengers d'Orléans, Knoxville, Lima,
# Hersonissos), hockey 7/7 (6 AHL, 1 Hockeyallsvenskan). LiveScore liste les
# Challengers ATP, les WTA 125, l'AHL, la Swiss League, l'Allsvenskan, la
# Ligue Magnus, la Liiga, l'Extraliga biélorusse ; ni l'ITF ni la KHL — ces
# deux-là restent hors d'atteinte (l'ITF n'a de toute façon aucun prix sharp).
# Structures lues, voir `_ls_issue` : le tennis rend les SETS dans `Tr1`/`Tr2`
# et les JEUX set par set dans `Tr1S1`…`Tr2S5` ; le hockey rend le score FINAL
# (prolongation et tirs au but compris) dans `Tr1`/`Tr2`.
#
# BUDGET (règle 13) : `LIVESCORE_DAILY_BUDGET`, une requête par sport et par
# journée lue. CRITÈRE DE RETRAIT, à relever le 2026-12-10 sur les signaux
# tennis/hockey admis par cette voie (`RÉGLABLE VIA LIVESCORE` au log) :
# retirer le segment si moins de 80 % se règlent dans les 36 h, ou si un seul
# règlement est trouvé FAUX. Gardien : tests/test_livescore_tennis_hockey.py.
# REVUE DU 2026-12-10, faite le 2026-12-12 (« à relever le » n'était pas lu
# par `ops.py revues`) — LE SEGMENT RESTE. Ledger du 11-10 au 12-12, tennis
# hors tableaux ATP/WTA (Challengers, WTA 125) : 11 signaux (10 recommandés,
# 1 fantôme), 10 réglés, tous entre 4 et 7 h après l'heure affichée (91 % ≥
# 80 %) ; 1 clos sans score (signal 13283, King–Dean à San Salvador, match
# reporté). Exactitude : 3 règlements contrôlés contre la presse ou un
# tableau public (14027 Kartal–Minnen, 13379 Alcala Gurri–Villanueva, 14214
# Pigossi–Oz), 3 justes ; les 7 autres ne sont PAS contrôlés. Recommandés
# 6-4. Hockey hors NHL : AUCUN signal en un mois — cette moitié du segment
# n'a rien produit. Prochaine revue le 2027-03-10, même critère.
_LS_SPORTS = {"soccer": "soccer", "tennis": "tennis", "hockey": "hockey"}
# Statuts TERMINÉS retenus. « FT » règle sur `Tr1`/`Tr2` ; « AP »/« AET »
# seulement sur `Tr1OR`/`Tr2OR` — voir l'alerte ci-dessus.
_LS_FINISHED = frozenset({"ft"})
_LS_FINISHED_APRES_90 = frozenset({"ap", "aet"})
# Hockey : « FT », « OT » (après prolongation) et « AP » (après tirs au but)
# portent tous le score FINAL dans `Tr1`/`Tr2`, celui que mesure une moneyline
# à deux issues. MESURÉ le 2026-11-10 : Calgary–Philadelphia « OT » Tr 4-3
# (OR 3-3, OT 1-0) ; San Jose–NY Islanders « AP » Tr 3-2 (OR 2-2, séance 1-0).
_LS_FINISHED_HOCKEY = frozenset({"ft", "ot", "ap"})
# Tennis : « FT » SEUL. « Ret. » (abandon), « W.O. » (forfait) et « Canc. »
# publient `Tr` 0-0 et ne règlent RIEN : le sort d'un pari sur un match
# inachevé dépend du règlement du book, il n'y a pas de chemin « annulé » ici
# (INCIDENTS « Match abandonné »). La ligne reste à régler à la main.
_LS_FINISHED_TENNIS = frozenset({"ft"})
_LS_SETS_MAX = 5


def _ls_debut(esd) -> str:
    """`Esd` LiveScore (20261212000000) → ISO UTC ; "" si illisible. Pur."""
    brut = str(esd or "")
    if len(brut) != 14 or not brut.isdigit():
        return ""
    return (f"{brut[:4]}-{brut[4:6]}-{brut[6:8]}T"
            f"{brut[8:10]}:{brut[10:12]}:{brut[12:14]}+00:00")


def _livescore_du_jour(segment: str, jour: str) -> list:
    """Tous les matchs d'un sport pour une journée UTC, aplatis.

    Rend [] sur toute panne (convention du dépôt) : une source de scores
    muette fait attendre la ligne, elle ne casse jamais l'audit."""
    cle = (segment, jour)
    if cle not in _CACHE_LS:
        data = _get_json(f"{_LS_URL}/{segment}/{jour.replace('-', '')}/0",
                         _LS_BUCKET, LIVESCORE_DAILY_BUDGET, source="livescore")
        rows = []
        for stage in (data or {}).get("Stages") or []:
            ligue = f"{stage.get('Cnm') or ''} - {stage.get('Snm') or ''}".strip(" -")
            for ev in stage.get("Events") or []:
                rows.append({
                    # T1/T2 sont des LISTES (doubles au tennis) ; en football
                    # il y a une entrée par camp. On garde tous les noms :
                    # l'appariement essaie chacun.
                    "home": [t.get("Nm") or "" for t in (ev.get("T1") or [])],
                    "away": [t.get("Nm") or "" for t in (ev.get("T2") or [])],
                    "home_score": ev.get("Tr1"),
                    "away_score": ev.get("Tr2"),
                    # Score à 90 minutes (« ordinary ») : seul lisible sur un
                    # match allé en prolongation ou aux tirs au but.
                    "home_score_90": ev.get("Tr1OR"),
                    "away_score_90": ev.get("Tr2OR"),
                    "status": str(ev.get("Eps") or "").strip().lower(),
                    "id": str(ev.get("Eid") or ""),
                    "league": ligue,
                    # Tennis : jeux set par set, dans l'ordre T1/T2. Vide
                    # ailleurs (le football n'a pas ces champs).
                    "sets": [(ev.get(f"Tr1S{i}"), ev.get(f"Tr2S{i}"))
                             for i in range(1, _LS_SETS_MAX + 1)
                             if ev.get(f"Tr1S{i}") is not None
                             or ev.get(f"Tr2S{i}") is not None],
                    # Vainqueur déclaré par LiveScore (1 ou 2) : un contrôle
                    # de plus au tennis, jamais la source de l'issue.
                    "gagnant": ev.get("Ewt"),
                    # Coup d'envoi UTC (`Esd`, AAAAMMJJHHMMSS — l'URL demande
                    # le fuseau 0 ; mesuré le 2026-12-13 sur la NHL : un match
                    # de 19:00 à New York porte 20261212000000).
                    "debut": _ls_debut(ev.get("Esd")),
                })
        _CACHE_LS[cle] = rows
    return _CACHE_LS[cle]


def _ls_camp(noms: list, attendu: str) -> bool:
    """Un des noms de ce camp correspond-il strictement à celui du signal ?
    Exonymes compris (voir `_variantes`) : LiveScore écrit « FC Cologne »."""
    return any(n and _apparie(attendu, n) for n in noms)


def _ls_sens(segment: str, ev: dict, home: str, away: str) -> int:
    """L'événement est-il le match du signal ? +1 dans l'ordre du signal,
    −1 dans l'ordre INVERSE, 0 sinon. Les DEUX camps toujours.

    L'ordre inverse n'existe qu'au tennis : deux athlètes, pas de domicile,
    et chaque source les range à sa façon (même parade que `_espn_cotes`).
    Un sport d'équipe rangé à l'envers n'est pas reconnu — on ne devine pas
    qui reçoit. Au tennis un DOUBLE n'est jamais le match d'un signal de
    simple : sans cette garde, « A vs B » s'apparierait à « A/X vs B/Y », le
    double que les deux mêmes joueurs disputent le même jour."""
    if segment == "tennis" and (len(ev["home"]) != 1 or len(ev["away"]) != 1):
        return 0
    if _ls_camp(ev["home"], home) and _ls_camp(ev["away"], away):
        return 1
    if segment == "tennis" and _ls_camp(ev["home"], away) and _ls_camp(ev["away"], home):
        return -1
    return 0


def _ls_entiers(a, b) -> tuple[int, int] | None:
    try:
        return int(a), int(b)
    except (TypeError, ValueError):
        return None


def _ls_issue(segment: str, ev: dict) -> tuple[int, int, tuple | None] | None:
    """(score T1, score T2, décompte) d'un événement TERMINÉ, dans l'ordre
    LiveScore ; None si le match n'est pas terminé ou pas lisible — la ligne
    repassera. Pur.

    · football : « FT » sur `Tr`, « AP »/« AET » sur le score à 90 minutes ;
    · hockey : score final, prolongation et tirs au but compris ; une égalité
      n'est pas un résultat de moneyline, refusée ;
    · tennis : 1-0 / 0-1 au vainqueur par SETS (le drapeau de
      SPORTS_SCORE_DRAPEAU, comme ESPN) et, à part, le décompte des JEUX qui
      seul règle un total ou un handicap. Le décompte n'est rendu que si
      chaque set gagné a sa ligne de jeux ; sinon le vainqueur seul."""
    statut = ev["status"]
    if segment == "hockey":
        if statut not in _LS_FINISHED_HOCKEY:
            return None
        paire = _ls_entiers(ev["home_score"], ev["away_score"])
        if not paire or paire[0] == paire[1]:
            return None
        return (paire[0], paire[1], None)
    if segment == "tennis":
        if statut not in _LS_FINISHED_TENNIS:
            return None
        sets = _ls_entiers(ev["home_score"], ev["away_score"])
        if not sets or sets[0] == sets[1]:
            return None
        premier_gagne = sets[0] > sets[1]
        if ev.get("gagnant") in (1, 2) and (ev["gagnant"] == 1) != premier_gagne:
            return None                  # sets et vainqueur déclaré se contredisent
        jeux = [_ls_entiers(a, b) for a, b in ev.get("sets") or []]
        decompte = None
        if jeux and all(jeux) and len(jeux) == sets[0] + sets[1]:
            decompte = (sum(j[0] for j in jeux), sum(j[1] for j in jeux))
        return (1, 0, decompte) if premier_gagne else (0, 1, decompte)
    if statut in _LS_FINISHED:
        paire = _ls_entiers(ev["home_score"], ev["away_score"])
    elif statut in _LS_FINISHED_APRES_90:
        # Prolongation / tirs au but : le score à 90 minutes ou rien.
        paire = _ls_entiers(ev.get("home_score_90"), ev.get("away_score_90"))
    else:
        paire = None
    return (paire[0], paire[1], None) if paire else None


def livescore_connait(match_name: str, sport: str, match_date: str) -> bool:
    """Le match figure-t-il dans la journée LiveScore de son coup d'envoi ?

    MESURE du périmètre (2026-09-10), sans effet sur l'émission : le filtre
    d'entrée (run_engine._reglable) ne connaît qu'ESPN, posé le 09-03, alors
    que le règlement lit AUSSI LiveScore depuis le 09-05. Sur le scan de
    12:33 le 09-10, 9 des 10 matchs écartés « ligue non couverte » étaient
    dans LiveScore. Élargir le périmètre est une décision opérateur (règle
    11) : on compte d'abord, dans le bilan PÉRIMÈTRE de chaque scan.
    Même appariement strict que le règlement (les DEUX camps), n'importe quel
    statut. Une requête par journée et par processus (cache `_CACHE_LS`),
    sur le budget partagé `livescore_results`. False sur tout ce qui n'est
    pas mesurable (sport hors LiveScore, nom illisible, panne)."""
    parts = _split(match_name)
    segment = _LS_SPORTS.get((sport or "").lower())
    jour = str(match_date or "")[:10]
    if not parts or not segment or len(jour) != 10:
        return False
    home, away = parts
    return any(_ls_sens(segment, ev, home, away)
               for ev in _livescore_du_jour(segment, jour))


def result_from_livescore(match_name: str, sport: str, match_date: str,
                          match_time: str = "") -> dict | None:
    """Score final via l'API publique LiveScore. Même contrat que les autres
    voies : les DEUX noms appariés sur le MÊME événement, candidat UNIQUE,
    statut terminé seulement, None sur panne. `match_time` : seul l'événement
    daté au coup d'envoi du signal compte (`_au_coup_d_envoi`)."""
    parts = _split(match_name)
    segment = _LS_SPORTS.get((sport or "").lower())
    if not parts or not segment:
        return None
    home, away = parts
    vus: dict[str, tuple[int, int, tuple | None]] = {}
    for jour in _jours(match_date) or []:
        for ev in _livescore_du_jour(segment, jour):
            sens = _ls_sens(segment, ev, home, away)
            if not sens:
                continue
            if not _au_coup_d_envoi(ev.get("debut"), match_time, sport):
                continue
            issue = _ls_issue(segment, ev)
            if issue is None:
                # Match trouvé mais pas terminé, terminé sans score à 90
                # minutes publié, ou inachevé (abandon, forfait au tennis) :
                # on ne règle pas — la ligne repassera au prochain audit.
                log.info("SETTLE SKIP livescore | %s — statut %r, on n'ecrit pas",
                         match_name, ev["status"])
                continue
            hs, as_, decompte = issue
            if sens < 0:                 # tennis rangé à l'envers du signal
                hs, as_ = as_, hs
                decompte = (decompte[1], decompte[0]) if decompte else None
            vus[ev["id"] or f"{jour}|{ev['league']}"] = (hs, as_, decompte)
    if len(vus) == 1:
        hs, as_, decompte = next(iter(vus.values()))
        log.info("SETTLE livescore | %s | %d-%d%s (0 appel IA)", match_name, hs, as_,
                 f" | décompte {decompte[0]}-{decompte[1]}" if decompte else "")
        out = {"home_score": hs, "away_score": as_, "completed": True,
               "source": "livescore"}
        if decompte:
            # Total/handicap de tennis : ce décompte, jamais le drapeau —
            # voir SPORTS_SCORE_DRAPEAU et settlement._paire_comptable.
            out["decompte"] = decompte
        return out
    if len(vus) > 1:
        log.info("SETTLE SKIP | %s — %d evenements LiveScore correspondent, "
                 "on ne devine pas", match_name, len(vus))
        return None
    _journal_alias(match_name, home, away, segment, match_date)
    return None


def _journal_alias(match_name: str, home: str, away: str,
                   segment: str, match_date: str) -> None:
    """JOURNALISE un candidat d'alias. NE RÈGLE JAMAIS RIEN.

    Le cas qui a motivé cette sonde (2026-09-05) : le signal
    « Truong Tuoi Dong Nai FC vs The Cong - Viettel FC » ne se réglait pas,
    alors que LiveScore avait bien le match — sous « Binh Phuoc 0-2 Viettel »
    (Vietnam - V-League, `ft`). Le club porte son nom de sponsor. C'est un
    problème de NOM, pas de couverture, et il ne se voit que si quelque chose
    le NOMME : sans cette ligne de log, un « pas trouvé » couvre aussi bien
    une ligue absente qu'un club renommé, et on cherche au mauvais endroit.

    ⚠️ POURQUOI SEULEMENT UN LOG. Régler sur un seul camp apparié est
    précisément le piège qui a produit deux incidents de ce dépôt : « AD
    Pasto » → « Pastoreo » (2026-09-02) et l'U21 héritant de la couverture
    ESPN de son club senior (2026-09-04). Un WIN/LOSS faux au ledger est
    DÉFINITIF ; une ligne de log ne coûte rien et se relit. La promotion d'un
    candidat en alias reste une décision humaine.

    Coût réseau : ZÉRO. On relit le cache de journée déjà chargé par
    `result_from_livescore` ; aucune requête supplémentaire n'est émise.

    Un candidat UNIQUE seulement : deux prétendants, c'est du bruit, pas une
    piste — et c'est le même contrat de refus que partout ailleurs ici.
    """
    # Dédoublonné par `Eid` : les journées LiveScore SE CHEVAUCHENT autour de
    # minuit UTC — « New York City FC vs Nashville SC » (coup d'envoi 23:30)
    # a été vu le 2026-09-05 dans les listes du 09-04 ET du 09-05. Sans ce
    # dédoublonnage, un candidat unique se compte en double et la sonde reste
    # muette exactement sur les matchs tardifs.
    proches: dict[str, tuple] = {}
    for jour in _jours(match_date) or []:
        for ev in _CACHE_LS.get((segment, jour)) or []:
            cote_h = _ls_camp(ev["home"], home)
            cote_a = _ls_camp(ev["away"], away)
            if cote_h != cote_a:      # exactement UN camp reconnu
                manquant, vu = ((away, ev["away"]) if cote_h else (home, ev["home"]))
                proches[ev["id"] or f"{jour}|{ev['league']}"] = (ev, manquant, vu)
    if not proches:
        return                      # ligue absente : rien à nommer
    if len(proches) > 1:
        # On ne PROPOSE pas un alias ambigu, mais on dit POURQUOI on se tait :
        # un silence indistinct est exactement ce que cette sonde existe pour
        # supprimer. Le cas type est un club qui rejoue dans la fenêtre de
        # trois jours (« Viettel » deux fois), donc lisible d'un coup d'œil.
        log.info("ALIAS AMBIGU livescore | %s | %d evenements a un seul camp "
                 "reconnu (%s) — rien propose",
                 match_name, len(proches),
                 " ; ".join(f"{' / '.join(n for n in e['home'] if n)} vs "
                            f"{' / '.join(n for n in e['away'] if n)}"
                            for e, _, _ in list(proches.values())[:3]))
        return
    ev, manquant, vu = next(iter(proches.values()))
    log.info("ALIAS CANDIDAT livescore | %s | %r pourrait etre %r "
             "[%s, statut %s] — NON APPLIQUE, journalise seulement",
             match_name, manquant, " / ".join(n for n in vu if n),
             ev["league"], ev["status"])


# ── 2bis. 365scores — remplace la recherche web Ollama (2026-11-13) ───
#
# POURQUOI. L'étage de dernier recours du 2026-09-24 lisait un score dans le
# TITRE de pages rendues par l'API de recherche d'Ollama (palier gratuit,
# 20 req/j). Le 2026-11-13 à 08:30 UTC cette API a répondu HTTP 402 « Add
# usage credits to use web search » : le palier gratuit n'existe plus.
# DÉCISION OPÉRATEUR du même jour (règle 11) : « retirer ollama, le remplacer
# par solution gratuite ». L'étage web, sa clé `OLLAMA_SEARCH_KEY` et ses
# portes (recommandés ≥ 12 h, championnat seul) sont SUPPRIMÉS.
#
# CE QUI LE REMPLACE : l'API publique de 365scores (celle de son site, sans
# clé), une source STRUCTURÉE comme LiveScore — une journée entière de
# football par requête, un statut par match. Sondé le même jour : DuckDuckGo
# HTML rend un défi anti-robot (HTTP 202) depuis une IP de datacenter.
#
# MESURÉ le 2026-11-13 (journées des 07, 08, 11 et 12/11, appariement strict
# `_apparie`, les deux camps dans l'ordre) :
#   - 1 131 matchs « FT » de LiveScore retrouvés « Ended » ici : 1 129 scores
#     identiques, 2 différents (Montañeses–Los Cabos 2-1 ici, 2-0 chez
#     LiveScore ; et un FAUX appariement de noms voisins, « Kalamaria » /
#     « Kalamata », le vrai match étant rangé à l'envers ici) ;
#   - 17 matchs « AET » / « AP » de LiveScore : tous « After ET » / « After
#     Penalties » ici, JAMAIS « Ended » — et le score publié est alors celui
#     d'APRÈS prolongation (Fleetwood–Rochdale 1-2, 1-1 à 90 min) ;
#   - les 32 lignes de football du ledger restées sans issue depuis août :
#     22 trouvées « Ended », candidat unique (Everton Viña del Mar–U.
#     Católica, Kafr Qasim–Ironi Modiin, Trefelin–Cambrian United…), 10
#     absentes.
#
# GARDES, toutes en REFUS :
#   - football seulement (rien n'a été mesuré ailleurs — règle 6) ;
#   - statut « Ended » SEUL. « After ET », « After Penalties », « Awarded »
#     (tapis vert), « Final Result Only », « Postponed », « Suspended »,
#     « Abandoned » ne règlent rien : la ligne repassera, ou se tranche à la
#     main (INCIDENTS « Match abandonné ») ;
#   - les DEUX camps appariés dans l'ORDRE du signal (une affiche rangée à
#     l'envers n'est pas reconnue), candidat UNIQUE sur la fenêtre `_jours` ;
#   - APRÈS ESPN et LiveScore, jamais avant : il ne règle que ce qu'ils
#     n'ont pas, donc un désaccord entre sources ne peut pas changer une
#     issue qu'ils savent écrire.
#
# BUDGET CHIFFRÉ (règle 13) : `SCORES365_DAILY_BUDGET` = 200 requêtes/jour,
# une par journée lue et par run (cache `_CACHE_S365`).
# CRITÈRE DE RETRAIT DATÉ (règle 13) — revue le 2026-12-13, sur les lignes
# grepables « SETTLE 365scores | » des audits : l'étage SORT si une seule
# issue réglée par lui est contredite par une autre source ou un
# contre-audit, s'il n'a rien réglé du 2026-11-13 au 2026-12-13, ou si les
# runners GitHub ne le joignent pas (« score_sources[scores365_results] »
# en WARNING à chaque audit — NON MESURÉ à l'entrée : la sonde vient d'un
# Codespace). ⚠️ CGU : API non documentée, même zone grise que LiveScore ;
# les scores servent au règlement interne, jamais republiés.
# REVUE DU 2026-12-13, faite le 2026-12-13 — L'ÉTAGE RESTE. Lu dans les logs
# des 253 audits du 2026-11-13 au 2026-12-13 : 7 règlements « SETTLE
# 365scores | », tous du 13 au 15/11 (le rattrapage des lignes d'août),
# AUCUN depuis le 16/11 ; aucune issue contredite relevée ; les runners le
# joignent (40 audits sur 253 portent un délai dépassé, 16 %, pas « à chaque
# audit »). Aucun des trois critères de retrait n'est donc rempli, mais
# l'étage n'a rien réglé de neuf en quatre semaines : ESPN et LiveScore
# couvrent ce que le pipeline émet aujourd'hui.
# Prochaine revue le 2027-03-13, même critère compté depuis le 2026-12-13 :
# zéro règlement sur la période = l'étage sort.
# Gardien : tests/test_scores365.py.
_S365_URL = "https://webws.365scores.com/web/games/allscores/"
_S365_SPORTS = {"soccer": 1}
_S365_TERMINE = "ended"


def _s365_du_jour(sport_id: int, jour: str) -> list:
    """Tous les matchs d'un sport pour une journée UTC, aplatis ; [] sur
    toute panne ou budget atteint — la ligne attend, l'audit ne casse pas."""
    cle = f"{sport_id}|{jour}"
    if cle not in _CACHE_S365:
        try:
            date = datetime.strptime(jour, "%Y-%m-%d").strftime("%d/%m/%Y")
        except ValueError:
            return []
        requete = urllib.parse.urlencode({
            "appTypeId": 5, "langId": 1, "timezoneName": "UTC", "sports": sport_id,
            "startDate": date, "endDate": date, "showOdds": "false",
            "onlyMajorGames": "false"})
        data = _get_json(f"{_S365_URL}?{requete}", _S365_BUCKET, SCORES365_DAILY_BUDGET)
        rows = []
        for g in (data or {}).get("games") or []:
            dom, ext = g.get("homeCompetitor") or {}, g.get("awayCompetitor") or {}
            rows.append({"home": str(dom.get("name") or ""),
                         "away": str(ext.get("name") or ""),
                         "home_score": dom.get("score"),
                         "away_score": ext.get("score"),
                         "status": str(g.get("statusText") or "").strip().lower(),
                         "id": str(g.get("id") or "")})
        _CACHE_S365[cle] = rows
    return _CACHE_S365[cle]


def _s365_issue(ev: dict) -> tuple[int, int] | None:
    """(domicile, extérieur) d'un match « Ended », None sinon. 365scores
    publie les scores en flottants (1.0) et −1 quand il n'y en a pas. Pur."""
    if ev.get("status") != _S365_TERMINE:
        return None
    try:
        hs, as_ = float(ev["home_score"]), float(ev["away_score"])
    except (KeyError, TypeError, ValueError):
        return None
    if hs < 0 or as_ < 0 or hs != int(hs) or as_ != int(as_):
        return None
    return int(hs), int(as_)


def result_from_365scores(match_name: str, sport: str, match_date: str) -> dict | None:
    """Score final via l'API publique 365scores. Même contrat que les autres
    voies : les DEUX noms appariés sur le MÊME événement, candidat UNIQUE,
    temps réglementaire terminé seulement, None sur panne."""
    parts = _split(match_name)
    sport_id = _S365_SPORTS.get((sport or "").lower())
    if not parts or not sport_id:
        return None
    home, away = parts
    vus: dict[str, tuple[int, int]] = {}
    for jour in _jours(match_date) or []:
        for ev in _s365_du_jour(sport_id, jour):
            if not (ev["home"] and ev["away"] and _apparie(home, ev["home"])
                    and _apparie(away, ev["away"])):
                continue
            issue = _s365_issue(ev)
            if issue is None:
                log.info("SETTLE SKIP 365scores | %s — statut %r, on n'ecrit pas",
                         match_name, ev["status"])
                continue
            vus[ev["id"] or f"{jour}|{ev['home']}|{ev['away']}"] = issue
    if len(vus) == 1:
        hs, as_ = next(iter(vus.values()))
        log.info("SETTLE 365scores | %s | %d-%d (0 appel IA)", match_name, hs, as_)
        return {"home_score": hs, "away_score": as_, "completed": True,
                "source": "365scores"}
    if len(vus) > 1:
        log.info("SETTLE SKIP | %s — %d evenements 365scores correspondent, "
                 "on ne devine pas", match_name, len(vus))
    return None


# ── 3. TheSportsDB ────────────────────────────────────────────────────

def _tsdb_key() -> str:
    return os.environ.get("THESPORTSDB_API_KEY") or _TSDB_PUBLIC_KEY


def _tsdb_teams(name: str, sport_label: str) -> list[str]:
    """idTeam candidats pour un nom d'équipe, filtrés par sport.

    ⚠️ GÉNÉRATEUR DE CANDIDATS SEULEMENT. searchteams est flou (« AD Pasto »
    rend « Pastoreo ») : rien de ce qui sort d'ici ne règle quoi que ce soit,
    seul l'appariement des DEUX noms sur l'événement décide.
    """
    ck = f"{sport_label}|{name.lower()}"
    if ck not in _CACHE_TSDB_TEAMS:
        q = urllib.parse.quote(name)
        data = _get_json(f"{TSDB_BASE}/{_tsdb_key()}/searchteams.php?t={q}",
                         _TSDB_BUCKET, TSDB_DAILY_BUDGET)
        ids = []
        for t in (data or {}).get("teams") or []:
            if sport_label and (t.get("strSport") or "") != sport_label:
                continue
            if t.get("idTeam"):
                ids.append(str(t["idTeam"]))
        _CACHE_TSDB_TEAMS[ck] = ids[:_TSDB_TEAMS_PER_SIDE]
    return _CACHE_TSDB_TEAMS[ck]


def _tsdb_last_events(team_id: str) -> list:
    if team_id not in _CACHE_TSDB_EVENTS:
        data = _get_json(f"{TSDB_BASE}/{_tsdb_key()}/eventslast.php?id={team_id}",
                         _TSDB_BUCKET, TSDB_DAILY_BUDGET)
        _CACHE_TSDB_EVENTS[team_id] = (data or {}).get("results") or []
    return _CACHE_TSDB_EVENTS[team_id]


def _tsdb_event_ok(ev: dict, home: str, away: str, jours: list[str],
                   sport: str = "") -> bool:
    if ev.get("intHomeScore") is None or ev.get("intAwayScore") is None:
        return False
    statut = (ev.get("strStatus") or "").strip().lower()
    if statut not in _TSDB_FINISHED:
        return False                       # absent ou en direct : on attend
    if (sport or "").lower() == "soccer" and statut in _TSDB_APRES_PROLONGATION:
        return False
    if jours and (ev.get("dateEvent") or "") not in jours:
        return False
    nom_dom, nom_ext = ev.get("strHomeTeam") or "", ev.get("strAwayTeam") or ""
    # Un nom vide n'apparie rien.
    if not (nom_dom.strip() and nom_ext.strip()):
        return False
    return strict_team_match(home, nom_dom) and strict_team_match(away, nom_ext)


def result_from_thesportsdb(match_name: str, sport: str, match_date: str) -> dict | None:
    """Score final via TheSportsDB, résolu PAR ÉQUIPE (searchteams → eventslast).

    Sans date, l'appariement des deux noms reste exigé et le candidat unique
    aussi, mais la clé gratuite ne rend qu'UN résultat par équipe (voir
    l'en-tête du module) : une revanche récente passerait. Le règlement
    passe donc toujours une date.
    """
    parts = _split(match_name)
    if not parts:
        return None
    home, away = parts
    sport_label = _TSDB_SPORTS.get((sport or "").lower(), "")
    jours = _jours(match_date)

    vus: dict[str, dict] = {}
    for side_name in (home, away):
        for tid in _tsdb_teams(side_name, sport_label):
            for ev in _tsdb_last_events(tid):
                if not _tsdb_event_ok(ev, home, away, jours, sport):
                    continue
                vus[str(ev.get("idEvent") or f"{tid}|{ev.get('dateEvent')}")] = ev
        if vus:
            break          # l'équipe domicile a suffi — pas de requêtes en plus

    if len(vus) == 1:
        ev = next(iter(vus.values()))
        try:
            hs, as_ = int(ev["intHomeScore"]), int(ev["intAwayScore"])
        except (TypeError, ValueError):
            return None
        log.info("SETTLE thesportsdb | %s | %d-%d | %s (0 appel IA)",
                 match_name, hs, as_, ev.get("strLeague") or "?")
        return {"home_score": hs, "away_score": as_,
                "completed": True, "source": "thesportsdb"}
    if len(vus) > 1:
        log.info("SETTLE SKIP | %s — %d événements TheSportsDB correspondent, "
                 "on ne devine pas", match_name, len(vus))
    return None


# ── Chaîne ────────────────────────────────────────────────────────────

def tsdb_budget_restant() -> int:
    """Requêtes TheSportsDB encore disponibles aujourd'hui (compteur partagé).
    Sert à ce qui veut se retenir AVANT la saturation — la relance des expirés
    laisse la seconde moitié du budget au règlement des signaux frais."""
    return daily_quota.remaining(_TSDB_BUCKET, TSDB_DAILY_BUDGET)


def fetch_score(match_name: str, sport: str, match_date: str = "",
                tsdb_ok: bool = True, match_time: str = "") -> dict | None:
    """Score final par la chaîne déterministe (MLB statsapi, ESPN, LiveScore,
    365scores, TheSportsDB). Rend {"home_score", "away_score", "completed":
    True, "source"} ou None — et None veut dire « pas trouvé AUJOURD'HUI »,
    jamais un état terminal : la ligne repassera.

    `match_time` (coup d'envoi ISO du signal) date le match chez MLB
    statsapi, ESPN et LiveScore (`_au_coup_d_envoi`) ; sans lui, le jour
    `match_date` en tient lieu.

    `tsdb_ok=False` coupe le DERNIER étage, TheSportsDB, dont le budget est
    journalier et étroit (150). MLB statsapi, ESPN et LiveScore, eux, restent
    essayés jusqu'au bout : ils sont larges (ESPN mesuré à 22/200 le
    2026-09-04 ; LiveScore rend une journée entière par requête).

    POURQUOI : TheSportsDB était réessayé à CHAQUE audit pendant les 36 h de
    `EXPIRE_AFTER_H`, donc ~6 fois par signal. Une poignée de lignes que
    personne ne peut régler (Kakkonen, Vtora Liga, U20 NSW…) suffisait à
    saturer les 150 requêtes : 150/150 dès 10:38 le 2026-09-03, d'où deux
    `AUDIT STÉRILE — 0 réglé sur 15 éligibles` qui, eux, bloquaient le
    règlement de matchs parfaitement réglables. Une source qui n'a pas le
    score d'un match 12 h après le coup d'envoi ne l'aura pas au 6e essai ;
    l'appelant décide (core/audit_engine._tsdb_encore_utile).

    365scores (2026-11-13) remplace la recherche web Ollama, devenue
    payante : source structurée, une journée par requête, placée APRÈS
    LiveScore et avant TheSportsDB pour la même raison que lui.

    SANS DATE, RIEN N'EST CHERCHÉ (2026-12-13) : ESPN lisait alors les trois
    derniers jours et TheSportsDB le dernier résultat de l'équipe — une
    revanche récente des deux mêmes équipes réglait le vieux pari. Aucun
    appelant n'en passe plus (settlement : coup d'envoi ou scan ; relance :
    coup d'envoi relu, sinon la ligne n'est pas cherchée)."""
    if not match_date:
        log.info("SETTLE SKIP | %s — sans date de match, rien n'est cherché", match_name)
        return None
    if (sport or "").lower() == "baseball":
        r = result_from_mlb(match_name, match_date, match_time)
        if r:
            # statsapi connaît le match : il fait foi, réglé ou pas.
            return r if r.get("completed") else None
    r = result_from_espn(match_name, sport, match_date, match_time)
    if r:
        return r
    # LiveScore AVANT TheSportsDB : une requête y couvre toute la journée d'un
    # sport, donc ce qu'elle règle est autant de budget étroit épargné au
    # dernier étage — c'est la raison d'être de sa position ici.
    r = result_from_livescore(match_name, sport, match_date, match_time)
    if r:
        return r
    r = result_from_365scores(match_name, sport, match_date)
    if r:
        return r
    if tsdb_ok:
        r = result_from_thesportsdb(match_name, sport, match_date)
        if r:
            return r
    else:
        log.info("score_sources[tsdb_results]: repli non tenté pour %s "
                 "(fenêtre de repli dépassée) — budget préservé", match_name)
    return None
