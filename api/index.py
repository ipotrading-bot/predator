"""
api/index.py — dashboard PREDATOR (Flask, déployé sur Vercel, LECTURE SEULE).

Pages   : /            signaux actifs encore jouables
          /ledger      bilan CLV (hors menus)
          /audit       distribution d'alpha par sport (hors menus)
          /performance WIN/LOSS/PUSH (ai_learning_ledger)
          /wiz         avis indépendant de Wiz (lecture de wiz_avis)
          /system      calculateur de paris système
API     : /api/signals /api/health
Écriture: /api/scan       met une demande de scan dans meta (cooldown 120 s)
          /api/audit/run  déclenche audit.yml — JETON D'ADMIN REQUIS

Le numéro de version vit dans DASHBOARD_VERSION (une seule définition,
injectée dans les templates et rendue par /api/health). Cet en-tête portait
« v8.8 » et une liste de routes amputée de trois pages — il n'était mis à
jour par personne, ce qui est le sort de tout numéro recopié à la main.
Les modules de core/ portent leurs propres versions, indépendantes.
"""
import hmac
import json
import logging
import os
import re
import time
from datetime import datetime, timezone as _tz

import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_from_directory

# Le dashboard ne lit de la couche d'apprentissage que les seuils posés
# (`meta.threshold_*`, /ledger et /audit) et deux fonctions pures
# (`seuil_affiche`, `dans_bande_cote`). Aucune route ne lit le résumé du
# cycle ni le classement des sports.
from core.perf_view import (ALL_MONTHS as _ALL_MONTHS,
                            avec_date_du_match as _avec_date_du_match,
                            depuis_label as _depuis_label,
                            cumul_months as _cumul_months,
                            filter_rows as _perf_filter_rows,
                            league_breakdown as _league_breakdown,
                            market_breakdown as _market_breakdown,
                            mois_de as _mois_de,
                            month_label as _month_label,
                            monthly_summary as _monthly_summary,
                            phantom_rows as _phantom_rows,
                            pick_month as _pick_month,
                            recommended_rows as _recommended_rows,
                            resolution_rate as _resolution_rate,
                            rows_of_month as _rows_of_month,
                            shown_months as _perf_shown_months,
                            sport_breakdown as _sport_breakdown,
                            une_du_mois as _une_du_mois)
from core.constants import TAX_RATE as _TAX_RATE
from core import wiz_view as _wiz_view
from core.match_reel import meme_match_reel as _meme_match_reel
from core.db import get_db as _get_db_client
from core.stats_utils import p_breakeven, wilson_ci
from scripts.ci_scan_mode import CRON_MODES as _CRON_MODES

log = logging.getLogger("PREDATOR.api")

load_dotenv()

_template_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates")
_static_dir   = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app = Flask(__name__, template_folder=_template_dir, static_folder=_static_dir, static_url_path="/static")

# Version du dashboard — UNE seule définition, injectée dans les templates
# ({{ version }}) et rendue par /api/health. Elle était écrite en dur à sept
# endroits : « 8.8 » dans le health-check, et v8.5/v8.6/v8.8/v9.4/v10.0/v1.0
# dans les six pieds de page. Un numéro de version qui ment fait chercher un
# bug dans le mauvais déploiement.
# 10.5 (2026-08-26) : barre de navigation mobile refondue (icones 26px,
# pastille active), /performance allegee, Wiz supprime. Le numero sert
# aussi de cache-busting au CSS (`?v=`) : sans bump, un telephone qui a
# deja predator.css en cache ne verrait AUCUN changement de style.
# 10.7 (2026-09-09) : la page /bank et la bankroll mensuelle, construites
# le jour meme, sont RETIREES sur decision operateur ; trois entrees de nav.
# 10.8 (2026-12-04) : Wiz REFAIT sur decision operateur — pastille de couleur
# par pari sur l'accueil, page /wiz, quatre entrees de nav (Accueil, Sys,
# Wiz, Perf). Bump obligatoire : la pastille reutilise `.sig-book`, la page
# ses propres styles, et le menu change sur les cinq gabarits.
# 10.13 (2026-12-13) : relecture du 12-12 — fiche de pari par type de marché,
# hauteur de la fiche sur mobile (CSS), /ledger et /audit sans tables recopiées.
# 10.14 (2026-12-13) : handicap nul affiché « 0.0 » (plus « -0.0 »), tailles de
# /system par rôles `--fs-*`, colonnes lues réduites à celles affichées.
DASHBOARD_VERSION = "10.14"


# Instants de tir des scans pour le compte à rebours « prochain scan » du
# dashboard, DÉRIVÉS de scripts/ci_scan_mode.py::CRON_MODES — la seule table
# cron → mode du dépôt (règle n°6 : le template annonçait « toutes les 30 min »
# alors que le tick horaire l'est depuis le 2026-07-23). Rappel : c'est
# l'heure PLANIFIÉE ; le scheduler GitHub sous-livre et le chien de garde
# Cloudflare rattrape derrière (INCIDENTS.md).
def _scan_cron_specs() -> list:
    """[{"m": minute, "h": [heures] | None}] — None = toutes les heures.
    Ne supporte que les deux formes présentes dans scan.yml (« M H1,H2 * * * »
    et « M * * * * ») : un cron plus exotique lève ici, donc dès l'import du
    module en test, jamais en silence sur le dashboard."""
    specs = []
    for cron in _CRON_MODES:
        minute, hour, dom, month, dow = cron.split()
        if (dom, month, dow) != ("*", "*", "*"):
            raise ValueError(f"cron non supporté par le compte à rebours : {cron!r}")
        specs.append({"m": int(minute),
                      "h": None if hour == "*" else sorted(int(h) for h in hour.split(","))})
    return specs


_SCAN_CRONS = _scan_cron_specs()


@app.context_processor
def _inject_version():
    """`{{ version }}` dans TOUS les templates.

    Les six pieds de page portaient six versions différentes — v8.5, v8.6,
    v8.8, v9.4, v10.0, v1.0 — parce que chacune était en dur et n'était mise
    à jour que quand on touchait à cette page-là. Un numéro de version qui
    varie selon l'onglet ne sert plus à identifier un déploiement.
    """
    return {"version": DASHBOARD_VERSION}


# Duree de cache des assets statiques. Courte VOLONTAIREMENT : ce depot n'a
# pas d'etape de build, donc pas d'empreinte dans les noms de fichiers — un
# cache long garderait un CSS perime sans moyen de l'invalider. Dix minutes
# suffisent a couvrir une session de consultation (le CSS + 6 icones PWA
# etaient re-telecharges a CHAQUE page, sur mobile en 4G) tout en faisant
# apparaitre un deploiement en moins d'un quart d'heure.
_STATIC_MAX_AGE = 600

# Durée de cache au CDN (`s-maxage`, lu par Vercel seul, jamais par le
# navigateur). Longue SANS risque de périmé : le cache du CDN Vercel est
# propre à chaque déploiement, un déploiement neuf repart de zéro. Sans
# elle, le CDN suivait `max-age` : toutes les dix minutes chaque icône et
# chaque feuille de style réveillait la fonction Python (2026-11-28).
_CDN_MAX_AGE = 31536000

# Servis hors de /static/ mais tout aussi figés : `/manifest.json` et
# `/favicon.ico` sont liés par chaque gabarit. Ils partaient en
# `no-store`, donc deux invocations de la fonction par navigation, pour deux
# fichiers qui ne changent qu'au déploiement.
_CHEMINS_FIGES = ("/manifest.json", "/favicon.ico")

# Pages SANS donnée : le gabarit ne reçoit que `version`. Servies par le CDN,
# elles s'ouvrent même quand la fonction dort ; le navigateur revalide à
# chaque visite (`max-age=0`), il ne garde donc jamais une version périmée.
_PAGES_SANS_DONNEE = ("/system",)


def _politique_de_cache(chemin: str) -> dict:
    """Les en-têtes de cache d'une réponse, d'après son chemin. Pur.

    Trois familles, et une seule règle : rien de ce qui porte une DONNÉE
    n'est mis en cache, nulle part.
      · fichiers figés (/static/, manifest, favicon) : dix minutes dans le
        navigateur, jusqu'au prochain déploiement au CDN ;
      · pages sans donnée (/system) : CDN, revalidation à chaque visite ;
      · tout le reste (signaux, bilans, API) : `no-store`. Un signal périmé
        affiché comme actif est un faux pari."""
    if chemin.startswith("/static/") or chemin in _CHEMINS_FIGES:
        return {"Cache-Control":
                f"public, max-age={_STATIC_MAX_AGE}, s-maxage={_CDN_MAX_AGE}"}
    if chemin in _PAGES_SANS_DONNEE:
        return {"Cache-Control":
                f"public, max-age=0, s-maxage={_CDN_MAX_AGE}, must-revalidate"}
    return {"Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache", "Expires": "0"}


# En-têtes de sécurité posés sur TOUTE réponse : pas de type deviné par le
# navigateur, aucune page encadrable par un site tiers (le bouton Scanner est
# public), pas d'URL complète envoyée aux sites liés. Pas de CSP : les
# gabarits ont des scripts en ligne et chargent Google Fonts.
_EN_TETES_DE_SECURITE = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


@app.after_request
def no_cache(response):
    """Pas de cache sur les PAGES de données, cache sur ce qui est figé ;
    en-têtes de sécurité partout (`_EN_TETES_DE_SECURITE`).

    Le no-store s'appliquait indistinctement : les donnees doivent en effet
    etre fraiches a chaque chargement (un signal perime affiche comme actif
    est un faux pari), mais l'appliquer aussi a /static faisait
    re-telecharger predator.css et les icones a chaque navigation — couteux
    sur mobile et sans le moindre benefice de fraicheur. La règle vit dans
    `_politique_de_cache`. Une erreur (404, 500) n'est jamais mise en cache.
    """
    chemin = request.path if response.status_code < 400 else ""
    response.headers.update(_politique_de_cache(chemin))
    response.headers.update(_EN_TETES_DE_SECURITE)
    return response


