"""
core/audit_engine.py — PAIM v8.5 — Settlement + CLV Audit
Tourne toutes les AUDIT_INTERVAL_H heures (core/constants.py) via GitHub
Actions (point d'entrée run_audit.py).

Pipeline for each signal whose match kicked off > SETTLEMENT_GRACE_H hours ago
(or, for legacy rows with no match_time, scanned > AUDIT_LAG_H hours ago) with
status='active':
  1. Settlement pass — chaîne DÉTERMINISTE de scores (MLB statsapi, ESPN,
     LiveScore, 365scores, TheSportsDB — core/settlement.py +
     core/score_sources.py, ZÉRO appel IA) → status='settled', outcome =
     WIN | LOSS | PUSH ; une issue UNKNOWN n'est pas écrite, la ligne attend
  2. CLV pass — ONLY once the match is > EXPIRE_AFTER_H old. Before that, a
     failed settlement leaves the signal 'active' for the next run to retry;
     'closed'/'expired' are terminal and must never be spent on a signal we
     merely failed to look up.
     → status='closed' (une closing line RÉELLE a été capturée par les scans —
     colonne closing_pinnacle_price, sources oddsapi/exchange) ou 'expired'
     (aucune clôture capturée, CLV laissé NUL). Aucune cote n'est estimée :
     une cote générée par un LLM n'est pas une observation.
  3. CLV = (xbet_odd / closing_line − 1) × 100
  4. Learning Layer updates sport-specific MIN_EDGE thresholds.
"""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

from core.db import (get_db, log_to_ledger,
                     update_signal_fields, MissingCredentialsError)
# Task 3 — real closing-line capture (run_closing_line.py). The window
# constants and the optional-column set are shared with core/closing_line.py,
# which captures the same fields for free off the OddsAPI scan feed; they
# live in core/constants.py so the two paths can never drift apart.
from core.closing_line import capture_from_exchange
from core.constants import CLOSING_LINE_WINDOW_MIN
from core.learning_layer import compute_and_save as _learn
from core.run_contract import terminer as _terminer_run, verdict_de_fin
from core.score_sources import remettre_requetes_a_zero, requetes_du_run
from core.settlement import settle_signal

load_dotenv()

_fmt = logging.Formatter(fmt="%(asctime)s UTC | %(levelname)-7s | %(message)s",
                          datefmt="%Y-%m-%d %H:%M:%S")
_fmt.converter = time.gmtime
_handler = logging.StreamHandler()
_handler.setFormatter(_fmt)
log = logging.getLogger("AUDIT")
log.setLevel(logging.INFO)
log.addHandler(_handler)
log.propagate = False

# ── Les modules appelés loggent sous « PREDATOR.* » (2026-09-09) ──────
# `run_audit.py` et `run_closing_line.py` n'importent pas run_engine, seul
# endroit qui configurait le logger « PREDATOR ». Résultat : dans ces deux
# jobs, tout core/ était MUET — niveau effectif WARNING, root sans handler,
# vérifié en exécutant le job. Or c'est là que vivent les seules lignes qui
# DISENT pourquoi une capture de clôture a échoué : `CLOSE SKIP |` (match
# sans cote exchange, sélection non résolue, pas de prix de nul) et
# `LINEMOVE |` (la ligne pariée a bougé). Le job rendait « capture done: 0 »
# sans jamais pouvoir dire pourquoi — la panne « vert mais vide » que ce
# dépôt paie déjà deux fois (INCIDENTS.md, « Un audit stérile ALERTE »,
# « Closing line : capture_from_scan est morte »).
# Le garde `if not .handlers` est LOAD-BEARING : quand run_engine.py est le
# point d'entrée il a déjà posé le sien, et un second handler doublerait
# chaque ligne du scan.
_predator = logging.getLogger("PREDATOR")
if not _predator.handlers:
    _predator.setLevel(logging.INFO)
    _predator.addHandler(_handler)
    _predator.propagate = False

# Même panne pour « LEARN » (core/learning_layer.py), constatée le
# 2026-09-15 : pas une ligne de la couche d'apprentissage dans les logs
# d'audit, pendant que `threshold_seg_baseball_totals` montait de +0,4 à
# chaque audit sur le même échantillon, jusqu'à 4,6 — invisible même en
# fouillant les runs. Même garde `if not .handlers`.
_learn_log = logging.getLogger("LEARN")
if not _learn_log.handlers:
    _learn_log.setLevel(logging.INFO)
    _learn_log.addHandler(_handler)
    _learn_log.propagate = False

