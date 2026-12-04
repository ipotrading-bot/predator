"""
core/wiz_sources.py — Wiz : les FAITS d'un match, lus chez des sources gratuites.

Rend à `core/wiz_engine.py` un dictionnaire de faits normalisés ; ne juge
rien, n'écrit rien en base (hors compteurs `daily_quota`), ne lève jamais.
Football seulement (`constants.WIZ_SPORTS`).

    fait        source                         requêtes
    forme,      ESPN, scoreboard « soccer/all » 1 par jour de match et par run
    bilan         (`form`, `records` de chaque camp — pas de fiche par match)
    absents,    365scores, fiche du match       1 liste par jour + 1 par match
    votes         (`lineups.members`, `promotedPredictions`)
    absents     LiveScore, composition          1 liste par jour + 1 par match
      (recoupement : un absent ne pèse que vu par les DEUX)
    modele      Bzzoiro Sports Data (BSD)       1 par jour de match et par run
                  clé `BSD_API_KEY` en base ; sans clé, Wiz tourne sans

Mesuré le 2026-12-04 sur 5 matchs réels (5/5 trouvés chez ESPN, 365scores et
LiveScore). Écartés ce jour-là : TheSportsDB gratuit (1 match par équipe),
Oddspedia (refuse les robots, non contourné), ClubElo (injoignable).

TROIS GARDES :
  1. LE MATCH. Les DEUX camps appariés dans l'ordre du pari, avec la règle
     de noms du règlement (`score_sources._apparie`, alias et exonymes
     compris), candidat UNIQUE dans la liste du jour (les jours voisins ne
     sont lus que s'il n'y est pas) ; quand la source date le match, à moins
     de `_ECART_MAX_H` du coup d'envoi du pari. Deux candidats ou un camp
     douteux → rien, on ne devine pas.
  2. LES BUDGETS. Compteurs `wiz_*` PROPRES (`constants.WIZ_BUDGETS`) : Wiz
     lit les mêmes sites que le règlement et ne doit jamais lui prendre une
     requête. Il passe par la porte HTTP du règlement (`_get_json`) avec SES
     compartiments ; les fonctions du règlement qui comptent sur les siens
     (ses lectures « du jour », ses `result_from_*`, `fixtures_espn`…)
     sont interdites ici. Gardien : tests/test_wiz_sources.py.
  3. LA RETENUE. Des compteurs séparés n'isolent pas un bannissement d'IP :
     une source qui ne répond pas UNE fois est coupée pour le reste du run.

⚠️ CGU : 365scores et LiveScore sont des API non documentées (même zone
grise que le règlement) ; les faits servent à un avis interne. Les faits
BRUTS (noms des absents, décompte des votes) vont dans la colonne
`wiz_avis.faits`, que la clé publique ne peut pas lire (sql/migrate_v10_27) :
seuls les libellés chiffrés (« Absents titulaires 2 · adverse 0 ») sont
visibles sur le dashboard. BSD : licence 4.0 du 2026-10-01, usage et analyses dérivées
autorisés, aucune garantie de disponibilité.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from core import constants as C
from core import daily_quota
from core.score_sources import (ESPN_BASE, _LS_URL, _S365_URL, _apparie, _espn_paire, _fold,
                                _get_json, _jours)

log = logging.getLogger("PREDATOR.wiz_sources")

LU, INTROUVABLE, MUETTE, SANS_CLE = "lu", "introuvable", "muette", "sans_cle"
# Match TROUVÉ, mais la source ne publie pas ce qu'on lui demande (LiveScore :
# bloc d'absents `IS`, réservé aux grands championnats — voir
# `absents_livescore`). Distinct
# d'« introuvable » : le 2026-12-04 trois matchs que le règlement trouvait
# sortaient « introuvable » ici, et rien ne disait qu'il suffisait d'attendre.
PAS_PUBLIE = "pas_publie"

_S365_FICHE = "https://webws.365scores.com/web/game/"
_LS_COMPO = "https://prod-public-api.livescore.com/v1/api/app/lineups/soccer"
BSD_BASE = "https://sports.bzzoiro.com/api/v2"
BSD_SECRET = "BSD_API_KEY"
BSD_PAGES_MAX = 3                  # 200 pronostics par page : 600 pour une journée, large
_TIMEOUT = 20
_ECART_MAX_H = 12                    # entre l'heure du pari et celle de la source
_S365_FOOT = 1
_S365_ABSENT = 3                     # `lineups.members[].status` : 3 = Missing (5 = Doubtful, pas compté)
_S365_APPARITIONS = re.compile(r"\((\d+)\s*/\s*(\d+)\)")
_MOT = re.compile(r"[a-z0-9]+")

# État d'UN run : listes du jour déjà lues, sources coupées.
_CACHE: dict = {}
_COUPEES: set = set()
_ECHEANCE: list = [None]           # instant `time.monotonic()` après lequel plus rien ne part


def reset(budget_s: float | None = None) -> None:
    """Oublie les listes lues et les coupures (début de run, tests). Avec
    `budget_s`, plus AUCUNE requête ne part passé ce délai : le run ne peut
    dépasser son budget que de la requête en cours (relecture du 2026-12-04 :
    le budget n'était vérifié qu'entre deux matchs, et un match aux sources
    lentes pouvait en coûter presque autant à lui seul)."""
    _CACHE.clear()
    _COUPEES.clear()
    _ECHEANCE[0] = None if budget_s is None else time.monotonic() + float(budget_s)


def hors_delai() -> bool:
    return _ECHEANCE[0] is not None and time.monotonic() >= _ECHEANCE[0]


def coupees() -> set:
    return set(_COUPEES)


# ── la porte ──────────────────────────────────────────────────────────────

def _lire(source: str, url: str, voie: str | None = None) -> dict | None:
    """Une lecture JSON au compte de Wiz. `source` nomme le compartiment
    (`wiz_<source>`) ; `voie` est le nom que `core.net` connaît (« espn »,
    « livescore ») quand la source en a un. None sur panne, budget atteint ou
    source déjà coupée — et la première panne coupe la source pour le run."""
    if source in _COUPEES or hors_delai():
        return None
    compartiment = f"wiz_{source}"
    data = _get_json(url, compartiment, C.WIZ_BUDGETS[compartiment], voie)
    if not isinstance(data, dict):
        _COUPEES.add(source)
        log.warning("WIZ SOURCE COUPÉE | %s — plus aucune requête ce run", source)
        return None
    return data


def _jour_compact(jour: str) -> str:
    return jour.replace("-", "")


def _heure(texte) -> datetime | None:
    """Une date ISO de source (« 2026-12-05T20:00Z ») → UTC ; None si illisible."""
    try:
        d = datetime.fromisoformat(str(texte).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _meme_heure(heure_pari, heure_source) -> bool:
    """La source date-t-elle le match près du coup d'envoi du pari ? Une des
    deux heures illisible ne refuse rien : les noms tranchent seuls."""
    a, b = _heure(heure_pari), _heure(heure_source)
    if a is None or b is None:
        return True
    return abs((a - b).total_seconds()) <= _ECART_MAX_H * 3600


def _nomme(attendu: str, noms) -> bool:
    """Un des libellés de la source désigne-t-il l'équipe du pari ? Un libellé
    vide n'apparie rien (`strict_team_match` le lirait comme un joker)."""
    return any(n and _apparie(attendu, str(n)) for n in (noms or []))