def _db():
    """Client Supabase du dashboard — clé de LECTURE, toujours.

    Le dashboard n'écrit plus rien depuis C3 (2026-08-27) : `/api/scan`, sa
    seule écriture, passe par `demander_scan()`, fonction Postgres `security
    definer` appelable avec la clé anon (sql/migrate_v10_9_scan_request_rpc.sql).

    C'est ce qui permet de RETIRER `SUPABASE_SERVICE_KEY` du déploiement
    Vercel : tant qu'elle y était, une faille de la fonction publique donnait
    les pleins pouvoirs sur `signals`, `ai_learning_ledger`, `meta` et
    `app_secrets`. Rend None si rien n'est configuré, pour que les routes se
    dégradent proprement au lieu de lever — et le JOURNALISE : sans cette
    ligne, des variables perdues au déploiement donnaient des pages vides
    sans aucune trace (seul /api/health le disait)."""
    sb = _get_db_client(write=False)
    if sb is None:
        log.warning("base non configurée (SUPABASE_URL / SUPABASE_KEY) : page sans données")
    return sb


# ── Aucune MISE ne sort du dashboard (décision opérateur 2026-09-09) ──
# Le moteur n'en écrit plus, mais des lignes ÉMISES AVANT ce jour portent
# encore « Mise conseillée X% de bankroll (Kelly fractionnaire). » dans leur
# `advice`, et la fiche affiche `advice` tel quel. Une colonne `stake_xof`
# morte (bankroll mensuelle, construite puis retirée le même jour) traîne de
# la même façon dans le JSON servi. Les deux sont retirés ICI, au point de
# lecture : la base garde ses lignes intactes (règle 9), rien n'en sort.
# `(?:[^.]|\.(?=\d))*\.` = « jusqu'au premier point qui n'est PAS une
# virgule décimale » — sinon « Mise conseillée 0.56% … » se coupait après
# le « 0 » et laissait « .56% de bankroll » à l'écran. Trois formes ont
# existé : la phrase entière, la clause « …, soit X% et Y% de bankroll. »
# des DNB synthétiques, et un pourcentage de capital isolé.
_FIN = r"(?:[^.]|\.(?=\d))*\."
_PHRASE_DE_MISE = re.compile(
    r"\s*(?:Mise conseillée|Mise\s*:)" + _FIN
    + r"|,?\s*soit\s" + _FIN
    + r"|\s*[\d.,]+\s*%\s*(?:de\s+|du\s+)?(?:bankroll|capital)" + _FIN,
    re.I)
# `kelly_pct` reste CALCULÉ et PERSISTÉ — il refuse un signal qu'on ne
# miserait pas et pondère le ROI du ledger (`core.constants.roi_net_of_tax`)
# — mais plus rien ne l'affiche : il n'a plus rien à faire dans le JSON
# envoyé au navigateur. `stake_xof` est la colonne morte de la bankroll
# mensuelle, construite puis retirée le même jour.
_CHAMPS_MUETS = ("stake_xof", "kelly_pct")


def _sans_mise(rows: list) -> list:
    """Retire toute proposition de mise des lignes servies au dashboard."""
    for r in rows:
        for champ in _CHAMPS_MUETS:
            r.pop(champ, None)
        a = r.get("advice")
        if isinstance(a, str) and a:
            propre = _PHRASE_DE_MISE.sub("", a)
            propre = re.sub(r"\s+([.,])", r"\1", propre).strip(" ,;")
            if propre and not propre.endswith((".", "!", "?")):
                propre += "."
            r["advice"] = propre or None
    return rows


def _get_meta(sb, key: str) -> dict | None:
    """La valeur JSON de `meta.<key>` (clé primaire : une ligne au plus), ou
    None. Une panne ou une valeur illisible est JOURNALISÉE : sans log, un
    bandeau « dernier scan » disparu ne disait pas pourquoi."""
    try:
        res = sb.table("meta").select("value").eq("key", key).limit(1).execute()
        if res.data:
            return json.loads(res.data[0]["value"])
    except Exception as e:
        log.warning("meta.%s illisible : %s", key, str(e)[:120])
    return None


def _seuils_poses(sb, page: str) -> dict:
    """{sport: seuil} des clés `meta.threshold_<sport>` posées, pour /ledger et
    /audit. Une valeur vide ou illisible saute SA ligne (journalisée) au lieu
    de vider la page ; une panne de lecture rend {} (journalisée)."""
    seuils: dict = {}
    try:
        res = sb.table("meta").select("key,value").like("key", "threshold_%").execute()
    except Exception as e:
        log.warning("%s : seuils illisibles (%s)", page, str(e)[:120])
        return seuils
    for row in (res.data or []):
        try:
            seuils[row["key"].replace("threshold_", "", 1)] = float(row["value"])
        except (TypeError, ValueError, KeyError, AttributeError):
            log.warning("%s : seuil illisible ignoré (%s)", page, row.get("key"))
    return seuils


# ── Dashboard ────────────────────────────────────────────────────────

# Handicap nul écrit « -0.0 » (str(-0.0)) côté extérieur jusqu'au 2026-12-13,
# « 0.0 » depuis : 75 lignes anciennes portent encore le signe. AFFICHAGE
# seul — la base, les clés de dédup et l'empreinte Telegram gardent la forme
# écrite. Un « -0.0 » isolé, jamais « -0.05 » ni « -10.0 ».
_ZERO_NEGATIF = re.compile(r"(?<![\w.])-0\.0(?![\d.])")


def _ligne_affichee(texte):
    """« Équipe -0.0 » → « Équipe 0.0 », « SOC PS -0.0 » → « SOC PS 0.0 ».
    Tout le reste est rendu tel quel (None compris). Filtre Jinja `ligne`."""
    return _ZERO_NEGATIF.sub("0.0", texte) if isinstance(texte, str) else texte


app.add_template_filter(_ligne_affichee, "ligne")

# Colonnes de `signals` que l'accueil affiche ou dont il a besoin (dédup,
# regroupement par match, pastille Wiz, badge ⚠, fiche de pari). Un
# `select("*")` rapatriait aussi les colonnes de clôture, d'ouverture et de
# mise, recopiées ensuite dans le script de la page.
_COLONNES_ACCUEIL = ("id,match_id,match,sport,league,match_time,market,market_key,"
                     "selection_name,risk_flag,edge_pct,xbet_odd,pinnacle_price,"
                     "soft_book,advice,sharp_sources,consensus_score,scanned_at")


def _parse_match_time(s: str):
    """Parse match_time to UTC-aware datetime regardless of format (T vs space, Z vs +00:00)."""
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s[:len(fmt)], fmt).replace(tzinfo=_tz.utc)
        except Exception:
            pass
    return None


def _is_playable(s: dict, now) -> bool:
    """Ce signal est-il encore pariable ? (coup d'envoi pas encore passé)

    RÈGLE UNIQUE, volontairement partagée. Elle était réimplémentée à
    l'identique en trois endroits — dashboard(), la page Wiz (supprimée le
    2026-08-26) et le JS de /system — pendant que /api/signals, lui, ne
    l'appliquait PAS : au
    2026-08-22 il renvoyait 37 signaux actifs dont 23 dont le match avait
    commencé, certains depuis huit heures. Les deux consommateurs connus
    refiltraient côté client ; le troisième aurait hérité du bug.

    Un signal SANS match_time reste jouable : on ne peut pas prouver qu'il a
    commencé, et l'écarter reviendrait à masquer un pari valide.

    Ces lignes ne sont pas des déchets : la purge les garde volontairement
    48 h pour que core/audit_engine.py ait le temps de les régler
    (run_engine._purge_old_signals). Elles n'ont simplement rien à faire
    dans une liste de paris à poser.
    """
    mt = _parse_match_time(s.get("match_time") or "")
    return not s.get("match_time") or mt is None or mt > now


# Rang d'un sport absent de `_SPORT_ORDER` : en fin de liste, jamais masqué.
# Même valeur que le repli du JS de templates/index.html.
_SPORT_ORDER_REPLI = 99


def _rang_sport(sport: str) -> tuple:
    """Clé de tri d'un sport : son rang dans `_SPORT_ORDER`, puis son nom."""
    return (_SPORT_ORDER.get(sport or "", _SPORT_ORDER_REPLI), sport or "")


def _cle_tri_accueil(s: dict) -> tuple:
    """Ordre de l'accueil sans JS : sport (`_SPORT_ORDER`, l'ordre que le JS
    réapplique au chargement), puis edge décroissant."""
    return (_rang_sport(s.get("sport")), -(s.get("edge_pct") or 0))


# Même barème que le data-quality du template : 0 = meilleur.
_QUALITY_RANK = {"HIGH_VALUE": 0, "VALUE": 1}


def _group_key(s: dict) -> tuple:
    """Clé EXACTE de regroupement d'un signal vers sa carte-match : sport, nom
    normalisé, jour. Le chemin court ; `_group_by_match` rattrape ensuite les
    libellés qui diffèrent d'une source à l'autre."""
    return (s.get("sport") or "",
            (s.get("match") or "").lower().strip(),
            (s.get("match_time") or "")[:10])