AUDIT_LAG_H         = int(os.environ.get("AUDIT_LAG_H", 3))          # legacy fallback: scanned_at age, only used when match_time is missing
SETTLEMENT_GRACE_H  = int(os.environ.get("SETTLEMENT_GRACE_H", 4))   # hours after match_time before we even attempt audit
# Hours after match_time before a failed settlement is allowed to become the
# 'expired'/'closed' status (repris ensuite par core/relance_expires.py).
# Below this, a signal we could not settle stays 'active' and the next audit
# retries it. MUST stay comfortably under
# run_engine.py's past-match purge window (48h) or a retried signal gets
# deleted before it ever reaches the ledger.
EXPIRE_AFTER_H      = int(os.environ.get("EXPIRE_AFTER_H", 36))
# Heures après le coup d'envoi au-delà desquelles le repli TheSportsDB (budget
# journalier de 150) n'est plus tenté. DOIT rester bien SOUS EXPIRE_AFTER_H :
# la ligne continue d'être réessayée via ESPN, seule la source à budget étroit
# décroche. Au-dessus d'EXPIRE_AFTER_H, ce réglage n'aurait aucun effet.
#
# 12 -> 8 le 2026-09-05, EN MÊME TEMPS que le passage de l'audit de 6 h à 3 h
# (.github/workflows/audit.yml). Ces deux nombres se multiplient : un signal
# irrécupérable dépense une requête TheSportsDB PAR AUDIT tant qu'il est dans
# la fenêtre, soit fenêtre/cadence essais. 12/6 = 2 essais ; laisser 12 avec
# une cadence de 3 h en aurait fait 4, et le budget de 150 était déjà saturé
# trois jours d'affilée (02, 03 et 04 septembre, ce dernier dès 10:33). 8/3
# rend les 2 essais d'avant. Doubler la cadence sans toucher ici aurait
# racheté du délai de règlement avec la famine qu'on venait de corriger.
TSDB_RETRY_WINDOW_H = int(os.environ.get("TSDB_RETRY_WINDOW_H", 8))
SETTLE_BUDGET = 25     # Max settlement lookups per audit run (score APIs)

_AUDIT_COLS = {"closing_line", "clv_pct", "closed_at"}


def fetch_pending(sb) -> list[dict]:
    """
    Active signals ready to audit.

    BUGFIX: this used to gate purely on `scanned_at` age (3h after scan),
    with no regard for `match_time`. A signal scanned hours or days ahead of
    its kickoff would get audited — and, since the match hadn't even started,
    Pass 1 (real settlement) always failed and Pass 2 immediately CLV-closed
    it FOREVER (fetch_pending only ever selects status='active', so a closed
    signal is never retried). That silently guaranteed most signals would
    never get a real WIN/LOSS outcome. Gating on match_time + a grace period
    instead ensures the match has actually had time to finish before we give
    up on real settlement and fall back to a CLV-only close.
    """
    now = datetime.now(timezone.utc)
    match_cutoff   = (now - timedelta(hours=SETTLEMENT_GRACE_H)).isoformat()
    scanned_cutoff = (now - timedelta(hours=AUDIT_LAG_H)).isoformat()
    rows: list[dict] = []
    try:
        res = (sb.table("signals")
               .select("*")
               .eq("status", "active")
               .lt("match_time", match_cutoff)
               .order("match_time", desc=False)
               .limit(100)
               .execute())
        rows.extend(res.data or [])
    except Exception as e:
        log.error("fetch_pending (match_time): %s", e)
    try:
        # Legacy rows with no match_time recorded — fall back to scan age.
        res2 = (sb.table("signals")
                .select("*")
                .eq("status", "active")
                .is_("match_time", "null")
                .lt("scanned_at", scanned_cutoff)
                .limit(100)
                .execute())
        rows.extend(res2.data or [])
    except Exception as e:
        log.error("fetch_pending (legacy scanned_at): %s", e)
    return rows


def _update_signal(sb, sig: dict, payload: dict) -> bool:
    """Écrit le résultat d'audit par un UPDATE en place. Rend True si la ligne
    est à jour.

    C'était un DELETE + INSERT jusqu'au 2026-08-27 (B1), sur la foi d'un « RLS
    blocks UPDATE outright » qui n'est plus vrai : la policy
    `service_role_update` existe depuis migrate_v9_3, vérifiée en base. Le
    détour exposait la ligne à une perte définitive entre les deux ordres et
    lui donnait un `id` neuf à chaque passage.

    On ne patche QUE `payload` : fusionner `sig` entier renvoyait à la base
    des colonnes qu'on n'avait pas lues pour les modifier — dont celles de
    closing line, qu'un autre job peut avoir posées entre-temps."""
    return update_signal_fields(sb, sig["id"], payload, optional_cols=_AUDIT_COLS)


def _past_expiry(sig: dict, now: datetime) -> bool:
    """True once `sig`'s match is old enough that a terminal 'closed'/'expired'
    is fair — i.e. retrying settlement on a later run is pointless.

    A signal with no usable match_time can't be dated, so it falls back to
    scan age; if neither parses we return True rather than keeping an
    undatable row active forever (run_engine.py's purge would drop it anyway).
    """
    for field, span in (("match_time", EXPIRE_AFTER_H),
                        ("scanned_at", EXPIRE_AFTER_H + SETTLEMENT_GRACE_H)):
        raw = sig.get(field) or ""
        if not raw:
            continue
        try:
            ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (now - ts) >= timedelta(hours=span)
    return True