def _chercher(jours: list, liste_du_jour, candidats_de, quoi: str, match: str):
    """(état, candidat) : lit le jour du match, puis ses voisins SEULEMENT s'il
    n'y est pas (une source range un coup d'envoi tardif à sa façon) — une
    liste par requête, donc on s'arrête au premier jour qui porte le match.
    Deux candidats le même jour → `introuvable`, on ne devine pas."""
    for jour in jours:
        lignes = liste_du_jour(jour)
        if lignes is None:
            return MUETTE, None
        trouves = candidats_de(lignes)
        if len(trouves) == 1:
            return LU, next(iter(trouves.values()))
        if trouves:
            log.info("WIZ %s | %s — %d candidats, on ne devine pas", quoi, match, len(trouves))
            return INTROUVABLE, None
    return INTROUVABLE, None


# ── ESPN : forme et bilan, depuis le scoreboard ───────────────────────────

def _espn_liste(jour: str) -> list | None:
    """Les matchs de football d'UN jour (⛔ jamais de plage `dates=A-B`,
    règle dure n°15). None si la source est muette."""
    cle = ("espn", jour)
    if cle not in _CACHE:
        data = _lire("espn", f"{ESPN_BASE}/soccer/all/scoreboard?dates={_jour_compact(jour)}&limit=1000",
                     "espn")
        if data is None:
            return None
        _CACHE[cle] = list(data.get("events") or [])
    return _CACHE[cle]