def _group_by_match(signals: list) -> list:
    """Regrouper les signaux déjà triés en cartes-match.

    Un match génère jusqu'à 3 signaux (h2h + totals + spreads) ; affichés à
    plat, ils se lisent comme des doublons puisque la liste n'affiche que le
    nom du match. Chaque groupe garde l'index plat de ses signaux : le JS
    indexe dans SIGNALS via openModal(idx), cet index doit rester valide.

    LE MATCH RÉEL, PAS LE LIBELLÉ (2026-10-02). On ne se fie ni au match_id
    (deux sources, deux ids) ni au nom exact : « Xinran Sun vs Cristina
    Bucsa » (odds-api.io, 03:00) et « Sun Xinran vs Cristina Bucsa »
    (OddsAPI, 07:30) faisaient deux cartes et « 5 matchs » pour 4. Après la
    clé exacte, la carte se cherche par `core.match_reel.meme_match_reel` —
    la fonction de la garde d'émission, sans son raccourci par match_id.

    Quand les jambes n'annoncent pas la même heure, la carte montre la PLUS
    TÔT (un pari se pose avant le premier coup d'envoi possible) et garde
    toutes les heures dans `match_times` : le gabarit le signale.
    """
    groups: dict = {}
    for idx, s in enumerate(signals):
        cle = _group_key(s)
        g = groups.get(cle)
        if g is None:
            g = next((x for x in groups.values()
                      if _meme_match_reel(x["legs"][0]["sig"], s, par_identifiant=False)), None)
        if g is None:
            g = {
                "match":        s.get("match") or "",
                "league":       s.get("league") or "",
                "sport":        s.get("sport") or "soccer",
                "match_time":   s.get("match_time") or "",
                "match_times":  [],
                "legs":         [],
                "best_edge":    0.0,
                "best_quality": 3,
                "best_flag":    s.get("risk_flag") or "LOW_VALUE",
            }
            groups[cle] = g
        g["legs"].append({"idx": idx, "sig": s})
        mt = s.get("match_time") or ""
        if mt and mt not in g["match_times"]:
            g["match_times"] = sorted(g["match_times"] + [mt])
            g["match_time"] = g["match_times"][0]
        g["best_edge"] = max(g["best_edge"], s.get("edge_pct") or 0.0)
        rank = _QUALITY_RANK.get(s.get("risk_flag"), 2)
        if rank < g["best_quality"]:
            # La couleur de bordure et le badge de la carte suivent sa
            # meilleure jambe — les signaux sont déjà triés par edge DESC dans
            # un rang donné, donc à rang égal la première jambe vue gagne.
            g["best_quality"] = rank
            g["best_flag"] = s.get("risk_flag") or "LOW_VALUE"
    return list(groups.values())


@app.route("/")
def dashboard():
    signals   = []
    last_scan = None
    try:
        sb = _db()
        if sb:
            # `is_shadow = false` : les FANTÔMES (golden hour / T-2h, mesurés
            # mais jamais recommandés — run_engine._shadow_partition) ne sont
            # pas des paris à poser. Jusqu'au 2026-09-03 rien ne les
            # distinguait en base et la page les affichait comme les autres,
            # alors que Telegram les taisait : l'opérateur pariait dessus.
            # sql/migrate_v10_12_signals_shadow.sql.
            res = (sb.table("signals").select(_COLONNES_ACCUEIL).eq("status", "active")
                   .eq("is_shadow", False)
                   .order("created_at", desc=True).limit(200).execute())
            raw = res.data or []

            # Deduplicate: keep NEWEST signal per (match_id, market_key).
            # Signals are already ordered created_at DESC so first-seen = freshest.
            seen: dict = {}
            for s in raw:
                mid  = s.get("match_id") or s.get("match", "")
                mkey = s.get("market_key") or s.get("market", "")
                key  = (mid, mkey)
                if key not in seen:
                    seen[key] = s

            _now = datetime.now(_tz.utc)
            # Aucun match déjà commencé sur le dashboard (demande opérateur
            # 2026-07-22) : l'ancienne fenêtre de grâce de 2h après le coup
            # d'envoi gardait des signaux non jouables qui noyaient les
            # signaux encore pariables. Un signal sans match_time reste
            # affiché — on ne peut pas prouver qu'il a commencé. Aucun filtre
            # sur `risk_flag` : l'ancien admettait les quatre drapeaux, il ne
            # filtrait rien (retiré le 2026-12-13).
            filtered = [s for s in seen.values() if _is_playable(s, _now)]
            signals = sorted(filtered, key=_cle_tri_accueil)
            # Handicap nul « -0.0 » des lignes anciennes : la carte ET la fiche
            # (script de la page) lisent ces deux champs.
            for s in signals:
                for champ in ("selection_name", "market"):
                    s[champ] = _ligne_affichee(s.get(champ))

            # (Supprimé 2026-07-22) Le fallback « moins de 3 signaux actifs →
            # compléter avec les matchs récemment settlés » remplissait le
            # dashboard de matchs déjà joués. Le filtre ci-dessus n'accepte
            # plus rien après le coup d'envoi : ces lignes étaient de toute
            # façon masquées côté client. L'historique est sur /performance.

            _sans_mise(signals)

            # Bande 1,50-1,75 (décision opérateur du 2026-09-27) : marquée
            # pour que l'opérateur la reconnaisse, définition importée.
            from core.learning_layer import dans_bande_cote
            for s in signals:
                s["bande_cote"] = dans_bande_cote(s.get("xbet_odd"))

            # Parse sharp_sources JSON string → dict, consensus_score → int
            for s in signals:
                ss = s.get("sharp_sources")
                if isinstance(ss, str):
                    try:
                        s["sharp_sources"] = json.loads(ss)
                    except Exception:
                        s["sharp_sources"] = {}
                elif ss is None:
                    s["sharp_sources"] = {}
                cs = s.get("consensus_score")
                try:
                    s["consensus_score"] = int(cs) if cs is not None else None
                except (TypeError, ValueError):
                    # A single malformed value here (e.g. a non-integer string)
                    # used to propagate to the outer try/except and blank the
                    # ENTIRE dashboard's signal list, not just this row.
                    s["consensus_score"] = None
            last_scan = _get_meta(sb, "last_scan")
            # Wiz : la couleur de l'avis indépendant, en dernier et isolée
            # (ne lève jamais). Rien d'autre n'est attaché au pari.
            _poser_wiz(sb, signals)
    except Exception as e:
        log.error("Dashboard: %s", e)

    # Badge ⚠ : la même règle que Telegram et le digest (règle n°6) — sur les
    # totaux, Bet365 sort au meilleur prix (décision du 2026-10-23), pas
    # « faute de 1xbet ».
    from core.execution_books import avertissement_hors_reference
    for s in signals:
        s["hors_ref"] = avertissement_hors_reference(s.get("soft_book"), s.get("market_key"))
    groups = _group_by_match(signals)

    from core.constants import EXECUTION_BOOK, SOFT_SLATE_TTL_H
    # `execution_book` = book de référence, pour les seuls libellés sans
    # ligne sous la main ; chaque signal porte SON book (`soft_book`,
    # sql/migrate_v10_13) et la fiche l'affiche par ligne (2026-09-08).
    # `soft_ttl_h` : au-delà de cet âge, la carte marque la cote comme à
    # revérifier — même TTL que le slate du REPRICE, jamais recopié.
    return render_template("index.html", signals=signals, groups=groups,
                           last_scan=last_scan,
                           scan_crons=_SCAN_CRONS,
                           sport_emoji=_SPORT_EMOJI,
                           sport_label_short=_SPORT_LABEL_SHORT,
                           sport_order=_SPORT_ORDER,
                           soft_ttl_h=SOFT_SLATE_TTL_H,
                           execution_book=EXECUTION_BOOK)


# ── Ledger ───────────────────────────────────────────────────────────

# Clés = valeurs de core.odds_api.SPORT_KEYS (le `sport` écrit dans signals),
# PAS les sport_keys OddsAPI. Un sport absent d'ici s'affiche en 🎯 générique
# sur TOUTES les pages — c'est ce qui est arrivé à `aussierules` et
# `rugbyleague` entre leur mise en production et le 2026-08-22 : deux sports
# actifs, un emoji de repli, personne ne le voit passer.
# tests/test_dashboard_sports.py vérifie que tout sport actif est couvert.
# Les sports RETIRÉS (esports, tabletennis, volleyball, handball) restent
# listés : les lignes historiques du ledger doivent continuer à s'afficher.
_SPORT_EMOJI = {
    "soccer": "⚽", "basketball": "🏀", "tennis": "🎾", "hockey": "🏒",
    "mma": "🥋", "boxing": "🥊", "darts": "🎯", "cricket": "🏏",
    "esports": "🎮", "americanfootball": "🏈", "baseball": "⚾",
    "euroleague_basketball": "🏀", "college_football": "🏈",
    "rugbyleague": "🏉", "aussierules": "🏉",
    "rugby": "🏉", "volleyball": "🏐", "tabletennis": "🏓", "handball": "🤾",
}
_SPORT_LABEL = {
    "soccer": "Football", "basketball": "Basket", "tennis": "Tennis",
    "hockey": "Hockey", "mma": "MMA", "boxing": "Boxe", "darts": "Fléchettes",
    "cricket": "Cricket", "esports": "eSports", "americanfootball": "NFL",
    "euroleague_basketball": "Euroleague", "college_football": "NCAA Football",
    "rugbyleague": "Rugby XIII", "aussierules": "Foot australien",
    "baseball": "MLB", "rugby": "Rugby", "volleyball": "Volley",
    "tabletennis": "Ping-Pong", "handball": "Handball",
}

# Libellés COURTS pour les chips de filtre du dashboard (place contrainte).
# Ils vivaient en dur dans templates/index.html, en double de la table
# ci-dessus — et la copie JS avait divergé : au 2026-08-22 il lui manquait
# euroleague_basketball, rugbyleague et aussierules, trois sports ACTIFS
# affichés « 🎯 rugbyleague » sur mobile. Une table dupliquée dans un
# template ne se met jamais à jour deux fois : elle est désormais injectée
# depuis ici (index.html reçoit SPORT_EMOJI/SPORT_LABEL_SHORT/SPORT_ORDER).
_SPORT_LABEL_SHORT = {
    "soccer": "FOOT", "basketball": "BASKET", "tennis": "TENNIS",
    "hockey": "HOCKEY", "mma": "MMA", "boxing": "BOXE", "darts": "FLÉCHETTES",
    "cricket": "CRICKET", "esports": "eSPORT", "americanfootball": "NFL",
    "euroleague_basketball": "EUROLEAGUE", "college_football": "NCAAF",
    "rugbyleague": "RUGBY XIII", "aussierules": "AFL",
    "baseball": "MLB", "rugby": "RUGBY", "volleyball": "VOLLEY",
    "tabletennis": "PING", "handball": "HAND",
}