def _age_h(sig: dict, now: datetime) -> float | None:
    """Heures écoulées depuis le coup d'envoi, ou None si indatable."""
    raw = sig.get("match_time") or ""
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (now - ts).total_seconds() / 3600.0


def _tsdb_encore_utile(sig: dict, now: datetime) -> bool:
    """Le repli TheSportsDB vaut-il encore une requête pour ce signal ?

    TheSportsDB a un budget JOURNALIER de 150 requêtes, et il est le dernier
    étage de la chaîne : tout signal qu'ESPN ne couvre pas y tombe. Comme un
    échec laisse la ligne `active` jusqu'à EXPIRE_AFTER_H (36 h), une poignée
    de matchs que personne ne peut régler le consommait ~6 fois chacun —
    150/150 dès 10:38 le 2026-09-03, puis deux `AUDIT STÉRILE` qui bloquaient
    le règlement de matchs parfaitement réglables.

    Une source qui n'a pas publié le score 12 h après le coup d'envoi ne le
    publiera pas au 6e essai. Au-delà, ESPN (large, 22/200 mesuré) continue
    seul jusqu'à l'expiration : on ne perd donc AUCUNE voie de règlement,
    seulement des requêtes gaspillées.

    Un signal indatable garde son repli : c'est le cas rare, et le refuser
    supprimerait une voie sur une simple absence de `match_time`.

    Un FANTÔME (`is_shadow`, < T-2h ou sport en ombre) ne le reçoit JAMAIS
    (2026-09-05). Mesuré depuis l'époque A6 : 137 lignes émises sur 198 sont
    des fantômes — exclus de l'apprentissage par construction, mais réglés
    comme les autres, donc sur le même budget de 150/jour qui saturait trois
    jours d'affilée pendant que des recommandés attendaient. Les voies
    gratuites (ESPN, LiveScore, MLB) continuent de les régler ; seule la
    ressource rare est réservée à ce que le système a réellement recommandé.
    """
    if sig.get("is_shadow"):
        return False
    age = _age_h(sig, now)
    return age is None or age < TSDB_RETRY_WINDOW_H


def prioriser(pending: list[dict]) -> list[dict]:
    """Les RECOMMANDÉS d'abord, les fantômes ensuite — chaque groupe dans
    l'ordre rendu par `fetch_pending` (coup d'envoi croissant). Tri stable.

    Le budget de règlement (`SETTLE_BUDGET`) est consommé dans l'ordre de la
    liste : un audit qui tombe sur 25 fantômes avant le premier recommandé
    laissait celui-ci `active` jusqu'au run suivant. Un pari que l'opérateur
    a joué vaut plus qu'une ligne de mesure."""
    return sorted(pending, key=lambda s: bool(s.get("is_shadow")))


def audit_one(sb, sig: dict, settle_calls: list, now: datetime) -> str:
    """
    Audit a single signal.
    Pass 1: settlement (real score) → 'settled'
    Pass 2: CLV only             → 'closed' or 'expired'
    Returns the new status string.
    """
    match  = sig["match"]
    now_iso = now.isoformat()

    # ── Pass 1 : Settlement via real score ───────────────────────────
    if settle_calls[0] > 0:
        settle_calls[0] -= 1
        if settle_signal(sb, sig, now_iso, tsdb_ok=_tsdb_encore_utile(sig, now)):
            return "settled"
        log.info("No score yet for %s — falling back to CLV audit", match)

    # A failed Pass 1 is NOT proof the score is unavailable : le plus souvent
    # « la source n'a pas ENCORE le score » (saisie en retard, statut non
    # terminé, issue indécidable). Only let a failure become terminal once the
    # match is old enough that retrying is genuinely pointless. Before
    # EXPIRE_AFTER_H, stay 'active' and let the next audit try again.
    if not _past_expiry(sig, now):
        log.info("RETRY LATER | %s — settlement failed, signal left active", match)
        return "skipped"

    # ── Pass 2 : CLV — depuis la closing line DÉJÀ CAPTURÉE ──────────
    # Plus aucun appel ici (2026-09-02). Les scans capturent la vraie ligne de
    # clôture sur les prix qu'ils téléchargent déjà (core/closing_line.py :
    # payload OddsAPI à l'arrêt, exchange Matchbook chaque tick) — colonne
    # closing_pinnacle_price. L'ancien oracle web-search « estimait » une cote
    # par LLM : une génération plausible, pas une observation, précisément le
    # défaut qui a mis MAX_ORACLE_DEFAULT à 0 le 2026-08-27.
    closing_price = float(sig.get("closing_pinnacle_price") or 0.0)
    if closing_price > 1.01:
        deja = sig.get("clv_pct_real")
        clv = float(deja) if deja is not None else round(
            (sig["xbet_odd"] / closing_price - 1) * 100, 2)
        status = "closed"
        log.info("CLV %+.2f%% %s | %s (closing %s)", clv, "✓" if clv >= 0 else "✗",
                 match, sig.get("closing_source") or "?")
    else:
        # PLUS DE PROXY (2026-09-09). On écrivait ici `xbet_odd / pinnacle_price`
        # — l'edge d'ENTRÉE — dans `clv_pct`, et le prix d'entrée dans
        # `closing_line`. Les deux mentaient : l'edge d'entrée est positif par
        # construction, et une « clôture » égale au prix d'ouverture n'a jamais
        # été observée. Un signal expiré sans capture n'a PAS de CLV ; il le dit
        # maintenant en restant NUL. Voir INCIDENTS.md « Le CLV du dashboard ».
        clv           = None
        closing_price = None
        status        = "expired"
        log.info("EXPIRED  | %s (aucune clôture capturée — CLV non mesuré)", match)

    ok = _update_signal(sb, sig, {
        "status":       status,
        "clv_pct":      float(clv) if clv is not None else None,
        "closing_line": float(closing_price) if closing_price else None,
        "closed_at":    now_iso,
    })
    if ok:
        log_to_ledger(sb, sig, float(clv) if clv is not None else None, status)
    else:
        log.error("Skipping ledger write for lost signal %s", sig["id"])
    return status