def forme_espn(home: str, away: str, heure: str, jours: list) -> tuple[str, dict]:
    """(état, {"forme": {...}, "bilan": {...}}) — la série « WDLWW » et le
    bilan « 8-2-3 » de chaque camp tels qu'ESPN les publie."""
    def candidats(evenements):
        return {str(comp.get("id") or ev.get("id")): paire
                for ev in evenements for comp in ev.get("competitions") or []
                if (paire := _espn_paire(comp, home, away))
                and _meme_heure(heure, comp.get("date") or ev.get("date"))}

    etat, paire = _chercher(jours, _espn_liste, candidats, "ESPN", f"{home} vs {away}")
    if not paire:
        return etat, {}
    dom, ext = paire
    faits: dict = {}
    if dom.get("form") and ext.get("form"):
        faits["forme"] = {"dom": str(dom["form"]), "ext": str(ext["form"]), "source": "espn"}
    bilans = [next((str(r.get("summary")) for r in (c.get("records") or []) if r.get("summary")), "")
              for c in (dom, ext)]
    if all(bilans):
        faits["bilan"] = {"dom": bilans[0], "ext": bilans[1], "source": "espn"}
    return LU, faits


# ── 365scores : absents et votes, depuis la fiche du match ────────────────

def _s365_liste(jour: str) -> list | None:
    cle = ("s365", jour)
    if cle not in _CACHE:
        try:
            date = datetime.strptime(jour, "%Y-%m-%d").strftime("%d/%m/%Y")
        except ValueError:
            return []
        requete = urllib.parse.urlencode({
            "appTypeId": 5, "langId": 1, "timezoneName": "UTC", "sports": _S365_FOOT,
            "startDate": date, "endDate": date, "showOdds": "false", "onlyMajorGames": "false"})
        data = _lire("s365", f"{_S365_URL}?{requete}")
        if data is None:
            return None
        _CACHE[cle] = list(data.get("games") or [])
    return _CACHE[cle]


def _s365_noms(camp: dict) -> list:
    return [camp.get("name"), camp.get("shortName"), camp.get("longName")]


def titulaire_365(membre: dict) -> bool:
    """« Titulaire habituel » : a joué au moins WIZ_TITULAIRE_PART des matchs
    de son équipe (« Appearances (10/11) »), ou porte une mention que
    365scores juge significative (« 1st goalkeeper », « Assists Leader »). Pur."""
    for stat in membre.get("seasonStats") or []:
        if stat.get("isSignificant"):
            return True
        m = _S365_APPARITIONS.search(str(stat.get("text") or "")) if stat.get("type") == 5 else None
        if m and int(m.group(2)) > 0 and int(m.group(1)) / int(m.group(2)) >= C.WIZ_TITULAIRE_PART:
            return True
    return False