# Ordre d'affichage des groupes de sport, le SEUL du dashboard (accueil,
# /audit). Un sport absent passe en fin de liste (`_SPORT_ORDER_REPLI`), il
# n'est jamais masqué.
_SPORT_ORDER = {
    "basketball": 0, "euroleague_basketball": 1, "hockey": 2,
    "americanfootball": 3, "college_football": 4, "baseball": 5,
    "rugbyleague": 6, "aussierules": 7, "esports": 8, "rugby": 9,
    "tennis": 10, "mma": 11, "volleyball": 12, "tabletennis": 13,
    "handball": 14, "boxing": 15, "darts": 16, "cricket": 17, "soccer": 18,
}


def _clv_verdict(avg_clv: float, count: int) -> str:
    """Return BOOST / STABLE / ATTENTION / SUSPENDU based on CLV performance."""
    if count < 3:
        return "INSUFFISANT"
    if avg_clv >= 5.0:
        return "BOOST"
    if avg_clv >= 0.0:
        return "STABLE"
    if avg_clv >= -15.0:
        return "ATTENTION"
    return "SUSPENDU"


@app.route("/ledger")
def ledger():
    signals    = []
    stats: dict = {}
    try:
        sb = _db()
        if sb:
            # Les seules colonnes que la page affiche ou agrège.
            res = (sb.table("signals")
                   .select("sport,match,league,market,market_key,edge_pct,pinnacle_price,"
                           "closing_line,clv_pct,status,closed_at,scanned_at")
                   .in_("status", ["settled", "closed", "expired"])
                   # Tri par DATE DE CLÔTURE : trier par `clv_pct` mettait en
                   # tête les lignes qui en ont un, et depuis le 2026-09-09
                   # c'est une minorité — la page aurait ouvert sur un
                   # échantillon trié par sa propre métrique.
                   .order("closed_at", desc=True)
                   .limit(300)
                   .execute())
            # La page liste les paris AUDITÉS, pas ceux qui ont un CLV : le
            # filtre `clv_pct is not None` a sauté le 2026-09-09, quand cette
            # colonne a cessé de porter l'edge d'entrée. Le garder aurait vidé
            # la page de tout ce qui n'a pas de capture de clôture, c'est-à-dire
            # de la majorité. Le CLV, lui, ne se calcule QUE sur les lignes qui
            # en ont un — et `clv_n` dit combien.
            signals = res.data or []

            if signals:
                clv_vals = [s["clv_pct"] for s in signals
                            if s.get("clv_pct") is not None]
                stats = {"total": len(signals), "clv_n": len(clv_vals)}
                if clv_vals:
                    hit_count = sum(1 for c in clv_vals if c >= 0)
                    stats.update({
                        "hit_rate":  round(hit_count / len(clv_vals) * 100, 1),
                        "avg_clv":   round(sum(clv_vals) / len(clv_vals), 2),
                        "best_clv":  round(max(clv_vals), 2),
                        "worst_clv": round(min(clv_vals), 2),
                    })

                thresholds = _seuils_poses(sb, "/ledger")

                # Les défauts viennent du MOTEUR (SPORT_DEFAULTS + plancher) :
                # la table recopiée ici jusqu'au 2026-12-12 annonçait football
                # 2,5 / tennis 1,8 / NFL 2,0 quand le scan appliquait 1,5.
                from core.learning_layer import seuil_affiche

                sports_stats = {}

                # All sports present in signals. Display only — this route
                # used to also auto-adjust and upsert thresholds into `meta`,
                # but it runs on the anon key, which RLS has blocked from
                # writing `meta` since migrate_v9_3: the upsert failed on
                # every page view (silent log.warning), and had it ever
                # succeeded it would have fought core/learning_layer.py's
                # adjustment algorithm. Threshold updates belong to the
                # audit workflow (learning_layer), not to a dashboard read.
                all_sports = sorted(set(s.get("sport", "") for s in signals if s.get("sport")))
                for sport in all_sports:
                    # `is not None` OBLIGATOIRE depuis le 2026-09-09 : la
                    # colonne est nulle sur les lignes sans capture de
                    # clôture, et sommer des None fait tomber la page.
                    sv = [s["clv_pct"] for s in signals
                          if s.get("sport") == sport and s.get("clv_pct") is not None]
                    if not sv:
                        continue
                    avg = round(sum(sv) / len(sv), 2)
                    hit = round(sum(1 for c in sv if c >= 0) / len(sv) * 100, 1)
                    verdict = _clv_verdict(avg, len(sv))
                    # None = sport que le moteur ne scanne plus : pas de seuil.
                    cur_t, def_t = seuil_affiche(sport, thresholds) or (None, None)

                    sports_stats[sport] = {
                        "count":     len(sv),
                        "hit_rate":  hit,
                        "avg_clv":   avg,
                        "threshold": cur_t,
                        "default_t": def_t,
                        "verdict":   verdict,
                        "emoji":     _SPORT_EMOJI.get(sport, "🎯"),
                        "label":     _SPORT_LABEL.get(sport, sport.capitalize()),
                    }

                stats["sports"] = sports_stats

    except Exception as e:
        log.error("Ledger: %s", e)

    return render_template("ledger.html", signals=signals, stats=stats,
                           sport_emoji=_SPORT_EMOJI, sport_label=_SPORT_LABEL)


# ── Audit ────────────────────────────────────────────────────────────

@app.route("/audit")
def audit():
    audit_data: dict     = {}
    thresholds: dict     = {}
    recent_signals: list = []
    global_stats: dict   = {}
    try:
        sb = _db()
        if sb:
            # ── Active signals — always available ─────────────────────
            try:
                act_res = (sb.table("signals")
                           .select("sport,edge_pct,risk_flag,scanned_at,match,market,selection_name,xbet_odd")
                           .eq("status", "active")
                           .eq("is_shadow", False)
                           .order("scanned_at", desc=True)
                           .limit(300)
                           .execute())
                active_rows = act_res.data or []
            except Exception as e:
                log.warning("Audit active query: %s", e)
                active_rows = []

            # ── CLV des lignes réglées (sport et CLV seulement) ───────────
            clv_rows: list = []
            try:
                clv_res = (sb.table("signals")
                           .select("sport,clv_pct")
                           .in_("status", ["settled", "closed"])
                           .not_.is_("clv_pct", "null")
                           .order("scanned_at", desc=True)
                           .limit(200)
                           .execute())
                clv_rows = clv_res.data or []
            except Exception as e:
                log.warning("Audit CLV query: %s", e)

            # ── Per-sport stats from active signals ───────────────────
            for sport in sorted(set(r.get("sport", "") for r in active_rows) - {""}):
                sport_rows = [r for r in active_rows if r.get("sport") == sport]
                edges = [r["edge_pct"] for r in sport_rows if r.get("edge_pct")]
                if not edges:
                    continue
                tiers = {"HIGH_VALUE": 0, "VALUE": 0, "LOW_VALUE": 0}
                for r in sport_rows:
                    t = r.get("risk_flag") or "LOW_VALUE"
                    if t in tiers:
                        tiers[t] += 1
                audit_data[sport] = {
                    "count":       len(edges),
                    "avg_edge":    round(sum(edges) / len(edges), 2),
                    "best_edge":   round(max(edges), 2),
                    "tiers":       tiers,
                    "recent_edges": edges[:10],
                }

            # ── Merge CLV data if available ───────────────────────────
            for sport in set(r.get("sport", "") for r in clv_rows):
                if not sport:
                    continue
                sv = [r["clv_pct"] for r in clv_rows if r.get("sport") == sport]
                if not sv:
                    continue
                hits = sum(1 for c in sv if c >= 0)
                entry = audit_data.setdefault(sport, {"count": 0, "avg_edge": 0, "best_edge": 0, "tiers": {}, "recent_edges": []})
                entry["clv_count"] = len(sv)
                entry["hit_rate"]  = round(hits / len(sv) * 100, 1)
                entry["avg_clv"]   = round(sum(sv) / len(sv), 2)

            # ── Thresholds (learning layer) ───────────────────────────
            thresholds = _seuils_poses(sb, "/audit")

            # ── Recent signals table ──────────────────────────────────
            recent_signals = active_rows[:20]

            # ── Global KPIs ───────────────────────────────────────────
            if active_rows:
                all_edges = [r["edge_pct"] for r in active_rows if r.get("edge_pct")]
                global_stats["total"]        = len(active_rows)
                global_stats["avg_edge"]     = round(sum(all_edges) / len(all_edges), 2) if all_edges else 0
                global_stats["high_value"]   = sum(1 for r in active_rows if r.get("risk_flag") == "HIGH_VALUE")
                global_stats["value"]        = sum(1 for r in active_rows if r.get("risk_flag") == "VALUE")
                global_stats["low_value"]    = sum(1 for r in active_rows if r.get("risk_flag") == "LOW_VALUE")
                global_stats["sports_count"] = len(audit_data)
                global_stats["has_clv"]      = bool(clv_rows)

    except Exception as e:
        log.error("Audit: %s", e)

    # Une carte par sport présent, dans l'ordre du dashboard : la liste de
    # douze sports recopiée dans le gabarit laissait des sports actifs sans
    # carte. Les seuils ne gardent que les clés qui sont des sports.
    return render_template("audit.html",
                           audit_data=audit_data,
                           audit_sports=sorted(audit_data, key=_rang_sport),
                           thresholds=thresholds,
                           threshold_sports=sorted((k for k in thresholds if k in _SPORT_LABEL),
                                                   key=_rang_sport),
                           recent_signals=recent_signals,
                           global_stats=global_stats,
                           sport_emoji=_SPORT_EMOJI, sport_label=_SPORT_LABEL)


# ── Performance ──────────────────────────────────────────────────────