def fetch_closing_line_candidates(sb) -> list[dict]:
    """
    Active signals whose match kicks off within the next
    CLOSING_LINE_WINDOW_MIN minutes — the genuine "closing line" window, as
    opposed to core/settlement.py's entry-edge re-derivation (see
    sql/migrate_v9_5_learning_integrity.sql).

    Deliberately NOT filtered on `closing_pinnacle_price IS NULL`: a signal
    already carrying a price is still a candidate, so a later run — one
    closer to kickoff — can refine it. That refresh is what makes capture
    independent of GitHub's unreliable cron (see CLOSING_LINE_WINDOW_MIN).
    Staleness is enforced per-signal in capture_closing_lines().

    `match_time >= now` is load-bearing: once the match has started the
    exchange shows a live/in-play price, which is not a closing line.

    Sauf au tennis (2026-10-22) : son heure affichée est un « pas avant », et
    un signal reste candidat jusqu'à la fenêtre de jumeau du tennis APRÈS
    elle. Requête à part, pour que ces lignes ne prennent pas la place des
    matchs à venir sous `limit(100)`. C'est `capture_from_exchange` qui
    décide, sur l'heure de l'exchange, si le match est encore pré-match
    (voir core/closing_line._kickoff_de_cloture).
    """
    from core.match_reel import fenetre_jumeau_min
    now = datetime.now(timezone.utc)
    window_end = now + timedelta(minutes=CLOSING_LINE_WINDOW_MIN)
    try:
        res = (sb.table("signals")
               .select("*")
               .eq("status", "active")
               .gte("match_time", now.isoformat())
               .lte("match_time", window_end.isoformat())
               .limit(100)
               .execute())
        rows = list(res.data or [])
    except Exception as e:
        log.error("fetch_closing_line_candidates: %s", e)
        return []
    try:
        retard = timedelta(minutes=fenetre_jumeau_min("tennis"))
        res = (sb.table("signals")
               .select("*")
               .eq("status", "active")
               .eq("sport", "tennis")
               .gte("match_time", (now - retard).isoformat())
               .lt("match_time", now.isoformat())
               .limit(100)
               .execute())
        vus = {r.get("id") for r in rows}
        rows += [r for r in (res.data or []) if r.get("id") not in vus]
    except Exception as e:
        log.warning("fetch_closing_line_candidates (tennis en retard): %s", e)
    return rows


def _matches_from_signals(signals: list[dict]) -> list[dict]:
    """Pseudo-matchs pour `capture_from_exchange`, dérivés des signaux mêmes.

    Le chemin scan passe les matchs du slate ; ici, hors scan, les signaux
    portent déjà tout ce que l'appariement exige (les deux noms, le coup
    d'envoi, le match_id sous lequel les signaux se retrouvent). L'appariement
    flou vers l'exchange reste celui de `lookup_exchange` — candidat unique.
    """
    out = []
    for sig in signals:
        name = sig.get("match") or ""
        if " vs " not in name or not sig.get("match_id"):
            continue
        home, away = (p.strip() for p in name.split(" vs ", 1))
        out.append({"id": sig["match_id"], "match": name, "home": home,
                    "away": away, "sport": sig.get("sport") or "soccer",
                    "commence_time": sig.get("match_time") or ""})
    return out