def absents_365(fiche: dict) -> dict | None:
    """{"dom": [...], "ext": [...]} depuis la fiche d'un match ; chaque absent
    = {nom, titulaire, motif}. None si la fiche ne porte pas de composition
    pour les DEUX camps (rien n'a été lu : ce n'est pas « zéro absent »). Pur."""
    noms = {m.get("id"): str(m.get("name") or m.get("shortName") or "")
            for m in fiche.get("members") or []}
    sortie = {}
    for cle, cote in (("dom", "homeCompetitor"), ("ext", "awayCompetitor")):
        composition = (fiche.get(cote) or {}).get("lineups")
        if not isinstance(composition, dict) or not composition.get("members"):
            return None
        sortie[cle] = [
            {"nom": noms.get(m.get("id")) or "?", "titulaire": titulaire_365(m),
             "motif": str((m.get("injury") or {}).get("reason")
                          or (m.get("suspension") or {}).get("name") or "")}
            for m in composition["members"] if m.get("status") == _S365_ABSENT]
    return sortie


def votes_365(fiche: dict) -> dict | None:
    """Le vote « Who will win? » : {dom, nul, ext} en % et `n` votes. Pur."""
    pronostics = ((fiche.get("promotedPredictions") or {}).get("predictions")) or []
    for p in pronostics:
        options = {o.get("num"): (o.get("vote") or {}).get("percentage") for o in p.get("options") or []}
        if p.get("type") == 1 and all(isinstance(options.get(k), (int, float)) for k in (1, 2, 3)):
            return {"dom": options[1], "nul": options[2], "ext": options[3],
                    "n": int(p.get("totalVotes") or 0), "source": "365scores"}
    return None


def fiche_365(home: str, away: str, heure: str, jours: list) -> tuple[str, dict]:
    """(état, {"absents": {...}, "votes": {...}})."""
    def candidats(matchs):
        return {str(g["id"]): g["id"] for g in matchs
                if g.get("id")
                and _nomme(home, _s365_noms(g.get("homeCompetitor") or {}))
                and _nomme(away, _s365_noms(g.get("awayCompetitor") or {}))
                and _meme_heure(heure, g.get("startTime"))}

    etat, identifiant = _chercher(jours, _s365_liste, candidats, "365scores", f"{home} vs {away}")
    if not identifiant:
        return etat, {}
    requete = urllib.parse.urlencode({"appTypeId": 5, "langId": 1, "timezoneName": "UTC",
                                      "gameId": identifiant})
    data = _lire("s365", f"{_S365_FICHE}?{requete}")
    if data is None:
        return MUETTE, {}
    fiche = data.get("game") or {}
    faits: dict = {}
    absents = absents_365(fiche)
    if absents is not None:
        faits["absents"] = absents
    votes = votes_365(fiche)
    if votes:
        faits["votes"] = votes
    return LU, faits


# ── LiveScore : la seconde liste d'absents ────────────────────────────────

def _ls_liste(jour: str) -> list | None:
    cle = ("livescore", jour)
    if cle not in _CACHE:
        data = _lire("livescore", f"{_LS_URL}/soccer/{_jour_compact(jour)}/0", "livescore")
        if data is None:
            return None
        _CACHE[cle] = [ev for stage in data.get("Stages") or [] for ev in stage.get("Events") or []]
    return _CACHE[cle]