# Une ligue entre dans le tableau PAR LIGUE à partir de ce nombre de paris
# décisifs ; en dessous le classement ne trie que du bruit. Ce n'est PAS le
# seuil de verdict (n ≥ 30, core/learning_layer) — seulement celui d'affichage.
_LEAGUE_MIN_N = 5


# Identifiants par requête : la liste voyage dans l'URL (`id=in.(…)`, ~3 ko à
# 400), et la page date désormais TOUTES ses lignes, pas les 14 d'un mois.
_COUPS_D_ENVOI_LOT = 400


# Lecture du ledger par pages. Un `limit(1000)` unique tronquait sans le dire
# dès que la fenêtre dépassait mille lignes — et PostgREST plafonne de toute
# façon une réponse à 1 000. Mesuré le 2026-10-02 : août 586 + septembre 416 +
# octobre 16 = 1 018 lignes pour la fenêtre de trois mois, donc les 18 plus
# anciennes d'août sortaient de leur propre carte. Borne dure : cinq pages.
_LEDGER_PAGE = 1000
# 20 000 lignes. Était 5 : depuis que /performance lit TOUT depuis août
# (cumul, 2026-11-25), ~600 lignes par mois l'auraient atteint au printemps
# 2027 et le global aurait été tronqué sans le dire. Atteint → log ERROR.
_LEDGER_PAGES_MAX = 20

# Colonnes du ledger que /performance lit (core/perf_view et le gabarit) :
# 15 sur 29. Le `select("*")` rapatriait aussi `sharp_sources` (jsonb), les
# colonnes de clôture, d'ouverture et de mise — environ la moitié du poids
# d'une lecture qui relit TOUT depuis août.
_COLONNES_PERF = ("id,created_at,signal_id,sport,league,match,selection,market,"
                  "market_type,outcome,odds,is_shadow,time_to_match_minutes,"
                  "clv_pct_real,initial_edge")


def _ledger_par_pages(sb, depuis: str | None) -> list:
    """Les lignes du ledger réglées depuis `depuis` ('YYYY-MM-DD', None = tout),
    de la plus récente à la plus ancienne, page après page. S'arrête à la
    première page incomplète. Une requête NEUVE par page : un constructeur
    PostgREST réutilisé empile ses bornes au lieu de les remplacer. Le tri
    secondaire sur `id` rend les pages disjointes quand deux lignes partagent
    leur horodatage. Une panne remonte à l'appelant (état vide + log)."""
    lignes: list = []
    for page in range(_LEDGER_PAGES_MAX):
        q = sb.table("ai_learning_ledger").select(_COLONNES_PERF)
        if depuis:
            q = q.gte("created_at", depuis)
        debut = page * _LEDGER_PAGE
        lot = (q.order("created_at", desc=True).order("id")
               .range(debut, debut + _LEDGER_PAGE - 1).execute().data or [])
        lignes.extend(lot)
        if len(lot) < _LEDGER_PAGE:
            break
    else:
        log.error("Ledger : plafond de %d lignes atteint, lecture TRONQUÉE — "
                  "relever _LEDGER_PAGES_MAX", _LEDGER_PAGE * _LEDGER_PAGES_MAX)
    return lignes


def _coups_d_envoi(sb, rows: list) -> dict:
    """{signal_id: match_time} des signaux de ces lignes de ledger, par lots
    de `_COUPS_D_ENVOI_LOT`. Panne → ce qui a été lu + log : les lignes sans
    coup d'envoi retombent sur la date de règlement plutôt que de faire tomber
    la page (voir core/perf_view.avec_date_du_match)."""
    ids = sorted({str(r["signal_id"]) for r in rows if r.get("signal_id")})
    if not sb or not ids:
        return {}
    out: dict = {}
    try:
        for i in range(0, len(ids), _COUPS_D_ENVOI_LOT):
            res = (sb.table("signals").select("id,match_time")
                   .in_("id", ids[i:i + _COUPS_D_ENVOI_LOT]).execute())
            out.update({str(x["id"]): x["match_time"]
                        for x in (res.data or []) if x.get("match_time")})
    except Exception as e:
        log.warning("/performance : coups d'envoi illisibles (%s)", str(e)[:100])
    return out


# Durée de vie de la lecture du ledger gardée en mémoire du processus. Le
# ledger ne bouge qu'à l'audit (toutes les 3 h) : une minute de retard ne se
# voit pas, alors que chaque changement de mois dans le menu relisait TOUT
# depuis août — 9 requêtes à la suite, 1,8 Mo, 3,7 s mesurées le 2026-11-28.
_LECTURE_LEDGER_TTL_S = 60

# {depuis: (instant de lecture, lignes, coups d'envoi)} — mémoire du PROCESSUS.
_lecture_ledger_memo: dict = {}


def _lecture_ledger(sb, depuis: str | None, maintenant: float | None = None) -> tuple:
    """(lignes du ledger, coups d'envoi) pour /performance, relus au plus une
    fois par `_LECTURE_LEDGER_TTL_S`. Les lignes rendues sont celles de la
    mémoire : ne JAMAIS les modifier (`avec_date_du_match` les copie). Une
    panne du ledger remonte et ne mémorise rien."""
    t = time.monotonic() if maintenant is None else maintenant
    vu = _lecture_ledger_memo.get(depuis)
    if vu and 0 <= t - vu[0] < _LECTURE_LEDGER_TTL_S:
        return vu[1], vu[2]
    data = _ledger_par_pages(sb, depuis)
    coups = _coups_d_envoi(sb, data)
    _lecture_ledger_memo.clear()      # une seule fenêtre gardée, jamais d'empilement
    _lecture_ledger_memo[depuis] = (t, data, coups)
    return data, coups