def count_missed_closing_lines(sb) -> int:
    """Active signals whose kickoff has already passed with no closing price
    captured — i.e. signals nothing will ever be able to price again.

    Exists because the original bug was silent: the job found zero candidates
    and exited green for a month while capturing nothing.

    Counts every market, not just h2h. ⚠️ Ce compte est un STOCK, pas un
    flux : une ligne reste `active` après kickoff tant que le settlement ne
    l'a pas réglée, donc les mêmes signaux sont recomptés à chaque run — un
    chiffre stable qui revient n'est PAS « 4-5 pertes par scan ».

    ⚠️ CAUSES — la liste du 2026-09-02 disait « la voie exchange est h2h-only,
    donc les totals/spreads n'ont AUCUNE voie de capture ». C'EST FAUX depuis
    le 2026-09-08 : `core/closing_line.capture_from_exchange` lit l'échelle
    entière et retrouve la ligne exacte du pari. Mesuré le 2026-09-09 sur les
    lignes émises depuis le 09-08 : 6 captures sur 9 en totals/spreads, contre
    40 sur 146 avant. La docstring périmée a fait diagnostiquer à côté ce
    jour-là — d'où cet avertissement.

    Causes restantes, à confirmer maintenant que les logs de `PREDATOR.*`
    sortent enfin dans ce job (voir le bloc logger en tête de module) :
    (a) match sans cote d'exchange exploitable — le job de clôture n'interroge
        que Matchbook, là où le scan interroge AUSSI Smarkets en comblement :
        un match que seul Smarkets cote ne peut PAS être clôturé (asymétrie
        connue, non corrigée — coût Smarkets ≈ 100-130 req/passe pour 72 ticks
        par jour, à borner avant de le brancher) ;
    (b) signaux émis à moins de ~20 min du kickoff, nés après la dernière
        passe de capture ;
    (c) famine de settlement qui fait stagner le stock ;
    (d) ligne bougée entre l'entrée et la clôture (`LINEMOVE`) — refus
        VOULU : une autre ligne est un autre pari."""
    now = datetime.now(timezone.utc)
    try:
        res = (sb.table("signals")
               .select("id")
               .eq("status", "active")
               .is_("closing_pinnacle_price", "null")
               .lt("match_time", now.isoformat())
               .limit(500)
               .execute())
        return len(res.data or [])
    except Exception as e:
        log.warning("count_missed_closing_lines: %s — stock non compté", e)
        return 0