def absents_livescore(composition: dict) -> dict | None:
    """{"dom": [noms] | None, "ext": [noms] | None} depuis une composition
    LiveScore (bloc `IS` de chaque camp, `Tnb` 1 = domicile). Un camp SANS
    bloc vaut None — « pas dit », jamais « zéro absent ». None en tout si
    aucun des deux camps n'a de bloc, ou s'il manque un camp. Pur.

    MESURÉ le 2026-12-04, 34 fiches lues :
      · le bloc n'existe que dans les GRANDS championnats (Premier League,
        Championship, LaLiga, Serie A, Bundesliga, Ligue 1, Eredivisie), et
        il y est publié des heures avant le match ;
      · ailleurs il n'arrive JAMAIS, composition sortie ou match en cours
        (Süper Lig : Galatasaray à T-11 min, 22 joueurs listés, pas de
        bloc ; Tchéquie, Pologne, Roumanie, Norvège, Arabie saoudite de
        même). L'hypothèse « il vient avec la composition » était fausse ;
      · dans un grand championnat, un camp sans absent n'a PAS de bloc
        (Telstar–Groningen : Telstar sans bloc et 0 absent chez 365scores,
        Groningen 3). `recouper` tranche ce cas avec la liste de 365scores.
    Lu comme une liste vide, un bloc absent « recoupait » zéro absent,
    donnait un jaune, et le jaune était figé."""
    camps = {t.get("Tnb"): t for t in composition.get("Lu") or [] if isinstance(t, dict)}
    if any(n not in camps for n in (1, 2)) or not any(isinstance(camps[n].get("IS"), list) for n in (1, 2)):
        return None
    return {cle: ([f"{j.get('Fn') or ''} {j.get('Ln') or ''}".strip() for j in camps[n]["IS"]]
                  if isinstance(camps[n].get("IS"), list) else None)
            for cle, n in (("dom", 1), ("ext", 2))}


def composition_livescore(home: str, away: str, jours: list) -> tuple[str, dict | None]:
    def candidats(matchs):
        return {str(ev["Eid"]): str(ev["Eid"]) for ev in matchs
                if ev.get("Eid")
                and _nomme(home, [t.get("Nm") for t in ev.get("T1") or []])
                and _nomme(away, [t.get("Nm") for t in ev.get("T2") or []])}

    etat, identifiant = _chercher(jours, _ls_liste, candidats, "LiveScore", f"{home} vs {away}")
    if not identifiant:
        return etat, None
    data = _lire("livescore", f"{_LS_COMPO}/{identifiant}", "livescore")
    if data is None:
        return MUETTE, None
    absents = absents_livescore(data)
    return (LU, absents) if absents is not None else (PAS_PUBLIE, None)


def meme_joueur(nom_a: str, nom_b: str) -> bool:
    """Deux écritures du même joueur. Pur.
      · l'une tient en UN mot (« Kane », « Vinicius ») : ce mot figure dans
        l'autre ;
      · sinon les mêmes mots dans un autre ordre (« Kim Min-jae » /
        « Min-jae Kim »), ou la même INITIALE de prénom et le nom de famille
        du plus court (son dernier mot) présent dans le plus long, hors
        prénom — « Oliver Batista Meier » / « O. Meier », et le double nom
        espagnol « Álex Calatrava » / « Álex Calatrava Torrado » (vu sur
        Alavés–Espanyol le 2026-12-04 : exiger le même DERNIER mot perdait
        ce joueur).
    Le nom de famille seul ne suffit pas entre deux noms complets : il
    confondait Bernardo Silva et Thiago Silva, et « un mot de l'un dans
    l'autre » confondait Pedro Neto et João Pedro (relecture du 2026-12-04).
    Un doute = pas recoupé, donc pas de poids."""
    a, b = _MOT.findall(_fold(nom_a)), _MOT.findall(_fold(nom_b))
    if not a or not b:
        return False
    if len(a) == 1 or len(b) == 1:
        court, long_ = (a, b) if len(a) == 1 else (b, a)
        return len(court[0]) >= 3 and court[0] in long_
    if sorted(a) == sorted(b):
        return True
    court, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return a[0][0] == b[0][0] and len(court[-1]) >= 3 and court[-1] in long_[1:]