@app.route("/performance")
def performance():
    rows: list      = []
    history: list   = []   # paris réglés (WIN|LOSS) du MOIS SÉLECTIONNÉ
    monthly: list   = []   # une carte par mois affiché (core/perf_view.monthly_summary)
    leagues: list   = []   # ventilation par ligue du mois sélectionné, meilleure réussite d'abord
    leagues_hidden  = 0    # ligues sous _LEAGUE_MIN_N paris, non listées
    markets: list   = []   # ventilation par marché du mois sélectionné, même ordre
    global_s: dict  = {}
    une: dict       = {}   # carte À LA UNE : le mois choisi (perf_view.une_du_mois)
    # Mois sélectionné par le menu déroulant `?mois=YYYY-MM` (ou « tout »).
    # Validé contre la fenêtre affichée : une valeur hors fenêtre — faute de
    # frappe, mois archivé, juillet — retombe sur le mois courant. Le menu ne
    # propose que `shown_months()` et « tous les mois ».
    months = _perf_shown_months()
    mois = _pick_month(request.args.get("mois"), months)
    # CUMUL depuis l'époque zéro (août), mois en cours compris, jour après
    # jour (demande opérateur du 2026-11-25) : la fenêtre `months` ne pilote
    # plus que le menu. Avant, le global ne comptait que les 3 derniers mois
    # et aurait BAISSÉ au 1er décembre (septembre sortant de la fenêtre).
    cumul = _cumul_months()
    try:
        sb = _db()
        if sb:
            # Borne SQL sur le plus ancien mois affiché, lecture par pages :
            # le `limit(500)` d'origine, puis le `limit(1000)`, tronquaient
            # les lignes les plus anciennes de la fenêtre sans le dire.
            data, coups = _lecture_ledger(sb, f"{cumul[-1]}-01" if cumul else None)
            # Mission 2 (2026-08-22) : sports retirés et mois archivés
            # n'apparaissent plus — filtre d'AFFICHAGE (core/perf_view.py),
            # rien n'est supprimé du ledger.
            # Chaque ligne reçoit le coup d'envoi de son signal AVANT tout
            # découpage : la fenêtre, les cartes, le mois choisi et
            # l'historique datent au MATCH, pas au règlement (2026-10-02 —
            # trois paris du 30/09 comptaient en octobre). La borne SQL
            # ci-dessus reste sur `created_at` : un match se règle toujours
            # APRÈS son coup d'envoi, elle ne peut donc écarter aucune ligne
            # d'un mois affiché.
            rows = _perf_filter_rows(_avec_date_du_match(data, coups),
                                     months_shown=len(cumul))

            if rows:
                # (Retiré le 2026-08-22 — simplification demandée par
                # l'opérateur : « trop de littérature et d'informations ».)
                # Les seuils d'edge appris, le résumé du dernier cycle
                # d'apprentissage et l'état des disjoncteurs par sport ne
                # sont plus affichés ici : ce sont des rouages internes, pas
                # un résultat. Ils restent lisibles côté base
                # (meta.threshold_<sport>) et par `scripts/weekly_report.py`.
                # Quatre appels Supabase de moins par chargement de page.

                # BANDEAU = PARIS RECOMMANDÉS SEULEMENT (2026-09-03). Le
                # ledger garde aussi les fantômes de la golden hour (< T-2h,
                # SHADOW_GOLDEN_HOUR : réglés, jamais envoyés). Les compter
                # dans la réussite jugeait le système sur des paris que
                # personne n'a joués — septembre affichait 52 % pour 4–0 sur
                # les recommandés et 8–11 sur les fantômes. Ils restent
                # comptés À PART (global_s["phantoms"]) et visibles dans
                # l'historique avec leur étiquette.
                reco     = _recommended_rows(rows)
                ghosts   = [r for r in _phantom_rows(rows) if r.get("outcome") in ("WIN", "LOSS")]
                settled = [r for r in reco if r.get("outcome") in ("WIN", "LOSS", "PUSH")]
                decisive = [r for r in reco if r.get("outcome") in ("WIN", "LOSS")]
                # Le tableau HISTORIQUE ne montre que les matchs dont le
                # résultat est connu (demande opérateur) — les stats plus haut
                # continuent de se baser sur `rows` complet, y compris les
                # signaux encore non audités.
                # ANNULÉS (PUSH) MASQUÉS — demande opérateur du 2026-08-26.
                # Un push est un enjeu remboursé : il n'a ni gagné ni perdu,
                # et il encombrait l'historique sans rien apprendre. Filtre
                # d'AFFICHAGE uniquement — la ligne reste dans le ledger, et
                # `settled` (donc le compte des pushes) sert encore aux stats
                # plus haut. Les taux se calculent déjà sur `decisive`
                # (WIN|LOSS), ils sont donc inchangés par ce masquage.
                # HISTORIQUE, PAR LIGUE et PAR SPORT se limitent au mois
                # sélectionné (2026-09-03, demande opérateur : août « archivé »,
                # accessible par le menu ; PAR SPORT aussi depuis le
                # 2026-11-02, « seulement mois en cours ») ; le bandeau du haut
                # reste sur la fenêtre entière, et le dit (`depuis_label`).
                scope   = _rows_of_month(reco, mois)
                history = [r for r in scope if r.get("outcome") in ("WIN", "LOSS")]
                wins    = sum(1 for r in settled if r.get("outcome") == "WIN")
                losses  = sum(1 for r in settled if r.get("outcome") == "LOSS")
                pushes  = sum(1 for r in settled if r.get("outcome") == "PUSH")
                # CLV — la clôture réelle seule (`clv_pct_real`).
                # `clv_final` is NOT closing-line value: for most rows it is a
                # re-derivation of the entry edge (see core/settlement.py), so
                # a "CLV" built on it can only ever restate what we already
                # knew when we bet. `clv_pct_real` is the genuine measurement
                # (xbet_odd vs the sharp close) written by core/closing_line.py
                # off the scan feed and, for non-OddsAPI sports, by
                # core/audit_engine.py's oracle. The two are never averaged
                # together — clv_is_real tells the template which one it is
                # looking at, so the page can't quietly label the entry edge
                # as CLV.
                clv_real = [r["clv_pct_real"] for r in reco if r.get("clv_pct_real") is not None]
                # PLUS DE REPLI sur `clv_final` (2026-09-09). Il portait l'edge
                # d'entrée, positif par construction : la page annonçait un CLV
                # qui ne pouvait pas être mauvais. Sans capture de clôture, la
                # case reste VIDE. Un trou se voit et se répare ; un faux
                # chiffre se croit.
                clv_all  = clv_real
                edges    = [r["initial_edge"] for r in reco if r.get("initial_edge") is not None]

                # Task 4: never show a win rate without its Wilson 95% CI
                # and the tax-adjusted breakeven probability for the
                # segment's average odds — a bare percentage hides both
                # small-sample noise and whether it's even enough to clear
                # TAX_RATE.
                ci_lo, ci_hi = wilson_ci(wins, len(decisive))
                decisive_odds = [r["odds"] for r in decisive if r.get("odds")]
                avg_odds = sum(decisive_odds) / len(decisive_odds) if decisive_odds else None
                breakeven = p_breakeven(avg_odds, _TAX_RATE) if avg_odds else None

                global_s = {
                    "total":        len(reco),
                    "phantoms":     {"n": len(ghosts),
                                     "wins": sum(1 for r in ghosts if r["outcome"] == "WIN"),
                                     "losses": sum(1 for r in ghosts if r["outcome"] == "LOSS")},
                    "settled":      len(settled),
                    "wins":         wins,
                    "losses":       losses,
                    "pushes":       pushes,
                    "win_rate":     round(wins / max(wins + losses, 1) * 100, 1),
                    "win_rate_lo":  round(ci_lo * 100, 1),
                    "win_rate_hi":  round(ci_hi * 100, 1),
                    "p_breakeven":  round(breakeven * 100, 1) if breakeven is not None else None,
                    "above_breakeven": (breakeven is not None and ci_lo > breakeven),
                    "below_breakeven": (breakeven is not None and ci_hi < breakeven),
                    "avg_clv":      round(sum(clv_all) / len(clv_all), 2) if clv_all else None,
                    "avg_edge":     round(sum(edges) / len(edges), 2) if edges else None,
                    "clv_hit":      round(sum(1 for c in clv_all if c >= 0) / max(len(clv_all), 1) * 100, 1) if clv_all else None,
                    "clv_is_real":  bool(clv_real),
                    "clv_n":        len(clv_all),
                }

                # TAUX DE RÉSOLUTION (B6, 2026-08-27). Tout ce qui précède ne
                # compte que les lignes RÉGLÉES : les `expired` — signaux
                # purgés avant qu'un score ait pu être trouvé — sortent de
                # chaque agrégat. La page mesurait donc les paris qu'on a
                # réussi à SUIVRE et présentait ce résultat comme celui de
                # tous les paris.
                # Le biais n'est pas neutre : le règlement échoue plus souvent
                # là où l'appariement de noms échoue, c'est-à-dire sur les
                # ligues obscures et les sources douteuses — exactement les
                # lignes dont l'edge est le plus suspect. Les écarter embellit
                # la page, dans le sens précis qui flatte le moteur.
                global_s["resolution"] = _resolution_rate(rows)

                # Par sport — même bloc (Wilson, point mort, unités) que les
                # mois et les ligues : core/perf_view.sport_breakdown. Mois
                # sélectionné seulement (demande opérateur 2026-11-02).
                global_s["by_sport"] = _sport_breakdown(scope, _TAX_RATE)

                # (Retiré le 2026-08-22 : le tableau de CALIBRATION — Brier
                # par tranche de confiance — quittait la page. Le score de
                # Brier reste calculé et suivi côté pipeline, table
                # `brier_scores`, et repris dans le rapport hebdomadaire.)

                # PAR MOIS — retirée le 2026-08-22 (un seul mois à montrer,
                # la carte répétait le haut de page), RÉTABLIE le 2026-09-03
                # à la demande de l'opérateur : il y a maintenant deux mois,
                # et la carte d'août est le seul endroit où son bilan reste
                # lisible une fois la liste des matchs passée à septembre.
                # Wilson + point mort sur chaque carte (règle dure n°7).
                monthly = _monthly_summary(reco, _TAX_RATE)
                # Fantômes du mois, à part sur la carte (jamais dans son taux).
                for m in monthly:
                    gm = [r for r in ghosts if _mois_de(r) == m["month"]]
                    m["phantoms"] = {"wins": sum(1 for r in gm if r["outcome"] == "WIN"),
                                     "losses": sum(1 for r in gm if r["outcome"] == "LOSS")}
                global_s["pnl_units"] = round(sum(m["pnl_units"] for m in monthly), 2)
                # À LA UNE le mois choisi, le global en bandeau (gagnés,
                # perdus, remboursés), les autres mois masqués — demande
                # opérateur du 2026-11-25.
                une = _une_du_mois(monthly, mois, global_s, _depuis_label(cumul))

                # PAR LIGUE — « quelles ligues perdent plus souvent ? »
                # (2026-09-03). Meilleure réussite d'abord (10-31). Le tableau ne CLASSE que
                # les ligues à _LEAGUE_MIN_N paris ; il ne CONCLUT sur aucune
                # sous n ≥ 30 (le verdict est celui de l'intervalle de Wilson
                # contre le point mort, jamais un taux nu). Les libellés de
                # ligue sont ceux des sources, non normalisés — règle n°6.
                # Un seul calcul : les ligues sous _LEAGUE_MIN_N ne sont que comptées.
                toutes = _league_breakdown(scope, _TAX_RATE, min_n=1)
                leagues = [d for d in toutes if d["n"] >= _LEAGUE_MIN_N]
                leagues_hidden = len(toutes) - len(leagues)

                # PAR MARCHÉ — mesuré le 2026-09-03, les pertes se concentrent
                # par marché (spreads extérieur, unders basket) plus que par
                # ligue ; sans ce tableau le lecteur chercherait le levier au
                # mauvais endroit. Même contrat que PAR LIGUE.
                markets = _market_breakdown(scope, _TAX_RATE, min_n=_LEAGUE_MIN_N)


    except Exception as e:
        log.error("Performance: %s", e)
        # État vide ENTIER : un calcul interrompu laissait `global_s` rempli
        # et `une` vide, et le gabarit tombait en 500 sur `une.win_rate`.
        rows, history, monthly, leagues, markets = [], [], [], [], []
        leagues_hidden, global_s, une = 0, {}, {}

    return render_template("performance.html", history=history,
                           global_s=global_s,
                           leagues=leagues, leagues_hidden=leagues_hidden,
                           markets=markets, une=une,
                           league_min_n=_LEAGUE_MIN_N,
                           months=[(m, _month_label(m)) for m in months],
                           mois=mois, all_months=_ALL_MONTHS,
                           depuis=_depuis_label(cumul),
                           mois_label=(_depuis_label(cumul) if mois == _ALL_MONTHS
                                       else _month_label(mois or "")),
                           sport_emoji=_SPORT_EMOJI, sport_label=_SPORT_LABEL)


# ── Wiz : l'avis indépendant (2026-12-04) ─────────────────────────────────
# Le dashboard ne fait que LIRE `wiz_avis` (clé publique, sql/migrate_v10_27).
# Tout ce qui suit est ISOLÉ : la table absente, une colonne mal formée, une
# panne de lecture laissent l'accueil et ses paris intacts, sans pastille.
_WIZ_PAGE = 1000          # plafond d'une réponse PostgREST
# Le compteur de /wiz est PERMANENT (demande opérateur du 2026-12-04) : il
# lit tous les avis depuis le premier. Était une seule lecture de 1 000 avis,
# qui aurait tronqué le compteur sans le dire après quelques mois. 20 000
# avis ≈ cinq ans au rythme mesuré (~10 paris de football par jour).
# Atteint → log ERROR.
_WIZ_PAGES_MAX = 20
_WIZ_LOT_IDS = 150        # identifiants par requête `in.(…)` vers le ledger