def capture_closing_lines(sb) -> int:
    """
    Capture la closing line des signaux à moins de CLOSING_LINE_WINDOW_MIN du
    coup d'envoi, depuis les prix d'EXCHANGE (Matchbook gratuit et illimité,
    Betfair retiré le 2026-09-09) — plus aucun oracle web-search (2026-09-02).

    C'était un LLM à qui l'on demandait « la cote Pinnacle » : une génération
    plausible, pas une observation (le motif exact de MAX_ORACLE_DEFAULT = 0,
    2026-08-27), payée sur les quotas Groq/Tavily supprimés depuis. Le chemin
    exchange existait déjà dans chaque scan (`core/closing_line.py::
    capture_from_exchange`, closing_source='exchange') ; ce job le rejoue hors
    scan pour les créneaux où le scheduler n'a pas livré de tick. Prix réels,
    même côté, mêmes gardes (DNB exigé au football, refus sinon).
    """
    now = datetime.now(timezone.utc)
    # h2h, totals et spreads (2026-09-08) : l'échelle des exchanges porte la
    # ligne, core/closing_line._exchange_line_close la retrouve ou refuse.
    candidates = [s for s in fetch_closing_line_candidates(sb)
                  if (s.get("market_key") or "") == "h2h"
                  or str(s.get("market_key") or "").startswith(("totals_", "spreads_"))]
    if not candidates:
        return 0
    matches = _matches_from_signals(candidates)
    if not matches:
        return 0

    from core.matchbook import fetch_matchbook_prices
    sports = sorted({m["sport"] for m in matches})
    hours = max(1, -(-CLOSING_LINE_WINDOW_MIN // 60))
    prices = fetch_matchbook_prices(sports=sports, hours_ahead=hours) or {}
    if not prices:
        log.info("CLOSING LINE — aucun prix d'exchange chargé (%d candidat(s))",
                 len(candidates))
        return 0
    return capture_from_exchange(sb, matches, prices, now=now)


def run_closing_lines():
    """Entry point for run_closing_line.py — independent of the
    settlement/CLV audit in run() below."""
    try:
        sb = get_db(write=True)
    except MissingCredentialsError as e:
        log.critical("%s", e)
        raise SystemExit(1)

    log.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    log.info("PAIM CLOSING LINE v9.5 — capturing real closing prices")
    n = capture_closing_lines(sb)
    log.info("Closing-line capture done: %d signal(s) updated", n)

    # A green run that captured nothing used to be indistinguishable from a
    # green run that had nothing to do — that is how this job stayed broken
    # for a month. Surface the signals it can no longer ever price.
    missed = count_missed_closing_lines(sb)
    if missed:
        # Libellé corrigé le 2026-09-02 : l'ancien accusait la cadence du
        # cron (« firing too rarely ») et ne parlait que de h2h — les deux
        # étaient faux et orientaient le diagnostic vers la mauvaise piste.
        # Voir la docstring de count_missed_closing_lines pour les causes.
        log.warning("CLOSING LINE — %d signal(s) actifs (tous marchés) passés "
                    "kickoff sans clôture. C'est un STOCK recompté à chaque "
                    "run, pas un flux : causes probables — ligne absente de "
                    "l'échelle exchange (LINEMOVE), match sans cote exchange "
                    "(CLOSE SKIP), émission née après la dernière passe de "
                    "capture, ou settlement en famine qui fait stagner ces "
                    "lignes en `active`.",
                    missed)
    log.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")



# ── Un audit stérile doit CRIER (2026-08-26) ──────────────────────────
# « Audit done: 0 settled | 0 closed | 0 expired | 52 skipped » sortait en
# log.info, le run GitHub était VERT, et rien n'alertait. La régression du
# 24 août (taux de résolution 65 % → 11 %) a donc vécu deux jours sans être
# vue. C'est la même panne que le job de closing line resté vert un mois en ne
# capturant rien : un travail nul est indiscernable d'un travail sans objet
# tant que personne ne dit la différence.
SETTLEMENT_STARVED_KEY = "settlement_starved_at"


def _signaler_audit_sterile(sb, counts: dict, total: int) -> None:
    """Alerte + marqueur en base quand un audit n'a RIEN pu régler.

    Le marqueur `meta.settlement_starved_at` sert à run_engine._purge_old_signals :
    tant qu'il est frais, la purge laisse aux signaux non réglés plus que les
    48 h habituelles. Sans cela, une panne de recherche ne retarde pas
    l'apprentissage — elle détruit l'échantillon, puisqu'un signal purgé part
    en `expired` et que learning_layer._clv_stats exclut ces lignes.
    """
    if counts.get("settled") or not total:
        return
    msg = (f"⚠️ *Audit stérile* — 0 signal réglé sur {total} éligibles "
           f"({counts.get('skipped', 0)} sautés).\n"
           "Les chemins de score sont probablement indisponibles : MLB statsapi, "
           "ESPN, LiveScore, 365scores, TheSportsDB. Chercher « score_sources » "
           "et « budget journalier atteint » dans le log du job.")
    # Alerte de problème technique : journal ET Telegram (décision opérateur
    # du 2026-10-29), texte brut.
    log.error("AUDIT STÉRILE — 0 réglé sur %d éligibles ; les signaux restent "
              "actifs et la purge est repoussée | %s", total, msg.replace("\n", " "))
    from core.telegram_bilan import envoyer
    envoyer(msg.replace("*", ""))
    try:
        sb.table("meta").upsert(
            {"key": SETTLEMENT_STARVED_KEY,
             "value": datetime.now(timezone.utc).isoformat(),
             "updated_at": datetime.now(timezone.utc).isoformat()},
            on_conflict="key").execute()
    except Exception as e:                                       # noqa: BLE001
        log.warning("marqueur %s: %s", SETTLEMENT_STARVED_KEY, e)


def _effacer_marqueur_sterile(sb) -> None:
    """Un audit qui règle quelque chose lève la famine."""
    try:
        sb.table("meta").delete().eq("key", SETTLEMENT_STARVED_KEY).execute()
    except Exception as e:                                       # noqa: BLE001
        # Resté posé, le marqueur repousserait la purge à tort : à voir.
        log.warning("effacement %s: %s", SETTLEMENT_STARVED_KEY, e)

def _relancer_expires(sb) -> dict:
    """Reprend un lot de lignes expirées (core/relance_expires.py). Rend son
    compte-rendu, {} si le lot n'a pas pu tourner.

    Import TARDIF et échec avalé : ce lot améliore un état déjà écrit, il ne
    doit jamais pouvoir faire échouer un audit qui a par ailleurs réglé des
    signaux.

    CE QUI A CHANGÉ LE 2026-09-17 : ses RÈGLEMENTS entrent maintenant dans le
    contrat de fin. Le 17/09 à 21:44, un audit avec UN seul éligible a réglé
    ce signal ici même — « SETTLE thesportsdb | Lotte Giants vs SSG Landers |
    1-4 » — puis a crié « AUDIT STÉRILE — 0 réglé sur 1 éligibles », envoyé
    son alerte Telegram et fini en ÉCHEC. Le run avait fait son travail, et
    disait le contraire : la chaîne de premier choix avait refusé TheSportsDB
    à ce signal (`_tsdb_encore_utile`, fenêtre de repli dépassée) et c'est ce
    lot-ci qui l'a réglé. Ses ÉCHECS, eux, restent hors du contrat : le lot
    contient par construction des lignes que personne ne peut régler, les
    compter peindrait chaque audit en rouge pour toujours.
    """
    try:
        from core.relance_expires import relancer
        faits = relancer(sb)
        # Le compte-rendu est ré-émis par le logger de CE module : celui de
        # `core.relance_expires` n'est pas configuré par run_audit.py, et sa
        # ligne de résumé n'apparaissait pas dans les logs Actions — une passe
        # qu'on ne voit pas travailler est une passe qu'on croit morte.
        log.info("RELANCE EXPIRÉS — %d signal(aux) et %d ligne(s) réglés | "
                 "%d sans score | %d marché indécidable | %d sans TheSportsDB | "
                 "%d sans date",
                 faits.get("signaux", 0), faits.get("ledger", 0),
                 faits.get("sans_score", 0), faits.get("indecidable", 0),
                 faits.get("sans_tsdb", 0), faits.get("sans_date", 0))
        return faits
    except Exception as e:                                       # noqa: BLE001
        log.warning("Relance des expirés: %s", e)
    return {}


def _apprendre_et_entretenir(sb) -> None:
    """Couche d'apprentissage, puis rétention de `meta` (clés datées de plus
    de 60 jours). À CHAQUE audit, vide compris. Ne fait jamais tomber l'audit."""
    log.info("--- Learning Layer ---")
    try:
        _learn(sb)
    except Exception as e:
        log.error("Learning layer: %s", e)
    from core.meta_retention import purger as _purger_meta
    _purger_meta(sb)


def _telegram_de_l_audit(sb, debut) -> None:
    """Les deux messages Telegram de l'audit (décision opérateur 2026-10-29) :
    les résultats réglés pendant CE passage, puis le bilan de la veille au
    premier audit du matin. Ne fait jamais tomber l'audit."""
    from core.telegram_bilan import annoncer_bilan_veille, annoncer_resultats
    try:
        n = annoncer_resultats(sb, debut)
        log.info("Telegram : %d résultat(s) annoncé(s)", n)
        if annoncer_bilan_veille(sb):
            log.info("Telegram : bilan de la veille envoyé")
    except Exception as e:                                       # noqa: BLE001
        log.warning("Telegram de l'audit : %s", e)


def run():
    # This module only ever deletes/inserts/upserts, it never serves public
    # reads — write=True fails fast and loud if SUPABASE_SERVICE_KEY is
    # missing or resolves to the wrong role, instead of silently falling
    # back to the anon key and failing every write downstream with RLS 42501.
    try:
        sb = get_db(write=True)
    except MissingCredentialsError as e:
        log.critical("%s", e)
        raise SystemExit(1)

    debut_audit = datetime.now(timezone.utc)
    remettre_requetes_a_zero()
    pending = prioriser(fetch_pending(sb))
    fantomes = sum(1 for s in pending if s.get("is_shadow"))
    log.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    log.info("PAIM AUDIT v8.5 — %d signals pending (%d recommandés servis d'abord, "
             "%d fantômes ensuite, sans TheSportsDB)",
             len(pending), len(pending) - fantomes, fantomes)

    if not pending:
        log.info("Nothing to audit.")
        # Rien de frais à régler ne veut pas dire rien à faire : les lignes
        # EXPIRÉES attendent toujours leur score. Un audit à vide est même le
        # meilleur moment pour les reprendre — tout le budget est disponible.
        # Aucun verdict de fin ici : sans éligible frais, il n'y a rien à
        # juger, et les ÉCHECS de ce lot ne font pas un run stérile (son lot
        # contient des lignes que personne ne peut régler). Le trou théorique
        # — sources mortes ET émission fermée, donc plus aucun éligible frais
        # pendant 36 h — est couvert par l'alerte de CONTENU du scan
        # (run_engine, 2026-09-10), pas par ce contrat.
        _relancer_expires(sb)
        _telegram_de_l_audit(sb, debut_audit)
        # L'APPRENTISSAGE TOURNE AUSSI SUR UN AUDIT VIDE (2026-10-29). Il sortait
        # ici avant `_learn` : un seuil corrigé (règle sans cliquet, déployée à
        # midi) attendait le prochain audit AVEC un pari à régler — 13:40 vide,
        # rien appris depuis 04:31. Le ledger a pu changer sans pari en attente
        # (relance des expirés, corrections de données).
        _apprendre_et_entretenir(sb)
        log.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        return

    now = datetime.now(timezone.utc)
    settle_budget = [SETTLE_BUDGET]
    counts = {"settled": 0, "closed": 0, "expired": 0, "skipped": 0}
    # Requêtes de score et lignes en exception de la phase des RECOMMANDÉS
    # (servis d'abord, `prioriser`) : seules elles jugent le verdict de
    # stérilité, voir plus bas.
    requetes_recommandes = None
    erreurs_recommandes = 0

    for sig in pending:
        if requetes_recommandes is None and sig.get("is_shadow"):
            requetes_recommandes = requetes_du_run()
        # Une ligne malade (xbet_odd NULL, réponse de source mal formée) ne
        # tue plus l'audit : sans ce garde, l'exception sautait la relance,
        # l'apprentissage, Telegram et le contrat de fin, et la ligne restée
        # `active` refaisait tomber chaque audit suivant.
        try:
            status = audit_one(sb, sig, settle_budget, now)
        except Exception as e:                                   # noqa: BLE001
            log.warning("AUDIT — signal %s (%s) sauté : %s: %s", sig.get("id"),
                        sig.get("match"), type(e).__name__, e)
            status = "skipped"
            if not sig.get("is_shadow"):
                erreurs_recommandes += 1
        counts[status] = counts.get(status, 0) + 1
    if requetes_recommandes is None:
        requetes_recommandes = requetes_du_run()

    log.info("Audit done: %d settled | %d closed | %d expired | %d skipped",
             counts["settled"], counts["closed"], counts["expired"], counts["skipped"])

    # ÉLIGIBLES AU SENS DU CONTRAT = les RECOMMANDÉS en attente (2026-09-06).
    # Un fantôme est réglé « si une voie gratuite l'a » : TheSportsDB lui est
    # refusé par construction (`_tsdb_encore_utile`), donc un fantôme seul
    # sans score n'est pas une contradiction interne, c'est le fonctionnement
    # documenté. Le 06/09, un fantôme chilien sans score sur aucune voie a
    # peint deux audits en rouge (« 0 réglé sur 1 éligibles ») et envoyé deux
    # alertes Telegram — un faux rouge qui aurait masqué un vrai stérile
    # jusqu'à son expiration. Les fantômes RÉGLÉS, eux, comptent toujours dans
    # `settled` : s'ils passent, les sources répondent, et un recommandé sans
    # score au milieu n'est pas une panne.
    recommandes = len(pending) - fantomes
    log.info("Settlement: %d/%d lookups used",
             SETTLE_BUDGET - settle_budget[0], SETTLE_BUDGET)

    # RELANCE DES EXPIRÉS — ICI et pas plus haut. Ce lot reprend les lignes
    # `expired`/`closed` restées sans score, mais APRÈS le settlement frais :
    # les budgets des sources sont partagés et un signal du jour vaut plus
    # qu'un match d'il y a deux semaines.
    faits = _relancer_expires(sb) or {}

    # LE VERDICT DE STÉRILITÉ SE POSE ICI, après la relance : ses règlements
    # sont des règlements du RUN (voir _relancer_expires, 2026-09-17). Avant,
    # l'alerte Telegram partait AVANT que ce lot ait eu sa chance — le 17/09 à
    # 21:44, elle est partie pour un signal que le même run venait de régler.
    regles_du_run = (counts["settled"] + faits.get("signaux", 0)
                     + faits.get("ledger", 0))
    # « 0 réglé » n'est une PANNE que si les sources ont pu manquer. Seul cas
    # exempté, et PROUVÉ : au moins une réponse obtenue, zéro requête en échec
    # (réseau, HTTP, budget) et aucune ligne tombée en exception. Le
    # 2026-12-03, six audits de suite sont sortis rouges, alerte Telegram
    # comprise, sur deux recommandés que LiveScore et 365scores rendaient
    # bien — mais en double ou sous un alias ambigu. Dans le doute, stérile.
    #
    # Comptés sur la phase des RECOMMANDÉS seulement (2026-12-13). Un échec
    # pendant un fantôme ou pendant la relance survient APRÈS les recherches
    # des recommandés : il ne peut ni les avoir privées d'une source, ni
    # avoir laissé un cache vide sous leurs pieds. Le compter peignait en
    # rouge un audit dont les recommandés avaient bien été servis (365scores
    # dépasse son délai sur 16 % des audits, mesuré du 13/11 au 13/12). Un
    # échec PENDANT un recommandé reste rouge : la source en panne était
    # peut-être celle qui l'aurait réglé.
    requetes = requetes_recommandes
    sources_ont_repondu = (requetes["reponses"] >= 1 and requetes["echecs"] == 0
                           and erreurs_recommandes == 0)
    hors_recommandes = requetes_du_run()["echecs"] - requetes["echecs"]
    if regles_du_run:
        _effacer_marqueur_sterile(sb)
    elif recommandes and sources_ont_repondu:
        log.warning("0 réglé sur %d éligible(s) — les sources ont répondu (%d réponses, "
                    "0 échec) : lignes non réglables par nom, pas une panne%s",
                    recommandes, requetes["reponses"],
                    f" ({hors_recommandes} échec(s) après eux, fantômes ou relance, "
                    f"sans effet sur ce verdict)" if hors_recommandes else "")
    elif recommandes:
        _signaler_audit_sterile(sb, counts, recommandes)
    else:
        log.info("0 réglé sur %d fantôme(s) seuls en attente — voies gratuites "
                 "seulement, pas un audit stérile", len(pending))

    _telegram_de_l_audit(sb, debut_audit)

    _apprendre_et_entretenir(sb)

    log.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    # CONTRAT DE FIN (B5). La troisième condition du contrat — « settlement
    # éligible ET 0 réglé » — vit ICI et non dans `run_engine.run()`, qui ne
    # règle rien : le settlement appartient à ce module, appelé par
    # `run_audit.py`. Le demander au moteur de scan aurait produit un garde
    # incapable d'observer ce qu'il prétend garder.
    #
    # L'alerte Telegram de `_signaler_audit_sterile` existait déjà depuis le
    # 2026-08-26 ; c'est le CODE DE SORTIE qui manquait. « 0 settled | 52
    # skipped » est resté vert deux jours entiers, du 24 au 26 août, pendant
    # que les deux quotas de recherche étaient à terre.
    #
    # Le verdict est posé APRÈS la couche d'apprentissage, à dessein : un
    # audit stérile doit quand même avoir tenté d'apprendre de ce qu'il a, et
    # sortir avant le priverait de ce tour-là.
    _terminer_run(verdict_de_fin(settlement_eligible=recommandes,
                                 settlement_regles=regles_du_run,
                                 settlement_sources_ont_repondu=sources_ont_repondu),
                  contexte="audit")