def recouper(absents: dict, seconde: dict | None) -> dict:
    """Marque chaque absent de 365scores `recoupe` s'il figure aussi dans la
    liste LiveScore du même camp ; `recoupe` (global) dit si les absents du
    match sont CONFIRMÉS par la seconde source. Pur.

    Un camp sans liste LiveScore (None) ne bloque pas si 365scores n'y
    signale PERSONNE : il n'y a rien à confirmer, et le compte de ce camp
    est zéro quelle que soit la seconde liste (on ne compte que les joueurs
    vus des deux côtés). Si 365scores y signale quelqu'un, rien n'est
    confirmé pour ce match. Sans aucune liste LiveScore : rien non plus."""
    seconde = seconde or {}
    listes = {cle: seconde.get(cle) for cle in ("dom", "ext")}
    confirme = any(isinstance(liste, list) for liste in listes.values()) and all(
        isinstance(listes[cle], list) or not (absents.get(cle) or []) for cle in ("dom", "ext"))
    sortie = {"recoupe": confirme}
    for cle in ("dom", "ext"):
        autres = listes[cle] or []
        sortie[cle] = [{**a, "recoupe": any(meme_joueur(a.get("nom") or "", n) for n in autres)}
                       for a in absents.get(cle) or []]
    return sortie


# ── BSD : le pronostic d'un modèle tiers ──────────────────────────────────

def _bsd_cle() -> str:
    try:
        from core.secret_store import get_secret
        return (get_secret(BSD_SECRET) or "").strip()
    except Exception as e:                                        # noqa: BLE001
        log.debug("wiz: secret_store indisponible (%s)", e)
        return ""