def _poser_wiz(sb, signals: list) -> None:
    """Pose la pastille de Wiz sur les paris affichés qui ont une couleur.
    Ne lève JAMAIS : un avis est un supplément, sa panne ne doit pas vider
    la page d'accueil (c'est le rôle du try/except propre, distinct de celui
    de la route). Une seule requête, et aucune quand rien n'est à lire."""
    try:
        from core.constants import WIZ_ACTIF, WIZ_SPORTS
        ids = [s["id"] for s in signals
               if s.get("id") is not None and str(s.get("sport") or "").lower() in WIZ_SPORTS]
        if not WIZ_ACTIF or not ids:
            return
        res = (sb.table("wiz_avis").select("signal_id, couleur, arguments")
               .in_("signal_id", ids).execute())
        _wiz_view.poser(signals, res.data or [])
    except Exception as e:                                        # noqa: BLE001
        log.warning("Wiz (pastilles) : %s", e)


def _wiz_resultats(sb, ids: list) -> list:
    """Les issues du ledger pour ces paris, par lots (une URL `in.(…)` de
    mille identifiants dépasserait la longueur admise)."""
    lignes: list = []
    for i in range(0, len(ids), _WIZ_LOT_IDS):
        lot = ids[i:i + _WIZ_LOT_IDS]
        lignes.extend(sb.table("ai_learning_ledger").select("signal_id, outcome")
                      .in_("signal_id", lot).execute().data or [])
    return lignes


def _wiz_compteur(sb) -> tuple[list, int]:
    """(réussite par couleur, nombre d'avis) sur TOUS les avis de Wiz, depuis
    le premier : trois colonnes légères, page après page (requête neuve par
    page, tri sur la clé pour des pages disjointes). Seuls les avis qui ont
    une couleur demandent leur issue au ledger."""
    avis: list = []
    for page in range(_WIZ_PAGES_MAX):
        debut = page * _WIZ_PAGE
        lot = (sb.table("wiz_avis").select(_wiz_view.COLONNES_COMPTEUR)
               .order("signal_id").range(debut, debut + _WIZ_PAGE - 1).execute().data or [])
        avis.extend(lot)
        if len(lot) < _WIZ_PAGE:
            break
    else:
        log.error("Wiz : plafond de %d avis atteint, compteur TRONQUÉ — relever _WIZ_PAGES_MAX",
                  _WIZ_PAGE * _WIZ_PAGES_MAX)
    colores = [a["signal_id"] for a in avis if a.get("couleur")]
    avis = _wiz_view.avec_resultat(avis, _wiz_resultats(sb, colores))
    return _wiz_view.par_couleur(avis, _TAX_RATE), len(avis)


def _wiz_a_venir(sb, now) -> list:
    """Les avis de Wiz dont le match n'a PAS commencé, les coups d'envoi les
    plus proches d'abord (plafond `LIGNES_MAX`).

    Demande opérateur du 2026-12-08 : « effacer ceux qui sont déjà passés ».
    La page listait les 100 avis les plus récents, matchs joués compris. Un
    pari dont le match a commencé ne se joue plus : il sort de la LISTE, par
    la règle partagée `_is_playable` (celle de l'accueil). Rien n'est
    supprimé en base (règle n°9) : l'avis reste dans `wiz_avis`, et le
    compteur permanent le compte toujours, avec son résultat.
    Le filtre posé sur la requête borne le volume ; `_is_playable` tranche."""
    lot = (sb.table("wiz_avis").select(_wiz_view.COLONNES_AVIS)
           .gt("match_time", now.strftime("%Y-%m-%dT%H:%M:%SZ"))
           .order("match_time").limit(_wiz_view.LIGNES_MAX).execute().data or [])
    return [a for a in lot if _is_playable(a, now)]


@app.route("/wiz")
def wiz():
    """La page de Wiz : en tête le COMPTEUR PERMANENT (réussite par couleur
    sur tous les avis, avec Wilson et point mort, règle n°7), puis les paris
    étudiés dont le match n'a pas commencé (`_wiz_a_venir`), du meilleur au
    pire, chaque information dite en clair (core/wiz_view.py). Lecture
    seule ; deux lectures isolées : une panne de l'une ne vide pas l'autre."""
    couleurs: list = []
    paris: list = []
    etudies = 0
    sb = None
    try:
        sb = _db()
        if sb:
            couleurs, etudies = _wiz_compteur(sb)
    except Exception as e:
        log.error("Wiz (compteur): %s", e)
    try:
        if sb:
            paris = _wiz_view.lignes(_wiz_a_venir(sb, datetime.now(_tz.utc)))
    except Exception as e:
        log.error("Wiz (paris): %s", e)
    from core.constants import WIZ_SPORTS
    return render_template("wiz.html", couleurs=couleurs, paris=paris, etudies=etudies,
                           sports=[_SPORT_LABEL.get(s, s) for s in WIZ_SPORTS],
                           sport_emoji=_SPORT_EMOJI)


@app.route("/system")
def system():
    return render_template("system.html")


# ── JSON API ─────────────────────────────────────────────────────────

@app.route("/api/signals")
def api_signals():
    """Signaux actifs ENCORE JOUABLES (voir _is_playable).

    `?all=1` rend la liste brute, coup d'envoi passé compris — pour le
    diagnostic uniquement. Par défaut on filtre : cette API alimente une
    interface de mise, et un match commencé n'est pas un pari.
    """
    try:
        sb = _db()
        if not sb:
            return jsonify({"error": "no db"}), 503
        # Même filtre fantôme que la page d'accueil — cette API alimente une
        # interface de mise (/system), un fantôme n'y a pas sa place.
        res = (sb.table("signals").select("*").eq("status", "active")
               .eq("is_shadow", False)
               .order("created_at", desc=True).limit(200).execute())
        rows = res.data or []
        if request.args.get("all") not in ("1", "true", "yes"):
            now  = datetime.now(_tz.utc)
            rows = [s for s in rows if _is_playable(s, now)]
        return jsonify(_sans_mise(rows[:50]))
    except Exception as e:
        log.error("api_signals: %s", e)
        return jsonify({"error": "internal error"}), 500


ADMIN_TOKEN_ENV = "DASHBOARD_ADMIN_TOKEN"


def _admin_autorise() -> bool:
    """Le jeton d'administration est-il présent et correct ?

    ÉCHEC FERMÉ : sans `DASHBOARD_ADMIN_TOKEN` configuré, la réponse est
    NON. Une route d'administration qui s'ouvre faute de configuration est
    précisément le défaut qu'on corrige ici.

    Comparaison à temps constant : `==` sur une chaîne s'arrête au premier
    octet différent, ce qui laisse mesurer le préfixe correct.

    ⚠️ EN-TÊTE `X-Predator-Token` UNIQUEMENT — le jeton en QUERY STRING
    (`?token=…`) a été retiré le 2026-08-27 (C1). Il avait été admis « pour
    un curl d'opérateur », documenté comme moins sûr, et accepté quand même.
    Ce que « moins sûr » recouvre vraiment :

      · une URL n'est pas un canal privé. Elle est écrite en clair dans les
        logs d'accès de Vercel, dans les logs du proxy, dans l'historique du
        shell, dans le `Referer` envoyé à tout tiers, et dans l'historique du
        navigateur si elle y est collée une fois ;
      · ces journaux survivent au jeton : une rotation ne les efface pas ;
      · un en-tête, lui, n'apparaît dans aucun de ces endroits par défaut.

    Le retrait ne casse rien, vérifié avant : AUCUN appelant du dépôt
    n'utilisait la query string. README.md et AUDIT.md documentent déjà la
    forme avec en-tête, et aucune page du dashboard n'appelle cette route.
    Le seul usage était un test, qui exige désormais le refus.
    """
    attendu = os.environ.get(ADMIN_TOKEN_ENV, "")
    if not attendu:
        return False
    if request.args.get("token"):
        # Refus BRUYANT côté serveur, muet côté client : l'appelant reçoit le
        # même 401 que n'importe quel refus, mais l'opérateur qui lit les logs
        # comprend pourquoi son ancien `curl` ne passe plus.
        log.warning("jeton d'admin fourni en query string — REFUSÉ : une URL "
                    "est journalisée par Vercel, le proxy, le shell et le "
                    "navigateur. Utiliser l'en-tête X-Predator-Token.")
    fourni = request.headers.get("X-Predator-Token") or ""
    # En OCTETS : sur deux `str`, compare_digest lève TypeError dès qu'un
    # caractère n'est pas ASCII — un en-tête « é » rendait 500 au lieu de 401.
    return hmac.compare_digest(fourni.encode("utf-8"), attendu.encode("utf-8"))


@app.route("/api/audit/run", methods=["POST"])
def trigger_audit():
    """Déclenche `audit.yml` — RÉSERVÉ À L'ADMINISTRATION.

    AUTHENTIFICATION AJOUTÉE LE 2026-08-22. Cette route était ouverte à
    tout Internet. Le dashboard est déployé sur une URL Vercel publique et
    aucune interface ne l'appelle — mais un POST anonyme suffisait à
    déclencher `audit.yml` : 45 minutes de runner, le settlement, et la
    consommation de la réserve IA gardée en négatif exprès. Sans cooldown
    et sans limite de débit, une boucle `curl` épuisait le quota — et
    INCIDENTS.md rappelle ce que coûte un quota épuisé : dix jours sans
    signal (incident du 10→20 août 2026).

    Le cron de `audit.yml` (cadence : `core.constants.AUDIT_INTERVAL_H`) et
    le `workflow_dispatch` depuis l'interface GitHub restent les chemins normaux ; cette route n'est qu'un
    raccourci d'opérateur. Elle refuse donc tant que
    `DASHBOARD_ADMIN_TOKEN` n'est pas configuré sur le déploiement.
    """
    if not _admin_autorise():
        # Volontairement muet sur la cause (jeton non configuré / mauvais
        # jeton) : la distinction n'aide que celui qui cherche à entrer.
        log.warning("audit trigger refusé (jeton absent ou invalide)")
        return jsonify({"error": "non autorisé"}), 401

    pat = os.environ.get("GITHUB_PAT")
    if not pat:
        return jsonify({"error": "GITHUB_PAT non configuré"}), 503
    try:
        resp = requests.post(
            "https://api.github.com/repos/ipotrading-bot/predator/actions/workflows/audit.yml/dispatches",
            headers={
                "Authorization": f"Bearer {pat}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={"ref": "main"},
            timeout=10,
        )
        if resp.status_code == 204:
            return jsonify({"status": "triggered"}), 200
        # La réponse de GitHub n'est PAS recopiée telle quelle : elle peut
        # nommer le dépôt, le workflow, la portée du jeton. Le détail va au
        # log du déploiement, où il sert au diagnostic sans être publié.
        log.error("audit dispatch: HTTP %s — %s", resp.status_code, resp.text[:300])
        return jsonify({"error": "le déclenchement a échoué",
                        "github_status": resp.status_code}), 502
    except Exception as e:
        log.error("audit dispatch: %s", e)
        return jsonify({"error": "le déclenchement a échoué"}), 502


@app.route("/manifest.json")
def manifest():
    return send_from_directory(_static_dir, "manifest.json", mimetype="application/manifest+json")


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(_static_dir, "favicon.ico", mimetype="image/x-icon")


@app.route("/api/health")
def health():
    """Santé du DASHBOARD, pas du pipeline.

    Ne fait volontairement aucun appel réseau vers Supabase : cette route
    doit rester utilisable comme sonde de disponibilité (Vercel, uptime
    externe) même quand la base est injoignable. Elle dit donc deux choses
    honnêtes : le processus Flask répond, et les credentials nécessaires
    sont-ils présents dans cet environnement.

    Pas de champ `source` : une liste de fournisseurs écrite ici se périme
    sans que rien ne le signale. Un champ d'information qui ne se met pas à
    jour est pire qu'absent.
    """
    return jsonify({
        "status":     "ok",
        "version":    DASHBOARD_VERSION,
        "db_configured": bool(os.environ.get("SUPABASE_URL")
                              and os.environ.get("SUPABASE_KEY")),
        "time":       datetime.now(_tz.utc).isoformat(),
    })


# (/api/odds-quota supprimé le 2026-08-22 — Mission 2, Phase 2 : le widget
# « Quota OddsAPI » de la page Sys est remplacé par une ALERTE Telegram
# backend (run_engine._alert_oddsapi_pool_levels : paliers 20 % et 5 %,
# dédupliqués 24h via meta) + une ligne de log à chaque run. La surveillance
# devient invisible mais pas muette — voir l'incident du 10→20 août 2026.)


# scan.yml lit ce flag à CHAQUE tick (32/jour depuis le 2026-09-03 : 8
# standard + 24 reprice) : la latence reste sous l'heure. Un tick `reprice`
# est promu en scan `standard` complet ; un standard en est déjà un. Le
# cooldown de 120 s vit dans `demander_scan()` (sql/migrate_v10_9).

# ── Limite de débit par IP sur /api/scan (C2, 2026-08-27) ────────────────
# La route est appelée par un BOUTON PUBLIC du dashboard (templates/index.html,
# `triggerScan`). Un jeton y serait écrit dans le JavaScript servi à tout le
# monde : ce ne serait pas une protection, seulement l'illusion d'une. C'est
# donc une limite de débit — avec une dérogation par jeton pour l'opérateur,
# qui lui peut le garder secret.
_SCAN_RATE_LIMIT_N = 3            # requêtes autorisées…
_SCAN_RATE_LIMIT_WINDOW_S = 300   # …par IP et par fenêtre de 5 minutes

# {ip: [horodatages]} — mémoire du PROCESSUS.
_scan_hits: dict[str, list[float]] = {}


def _client_ip() -> str:
    """L'IP de l'appelant, telle que le proxy de déploiement la rapporte.

    ⚠️ `request.remote_addr` derrière Vercel est l'IP du PROXY, identique pour
    tout le monde : s'en servir ferait partager un seul compteur à la planète
    entière, et le premier visiteur bloquerait tous les autres.

    `x-vercel-forwarded-for` est posé par la plateforme et n'est pas
    falsifiable par le client ; `x-forwarded-for` l'est — un attaquant qui le
    fabrique obtient un compteur neuf à chaque requête. On préfère donc le
    premier, et on garde le second en repli EN SACHANT ce qu'il vaut. C'est
    précisément cette limite que C3 lève en déplaçant le comptage dans
    Postgres.
    """
    entete = (request.headers.get("x-vercel-forwarded-for")
              or request.headers.get("x-forwarded-for") or "")
    if entete:
        # Le premier élément est le client d'origine ; les suivants sont les
        # relais traversés.
        return entete.split(",")[0].strip()
    return request.remote_addr or "inconnue"


def _scan_rate_limited(ip: str, maintenant: float | None = None) -> bool:
    """Cette IP a-t-elle dépassé son quota ? Enregistre la requête si non.

    ⚠️ CE QUE CETTE LIMITE VAUT, ET CE QU'ELLE NE VAUT PAS. Le compteur vit
    dans la MÉMOIRE DU PROCESSUS. Sur Vercel, chaque instance de fonction a la
    sienne, et une instance froide démarre à zéro : la limite arrête un flot
    naïf venu d'une seule IP vers une instance chaude — le cas courant — et
    n'arrête PAS un flot distribué, ni un attaquant qui fabrique son
    `x-forwarded-for`.

    Elle a malgré tout un effet réel et immédiat : elle refuse AVANT d'ouvrir
    un client Supabase et AVANT d'appeler `demander_scan()`. Une requête
    abusive refusée ici ne coûte rien à la base.

    La vraie limite, partagée entre instances et non falsifiable, est l'objet
    de C3 — comptée dans Postgres, du côté où l'état est commun.
    """
    maintenant = time.time() if maintenant is None else maintenant
    debut = maintenant - _SCAN_RATE_LIMIT_WINDOW_S
    recents = [t for t in _scan_hits.get(ip, []) if t > debut]
    if len(recents) >= _SCAN_RATE_LIMIT_N:
        _scan_hits[ip] = recents
        return True
    recents.append(maintenant)
    _scan_hits[ip] = recents
    # Purge des IP dont la fenêtre est vide : sans elle, le dictionnaire
    # grandit indéfiniment sur une instance chaude longue durée.
    for autre in [k for k, v in _scan_hits.items() if not v or v[-1] <= debut]:
        _scan_hits.pop(autre, None)
    return False


@app.route("/api/scan", methods=["POST"])
def trigger_scan():
    """Demande un scan — pose `meta.scan_request`, ramassé par `scan.yml`.

    OUVERTE À TOUT INTERNET JUSQU'AU 2026-08-27 (C2). N'importe quel site
    pouvait déclencher l'upsert : le dashboard est servi depuis une URL Vercel
    publique et la route n'exigeait rien. Le cooldown global de 120 s bornait
    déjà la FRÉQUENCE d'écriture, mais chaque requête refusée coûtait quand
    même la création d'un client service_role et une lecture de `meta` — et
    rien n'empêchait de maintenir un scan perpétuellement en attente, donc de
    forcer un scan complet à chaque tick de cron.

    La limite par IP s'applique AVANT tout accès à la base. Un jeton
    d'administration valide en dispense : c'est le seul appelant qui puisse
    garder un secret, le bouton du dashboard étant, lui, servi à tout le monde.
    """
    # L'opérateur authentifié n'est pas limité : `_admin_autorise` exige
    # l'en-tête `X-Predator-Token` (C1), jamais l'URL.
    if not _admin_autorise():
        ip = _client_ip()
        if _scan_rate_limited(ip):
            log.warning("scan refusé — limite de débit atteinte pour %s "
                        "(%d requêtes / %d s)", ip, _SCAN_RATE_LIMIT_N,
                        _SCAN_RATE_LIMIT_WINDOW_S)
            return jsonify({
                "status":  "rate_limited",
                "message": "Trop de demandes — réessayez dans quelques minutes",
            }), 429

    # ── C3 (2026-08-27) : plus AUCUNE clé d'écriture dans le dashboard ────
    # Cette route était la SEULE écriture d'`api/index.py`, et elle exigeait la
    # clé service_role — donc les pleins pouvoirs sur `signals`,
    # `ai_learning_ledger`, `meta` et `app_secrets` pour une fonction servie
    # publiquement. Elle passe désormais par `demander_scan()`, une fonction
    # Postgres `security definer` appelable avec la clé de LECTURE
    # (sql/migrate_v10_9_scan_request_rpc.sql).
    #
    # Le cooldown ET la limite de débit vivent maintenant DANS la fonction.
    # C'est le point de C3 : la limite en mémoire ajoutée par C2 repart à zéro
    # à chaque instance froide de Vercel et ne se partage pas entre instances ;
    # celle-ci est unique, partagée, et l'appelant ne peut pas la contourner.
    # La limite en mémoire est CONSERVÉE en amont — elle refuse sans même
    # ouvrir une connexion, ce que le SQL ne peut pas faire par construction.
    sb = _db()
    if not sb:
        return jsonify({"error": "Base de données non configurée"}), 503
    try:
        reponse = sb.rpc("demander_scan", {"p_ip": _client_ip()}).execute()
        resultat = reponse.data if isinstance(reponse.data, dict) else {}
    except Exception as exc:
        # Le détail va au log du déploiement, pas dans la réponse : un message
        # PostgREST brut nomme la fonction, le schéma et la politique qui a
        # refusé. Utile en diagnostic, inutile à publier.
        log.error("scan queue error: %s", exc)
        return jsonify({"error": "la demande de scan a échoué"}), 500

    statut = resultat.get("status")
    if statut == "queued":
        return jsonify(resultat), 200
    if statut in ("already_queued", "rate_limited"):
        return jsonify(resultat), 429
    # `error`, ou une forme inattendue : on ne relaie pas le détail.
    log.error("demander_scan a rendu une réponse inattendue : %.200s", resultat)
    return jsonify({"error": "la demande de scan a échoué"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