def _bsd_lire(url: str, cle: str) -> dict | list | None:
    """GET JSON authentifié, au compte `wiz_bsd`. `_get_json` ne sait pas
    porter un en-tête d'autorisation : c'est la SEULE lecture de Wiz qui ne
    passe pas par lui. None sur toute panne, jamais d'exception."""
    if "bsd" in _COUPEES or hors_delai():
        return None
    if daily_quota.spent("wiz_bsd") >= C.WIZ_BUDGETS["wiz_bsd"]:
        log.warning("wiz_sources[wiz_bsd]: budget journalier atteint — requête sautée")
        _COUPEES.add("bsd")
        return None
    try:
        req = urllib.request.Request(url, headers={"Authorization": f"Token {cle}",
                                                   "User-Agent": "PREDATOR/1.0"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            corps = resp.read()
        daily_quota.add("wiz_bsd", 1)
        return json.loads(corps.decode("utf-8", errors="replace"))
    except Exception as e:                                        # noqa: BLE001
        daily_quota.add("wiz_bsd", 1)
        _COUPEES.add("bsd")
        log.warning("WIZ SOURCE COUPÉE | bsd — %s", e)
        return None


def _bsd_liste(jour: str, cle: str) -> list | None:
    """Les pronostics d'une journée (UTC). MESURÉ le 2026-12-04, premier
    appel réel : `date_to` est EXCLU (jour → lendemain = la journée), la
    page plafonne à 200 quel que soit `limit`, et la suite est donnée par un
    lien `next` (`offset`). Un samedi en porte 177 : sans suivre `next`, un
    jour plus chargé aurait perdu ses derniers matchs, rendus « introuvables ».
    Une page qui manque = None (source muette), jamais une liste partielle."""
    cache = ("bsd", jour)
    if cache not in _CACHE:
        try:
            lendemain = (datetime.strptime(jour, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        except ValueError:
            return []
        requete = urllib.parse.urlencode({"date_from": jour, "date_to": lendemain, "limit": 200})
        url, lignes = f"{BSD_BASE}/predictions/?{requete}", []
        for _ in range(BSD_PAGES_MAX):
            data = _bsd_lire(url, cle)
            if data is None:
                return None
            page = data.get("results") if isinstance(data, dict) else data
            lignes.extend(x for x in (page or []) if isinstance(x, dict))
            url = data.get("next") if isinstance(data, dict) else None
            # On ne suit qu'un lien qui reste chez BSD : la clé part dans l'en-tête.
            if not (isinstance(url, str) and url.startswith(f"{BSD_BASE}/")):
                break
        else:
            log.warning("WIZ BSD | %s : plus de %d pages, journée lue en partie", jour, BSD_PAGES_MAX)
        _CACHE[cache] = lignes
    return _CACHE[cache]


def _bsd_nom(equipe) -> str:
    if isinstance(equipe, dict):
        return str(equipe.get("name") or equipe.get("short_name") or "")
    return str(equipe or "")


def _part(x) -> float | None:
    """Une probabilité BSD (0 à 100, contrat figé de la source) → 0..1."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v / 100.0 if 0.0 <= v <= 100.0 else None


def _nombre(x) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def modele_bsd(pronostic: dict) -> dict | None:
    """Un pronostic BSD → le fait `modele` du moteur : probabilités 1X2 (0..1),
    buts attendus des deux camps, confiance du modèle. None s'il ne porte ni
    1X2 complet ni buts attendus. Pur."""
    marches = pronostic.get("markets") or {}
    issue, buts = marches.get("match_result") or {}, marches.get("expected_goals") or {}
    p_dom, p_nul, p_ext = (_part(issue.get(k)) for k in ("prob_home", "prob_draw", "prob_away"))
    buts_dom, buts_ext = _nombre(buts.get("home")), _nombre(buts.get("away"))
    if (p_dom is None or p_ext is None) and (buts_dom is None or buts_ext is None):
        return None
    return {"source": "bsd", "p_dom": p_dom, "p_nul": p_nul, "p_ext": p_ext,
            "buts_dom": buts_dom, "buts_ext": buts_ext,
            "plus_2_5": _part((marches.get("over_under") or {}).get("prob_over_25")),
            "confiance": _nombre((pronostic.get("model") or {}).get("confidence"))}


def pronostic_bsd(home: str, away: str, jours: list) -> tuple[str, dict | None]:
    cle = _bsd_cle()
    if not cle:
        return SANS_CLE, None
    def candidats(lignes):
        return {str((p.get("event") or {}).get("id") or p.get("id")): p for p in lignes
                if _nomme(home, [_bsd_nom((p.get("event") or {}).get("home_team"))])
                and _nomme(away, [_bsd_nom((p.get("event") or {}).get("away_team"))])}

    etat, pronostic = _chercher(jours, lambda jour: _bsd_liste(jour, cle), candidats,
                                "BSD", f"{home} vs {away}")
    modele = modele_bsd(pronostic) if pronostic else None
    if etat == MUETTE:
        return MUETTE, None
    return (LU, modele) if modele else (INTROUVABLE, None)


# ── l'assemblage ──────────────────────────────────────────────────────────

def faits_du_match(sport: str, home: str, away: str, heure: str) -> tuple[dict, dict]:
    """(faits, états des sources) pour un match. Chaque source est
    indépendante des autres : l'une muette n'empêche pas les suivantes. Les
    états valent `lu`, `introuvable` (la source répond, pas ce match),
    `muette` (panne, budget, coupée) ou `sans_cle`."""
    if (sport or "").lower() not in C.WIZ_SPORTS:
        return {}, {}
    jours = _jours(str(heure or "")[:10])
    faits: dict = {}
    etats: dict = {}
    try:
        etats["espn"], lus = forme_espn(home, away, heure, jours)
        faits.update(lus)
        etats["365scores"], lus = fiche_365(home, away, heure, jours)
        absents = lus.pop("absents", None)
        faits.update(lus)
        if absents is not None:
            etats["livescore"], seconde = composition_livescore(home, away, jours)
            faits["absents"] = recouper(absents, seconde)
            if seconde is not None and not faits["absents"]["recoupe"]:
                etats["livescore"] = PAS_PUBLIE          # un camp sans bloc, où 365scores signale quelqu'un
        etats["bsd"], modele = pronostic_bsd(home, away, jours)
        if modele:
            faits["modele"] = modele
    except Exception as e:                                        # noqa: BLE001
        log.warning("WIZ FAITS | %s vs %s — %s : faits partiels gardés", home, away, e)
    return faits, etats
