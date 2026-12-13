"""
run_engine.py — PREDATOR PAIM — Hunter Multi-Sport + Portfolio Balancer
Markets: h2h (NBA/Tennis) | spreads (NBA/Soccer) | totals (all)
Sharp filter: Prob. Sharp (Power devigged, see core/math_engine.py) >= threshold per market type
Pipeline: OddsAPI → sources gratuites (odds-api.io/titan007/Matchbook) → AH0.0/ML/PS/OU → Edge → Balancer → Supabase
All timestamps : UTC/GMT — no local-time contamination.
"""
import hashlib
import json
import logging
import os
import re
import time
import signal
import traceback
from datetime import datetime, timedelta, timezone

import requests
from dotenv import load_dotenv

from core.db import (get_db, MissingCredentialsError,
                     log_to_ledger as _log_to_ledger,
                     is_unique_violation as _is_unique_violation)
from core.harvester import echecs_recolte, fetch_matches
from core.telegram_bilan import (lire_encore_jouables as _lire_encore_jouables,
                                 section_encore_jouables)
from core.closing_line import (capture_from_exchange, capture_from_scan,
                               reset_causes as _reset_causes_closing,
                               persister_causes as _persister_causes_closing)
from core.matchbook import fetch_matchbook_prices
from core.smarkets import fetch_smarkets_prices
# Appariement slate ↔ exchange : déplacé dans core/ le 2026-08-26 pour que
# core/closing_line.py puisse s'en servir sans importer la racine.
from core.exchange_match import (candidat_proche as _candidat_proche,
                                 lookup_exchange as _lookup_exchange,
                                 combler as _combler_exchange,
                                 nom_probable as _nom_probable,
                                 preparer_candidats as _preparer_candidats)
from core.odds_api_io import (declarer_ligues_exclues as _declarer_ligues_exclues,
                              declarer_prix_exchange as _declarer_prix_exchange,
                              evenement_io as _evenement_io,
                              fetch_all as _odds_api_io_all,
                              relire_prix as _io_relire)
from core.titan007 import fetch_matches as _titan007_fetch
from core.math_engine import (to_binary, devig_bounds, corriger_domicile, corriger_favori, is_round_number_line, devig as _devig,
                              dnb_leg_split as _dnb_leg_split,
                              executable_price as _prix_executable,
                              nul_cote as _nul_cote)
from core.tax_engine import optimal_stake_fraction as _optimal_stake_fraction
from core.learning_layer import (_PLAYABLE_MIN_MINUTES, _PLAYABLE_MAX_MINUTES,
                                 _TRANCHE_COURTE_MAX_MINUTES, dans_bande_cote)
from core.paim_engine import section_jeunes as _section_jeunes, ligne_en_quart as _ligne_en_quart
from core.match_reel import (coup_d_envoi as _coup_d_envoi,
                             fenetre_jumeau_min as _fenetre_jumeau_min,
                             meme_match_reel as _meme_match_reel)
from core.source_adapter import league_key as _league_key, ligue_exclue as _ligue_exclue
from core.source_adapter import (LIGUES_EXCLUES_META_KEY, RAISON_PRESAISON_NBA as _RAISON_PRESAISON_NBA,
                                 ligue_nba as _ligue_nba, motifs_ligues as _motifs_ligues,
                                 presaison_nba_par_libelle as _presaison_nba_par_libelle)
from core.score_sources import livescore_connait as _livescore_connait
from core.score_sources import SPORTS_SANS_ESPN as _SPORTS_SANS_ESPN
from core.score_sources import saison_espn as _saison_espn, ESPN_PRESAISON as _ESPN_PRESAISON
from core.score_sources import (fixtures_espn as _fixtures_espn, fixture_connue as _fixture_connue,
                                sports_reglables as _sports_reglables)
from core.odds_api import (SPORT_KEYS, LIGUES_SUSPENDUES as _LIGUES_SUSPENDUES,
                           fetch_odds, pool_status as _odds_pool_status,
                           pool_counters as _odds_pool_counters,
                           pool_totals as _odds_pool_totals,
                           pool_total_remaining as _odds_pool_total_remaining,
                           sharp_sans_execution as _oddsapi_sharp_sans_execution,
                           acheter_sharp_differe as _oddsapi_acheter_sharp_differe,
                           sports_au_perimetre as _sports_au_perimetre)
from core.scan_windows import (SpendPolicy as _SpendPolicy,
                               days_until_reset as _odds_days_until_reset,
                               daily_allowance as _odds_daily_allowance,
                               weekday_relative as _odds_weekday_relative,
                               motif_sans_execution as _motif_sans_execution,
                               valeur_execution as _valeur_execution)
from core.constants import CLOSING_LINE_WINDOW_MIN as _CLOSING_LINE_WINDOW_MIN
from core.run_contract import terminer as _terminer_run, verdict_de_fin
from core.learning_layer import load_thresholds as _load_thresholds
from core.learning_layer import load_segment_thresholds as _load_segment_thresholds
from core.learning_layer import load_edge_ceilings as _load_edge_ceilings
from core.learning_layer import load_odds_ceilings as _load_odds_ceilings
from core.paim_engine import (
    compute_alpha, MIN_EDGE,
    market_label, SHARP_PROB_BY_MARKET, calculate_consensus_price,
    correlation_group as _correlation_group, resolve_selection_side,
)
from core.constants import ELITE_EDGE as _ELITE_EDGE, SOCCER_ELITE_EDGE as _SOCCER_ELITE_EDGE, BASKETBALL_ELITE_EDGE as _BASKETBALL_ELITE_EDGE, risk_flag as _risk_flag, SUSPECT_EDGE as _SUSPECT_EDGE, KELLY_FRACTION as _KELLY_FRACTION, AH0_VALUE_THRESHOLD as _AH0_VALUE_THRESHOLD, PURGE_EDGE_FLOOR as _PURGE_EDGE_FLOOR, MLB_LINEUP_WINDOW_H as _MLB_LINEUP_WINDOW_H, PUSH_PROB_ROUND_LINE as _PUSH_PROB_ROUND_LINE, TAX_RATE as _TAX_RATE, EV_EDGE_FLOOR as _EV_EDGE_FLOOR, REFUS_DE_JUSTESSE as _REFUS_DE_JUSTESSE, REFUS_MARGE_PTS as _REFUS_MARGE_PTS, REFUS_MAX_PAR_SCAN as _REFUS_MAX_PAR_SCAN, RAISON_SOUS_SEUIL as _RAISON_SOUS_SEUIL, RAISON_PIRE_CAS as _RAISON_PIRE_CAS, RAISONS_REFUS_DE_JUSTESSE as _RAISONS_REFUS, RETIRED_SPORTS as _RETIRED_SPORTS, EXCHANGE_DIVERGENCE_PTS as _EXCHANGE_DIVERGENCE_DEFAULT
import core.risk_manager as _risk_manager

load_dotenv()

# ── DEUX modes de scan (2026-09-03) : `standard` (scan complet, ODDS_API=1
# posé par scripts/ci_scan_mode.py) et `reprice` (REPRICE=1, tick horaire
# gratuit). Les drapeaux DEEP_SCAN / GOLDEN_HOUR / GUERRILLA ont été
# SUPPRIMÉS avec leurs modes — voir INCIDENTS.md « Cinq modes de scan, deux
# qui servent ». Un ancien workflow qui les poserait est simplement ignoré.

# ── OddsAPI DÉCLARÉ OBSOLÈTE — décision opérateur du 2026-08-26 ──────
# Predator ne s'appuie plus sur une source de cotes PAYANTE. Le Tier 1 est
# éteint par défaut : chaque scan part directement sur les sources gratuites
# (odds-api.io, titan007, Matchbook, harvest soft).
#
# POURQUOI un interrupteur plutôt qu'une suppression : `core/odds_api.py`
# n'est pas qu'une source, c'est aussi le VOCABULAIRE des sports — ses
# `SPORT_KEYS` sont les valeurs écrites dans `signals.sport` et relues par
# `api/index.py`. L'arracher casserait l'invariant des sport-keys (4 fichiers
# synchrones, cf. AUDIT.md §2) pour supprimer du code qui ne coûte plus rien
# une fois qu'on ne l'appelle plus.
#
# CE QUI MEURT AVEC LUI, en clair : les sports qu'AUCUNE source gratuite ne
# price (MMA/boxe, NFL, NCAAF, LdC/UEL, Euroleague, tennis par clés
# dynamiques) n'émettront plus rien, et la capture closing-line « en
# stop » sur le payload payant s'arrête — seul `run_closing_line.py` la
# fait encore. C'est le prix assumé de la sortie du payant.
#
# Réactivation explicite, sans autre changement : ODDS_API=1
#
# RALLUMÉ le 2026-09-01 (décision opérateur, nouvelle clé dans le pool) : le
# flag est posé par scripts/ci_scan_mode.py::TIER1_ENV pour `standard`
# seulement ; la dépense est bornée par le rythme mensuel (core/scan_windows,
# _build_spend_policy), sur 8 ticks/jour. Le DÉFAUT reste 0 — verrouillé par tests/test_oddsapi_obsolete.py —
# pour qu'un `python run_engine.py` local ou un futur workflow ne dépense
# jamais un crédit sans l'avoir demandé.
ODDS_API_ENABLED = os.environ.get("ODDS_API", "0") == "1"
REPRICE      = os.environ.get("REPRICE",     "0") == "1"  # Matchbook seul vs slate soft en cache — zéro source payante
DEBUG_MODE   = os.environ.get("PREDATOR_DEBUG", "0") == "1"

# ── Mode FANTÔME — segments mesurés mais plus recommandés ────────────
#
# Un segment fantôme continue d'être scanné, persisté en base, réglé et
# appris ; il ne part simplement plus sur Telegram. C'est exactement ce que
# fait déjà le disjoncteur par sport plus bas (voir le bloc « Per-sport
# circuit breaker ») — même mécanisme, mais décidé par la mesure et non par
# une série noire passagère.
#
# POURQUOI ces deux-là — mesuré le 2026-08-04 sur ai_learning_ledger, 182
# paris réglés, après exclusion des lignes à match_time passé (voir le garde
# « MATCH PASSÉ » dans _emit) :
#
#   golden_hour (T-2h) : 67 paris, 39% de réussite pour 54,5% requis,
#                        ROI -29,2%, p=0,007. Écart avec la tranche 2-24h
#                        significatif (Fisher p=0,0098).
#   baseball           : 48 paris, 42% pour 56,5% requis, ROI -26,8%,
#                        p=0,027 — non établi après correction pour les 4
#                        sports testés (0,11), d'où le fantôme plutôt que le
#                        retrait sec : on cesse de miser sans cesser d'apprendre.
#
# Le fantôme est préféré à la coupure PARCE QU'il préserve l'information :
# couper le cron arrêterait aussi la collecte, et on ne saurait jamais si le
# segment se redresse. Pour lever un fantôme, retirer l'entrée ici et
# refaire l'analyse par tranche — la comparaison reste valide, les lignes
# ayant continué d'être réglées normalement.
#
# ATTENTION pour toute analyse ultérieure du ledger : ces paris sont en base
# comme les autres et RIEN ne les distingue au niveau de la ligne (pas de
# colonne dédiée, cohérent avec le disjoncteur existant). Les isoler = filtrer
# sur le segment ET sur created_at >= 2026-08-04.
#
# PRÉCISION AJOUTÉE LE 2026-08-06 — « sans cesser d'apprendre » ne vaut plus
# pour les SEUILS. core/learning_layer.py ne calcule désormais les planchers
# que sur la zone jouable (2-24h avant le coup d'envoi, voir playable_rows) :
# les paris golden_hour continuent d'être persistés, réglés et archivés au
# ledger, mais ils ne pèsent plus sur threshold_<sport>. C'était le point : ils
# faisaient monter les planchers de sports rentables à cause de pertes que le
# système ne prend plus. La collecte reste donc intacte pour une décision
# manuelle de réouverture — c'est exactement ce qui a permis de mesurer ce
# segment — mais l'ajustement automatique, lui, ne les voit plus.
# Fantôme baseball LEVÉ le 2026-09-01 (décision opérateur) : la mesure du
# 2026-08-04 (48 paris, 42 % pour 56,5 % requis) datait de l'ancien moteur,
# avant la refonte EV du 2026-08-22 — elle ne disait rien du moteur actuel.
# La réévaluation promise (« après 30 réglés post-CALIBRATION_EPOCH ») a été
# FAITE le 2026-09-17 : 14-16 (46,7 %) sur exactement 30 réglés recommandés
# et jouables, pour un point mort à 53 % → −3,56 u en mise plate, la perte
# concentrée sur totals_under (5-11, −6,13 u). Deux moteurs différents, deux
# échantillons, le même verdict. Fantôme REMIS, et
# les trois ligues retirées du scan payant (core.odds_api.LIGUES_RETIREES,
# ~14 crédits/jour rendus au Big 5).
#
# Le fantôme reste NÉCESSAIRE en plus du retrait des clés : les sources soft
# (odds-api.io, Smarkets) peuvent encore présenter un match de baseball, et
# sans cette ligne il redeviendrait recommandable sans qu'on l'ait décidé.
# Il n'efface rien : les signaux continuent d'être persistés, réglés (MLB
# statsapi) et VISIBLES dans les vues — contrairement à RETIRED_SPORTS, qui
# les ferait disparaître de /perf (core/perf_view.py) et cacherait la perte
# qu'on vient de mesurer. Réouverture : instruction opérateur.
# SHADOW_GOLDEN_HOUR n'est pas concerné.
SHADOW_SPORTS: set[str] = {"baseball"}
SHADOW_GOLDEN_HOUR = True
# Exception à SHADOW_GOLDEN_HOUR, DÉCISION OPÉRATEUR du 2026-09-27 : un signal
# sous T-2h dont la cote exécutable tombe dans la bande 1,50-1,75
# (core.learning_layer.dans_bande_cote) est RECOMMANDÉ au lieu d'être fantôme —
# un ajout aux paris existants, que l'opérateur choisit de jouer ou non.
# Mesure qui l'a motivée : bande sous T-2h 21-9 depuis A6, lue parmi cinq
# bandes après coup (hypothèse, pas preuve — voir le bloc BANDE_COTE_* et
# INCIDENTS.md « 60 % n'est pas un plafond »). Ne s'applique ni à
# SHADOW_SPORTS ni au-delà de T-24h. Retrait : instruction opérateur.
BANDE_COTE_PROPOSEE = True

# Basket : parier APRÈS les annonces d'effectif (2026-10-23, plan approuvé par
# l'opérateur). Un signal basket à plus de BASKET_AVANT_EFFECTIFS_MIN du coup
# d'envoi est fantôme `basket_avant_effectifs` : persisté, réglé, mesuré, pas
# envoyé. Un scan ultérieur à T-2..6h qui le revoit avec un edge le PROMEUT
# recommandé (_save) — raison de fantôme réversible (_RAISONS_PROMOUVABLES).
# Mesure (zone 2-24h, époque A6, mise plate, hors taxe) : basket 6-24h, 5
# gagnés pour 10,8 annoncés par sharp_prob (z −2,68, n=19), dérive sharp
# −3,9 pts contre nous ; basket 2-6h, 7 pour 8,0 (z −0,54), dérive +0,4 ; foot
# 6-24h, 89 pour 88,7. Au basket, blessés et repos s'annoncent dans les
# dernières heures : un Pinnacle à T-10h ne les contient pas. La preuve forte
# vient de la présaison (coupée le 10-09) ; saison régulière 6-24h n=7, non
# démontrée — d'où le fantôme plutôt que le retrait.
# Réouverture, fixée d'avance : 30 fantômes de saison régulière réglés à
# 6-24h, dérive moyenne ≥ 0 et z ≥ −1 depuis le prix d'OUVERTURE
# (sql/migrate_v10_21, lu par learning_layer.calibration_stats). Instruction
# opérateur requise pour lever.
BASKET_AVANT_EFFECTIFS_MIN = _TRANCHE_COURTE_MAX_MINUTES   # 360 — la mesure coupe au même endroit
BASKET_SPORTS_EFFECTIFS = frozenset({"basketball", "euroleague_basketball"})

# NBA ROUVERTE au-delà de T-6h (2026-12-01, instruction opérateur « rouvre »).
# Le critère fixé d'avance ci-dessus est rempli sur la saison régulière :
# 87 fantômes `basket_avant_effectifs` NBA réglés (signaux du 10-23 au 12-01),
# 50-37, +10,72 u à mise plate, 50 gagnés pour 46,1 annoncés depuis
# l'ouverture (z +0,85), dérive depuis l'ouverture +0,35 % — lu par
# learning_layer.calibration_stats, pas recalculé à la main. Le 11-17 il ne
# l'était pas (n=38, dérive −0,66 %). Pendant ce temps la fenêtre 2-6h
# n'envoyait presque rien de ce qui avait été vu tôt : 9 promus sur 96.
# NBA de SAISON RÉGULIÈRE seule (_nba_rouverte) : l'Euroleague reste retenue
# (n=8, dérive −4,92 %), tout autre libellé « basketball » aussi, et la
# présaison — d'où vient la preuve de 10-23 — ne se rouvre pas par ce drapeau.
# Marge MINCE (48 % de lignes à dérive positive, Wilson [47–67] pour un point
# mort à 51,3 %). REVUE le 2027-01-31, ou à 60 NBA envoyés réglés en 6-24h —
# z < −1 ou dérive < 0 depuis l'ouverture (ligne « calibration » 6-24h du
# rapport hebdo) → proposer de refermer. Refermer = False, sur instruction.
NBA_AVANT_EFFECTIFS_ROUVERTE = True

# NBA SUSPENDUE (2026-12-04, instruction opérateur « suspendre NBA pour 1 mois
# car il perd toujours trop… demander réactivation le 2 janvier 2027 », règle
# 11). La décision, sa mesure et sa date vivent en UN endroit,
# core.odds_api.LIGUES_SUSPENDUES, qui coupe l'achat OddsAPI ; ce drapeau en
# est DÉRIVÉ (règle 6) et tient l'autre moitié : un signal NBA qu'une source
# gratuite présenterait encore, et que rien d'autre n'écarte, est fantôme
# `nba_suspendue` — persisté, réglé, mesuré, PAS envoyé (même raison d'être
# que le fantôme du baseball après le retrait de ses clés). Il passe APRÈS
# toutes les autres raisons (_shadow_reason) : ses lignes sont exactement
# « ce qui serait parti », la mesure à lire le jour de la revue.
# Ce qui ne change pas : un pari NBA déjà envoyé reste recommandé (drapeau
# figé à la première insertion) et se règle comme avant ; l'Euroleague n'est
# pas concernée ; NBA_AVANT_EFFECTIFS_ROUVERTE garde sa valeur pour le retour.
# Réactivation : retirer la ligne de LIGUES_SUSPENDUES, sur instruction — les
# fantômes `nba_suspendue` encore actifs sont alors promus au scan suivant.
NBA_SUSPENDUE = "basketball_nba" in _LIGUES_SUSPENDUES

# ── Global Timeout Handler (Safety Net) ──────────────────────────────
# Prevents Engine from hanging GitHub Actions (5+ min on Tier 2/3 fallback)
# Installed inside run() (not here at module level) — signal.signal() only
# works in the main thread of the main interpreter; a module-level call
# raised ValueError the instant anything imported run_engine from a worker
# thread (a test runner, a dashboard route off the request thread, etc),
# before a single line of run()'s actual logic ever executed. See
# tests/test_run_engine_import.py.
from core.constants import GLOBAL_TIMEOUT, SCAN_TIMEOUTS
# Second book d'exécution (2026-09-08) : le bloc 1X2 d'UN book, le book de
# chaque côté d'un barreau — voir core/execution_books.py.
from core.execution_books import (book_du_cote, choisir_bloc_h2h, prix_reference,
                                  avertissement_hors_reference,
                                  retirer_temps_reglementaire, MEILLEUR_PRIX_MARCHES,
                                  famille_de_marche, reference_cote_le_match)

_budget_arme = GLOBAL_TIMEOUT      # renseigné par _arm_global_timeout, pour le message


class EngineTimeout(BaseException):
    """Le budget de temps du run est épuisé. Dérive de BaseException, PAS
    d'Exception : le moteur est truffé d'`except Exception` « jamais
    bloquants » (sources, IA, alias), et `core.net` retente sur TimeoutError
    comme sur une erreur réseau transitoire. Le 2026-08-28 15:50:56 le filet
    golden (600 s) a bien levé — et le run a continué 7 min de plus, avalé par
    la boucle d'alias IA, sous le verrou d'écriture. Un timeout qu'on peut
    attraper par accident n'est pas un timeout."""


def _timeout_handler(signum, frame):
    log.error("TIMEOUT: Engine exceeded %d seconds — exiting gracefully", _budget_arme)
    raise EngineTimeout(f"Global timeout ({_budget_arme}s) exceeded")


def _mode_courant() -> str:
    """La clé de mode : `reprice` si REPRICE=1, sinon `standard`.

    Une seule fonction pour le dire — `run()` et `_arm_global_timeout` la
    lisent tous deux plutôt que de recopier la règle : une règle en double
    finit toujours par diverger, c'est la panne la plus fréquente de ce dépôt.
    """
    return "reprice" if REPRICE else "standard"


def _arm_global_timeout(mode: str | None = None) -> int:
    """Filet SIGALRM au mieux, dimensionné sur le MODE (D3).

    Une valeur unique de 540 s servait autrefois tous les modes : neuf fois
    la médiane d'un tick horaire, et moins que la durée normale d'un scan
    complet — 32990495899 est mort dessus en toutes lettres. Voir
    `core.constants.SCAN_TIMEOUTS` pour les mesures.

    Se dégrade en silence (avertissement, moteur sans borne dure) plutôt que
    de planter, sur les deux échecs documentés de `signal` : AttributeError
    (pas de SIGALRM — Windows) ou ValueError (pas le thread principal).

    Rend le budget effectivement armé, pour que l'appelant puisse le
    journaliser — un filet dont personne ne connaît la taille ne s'explique
    pas quand il se déclenche.
    """
    global _budget_arme
    _budget_arme = SCAN_TIMEOUTS.get(mode or _mode_courant(), GLOBAL_TIMEOUT)
    try:
        signal.signal(signal.SIGALRM, _timeout_handler)
        signal.alarm(_budget_arme)
    except (AttributeError, ValueError) as e:
        log.warning("Global timeout not installed (%s) — running without a hard timeout", e)
    return _budget_arme

# ── UTC logger ────────────────────────────────────────────────────────
_fmt = logging.Formatter(
    fmt="%(asctime)s UTC | %(levelname)-7s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
_fmt.converter = time.gmtime          # Force UTC — ignore server local time
_handler = logging.StreamHandler()
_handler.setFormatter(_fmt)
log = logging.getLogger("PREDATOR")
log.setLevel(logging.DEBUG if DEBUG_MODE else logging.INFO)
log.addHandler(_handler)
log.propagate = False

if DEBUG_MODE:
    log.debug("DEBUG MODE ENABLED — verbose logging active")

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT  = os.environ.get("TELEGRAM_CHAT_ID")

ELITE_EDGE  = _ELITE_EDGE   # % — send Telegram alert (from core.constants)
_MAJOR_SPORTS = {"soccer", "basketball", "hockey", "baseball", "rugbyleague", "aussierules",
                 "americanfootball", "euroleague_basketball",   # Phase 2 : cap SUSPECT appliqué
                 "college_football"}                            # Phase 3 : marché liquide, un edge > 10 % = prix mal apparié

# Plafonds d'edge appris, par sport — rempli par run() depuis `meta`, lu par
# _emit(). Vide = aucun plafond appris, les bornes globales de constants.py
# s'appliquent seules.
_EDGE_CEILINGS: dict[str, float] = {}

# Plafonds de COTE appris. Ne s'activent que sur une bande PROUVÉE perdante
# (borne haute de Wilson sous le seuil de rentabilité) — au 2026-08-02 aucune
# ne l'était, donc ce dict reste vide et rien ne change.
_ODDS_CEILINGS: dict[str, float] = {}

# 50 événements par scan complet. (Le mode `deep` à 100 événements a été
# supprimé le 2026-09-03 : même fenêtre de 24 h, jamais de mesure de rendement.)
MAX_MATCHES = 50

# TTL du slate soft photographié par les scans complets pour le mode REPRICE.
# Au-delà, le prix soft est trop vieux pour prétendre être jouable : on
# préfère un tick REPRICE muet à un edge calculé contre une cote fantôme.
from core.constants import (SOFT_SLATE_TTL_H as _SOFT_SLATE_TTL_H, RELECTURE_AVANT_ENVOI as _RELECTURE_AVANT_ENVOI,
                            RELECTURE_APPLIQUEE as _RELECTURE_APPLIQUEE, RELECTURE_JOURNAL_MAX as _RELECTURE_JOURNAL_MAX)
_TTL_SOFT_SLATE = float(os.environ.get("CACHE_SOFT_SLATE_TTL_H", str(_SOFT_SLATE_TTL_H)))
# Coupe-circuit d'urgence si Matchbook devait mal se comporter en prod
# (géoblocage US non constaté en test, voir core/matchbook.py).
_MATCHBOOK_OFF = os.environ.get("MATCHBOOK_OFF", "") == "1"
# Même coupe-circuit pour Smarkets (core/smarkets.py, entré le 2026-09-08 —
# règle 13 : budget 2 000 req/j, critère de retrait daté dans sa docstring).
_SMARKETS_OFF = os.environ.get("SMARKETS_OFF", "") == "1"

# Divergence tolérée entre DEUX avis sharp indépendants (Pinnacle et
# l'exchange), en POINTS de probabilité. Au-delà, le match entier est refusé :
# voir `core.constants.EXCHANGE_DIVERGENCE_PTS` pour la mesure qui la fonde et
# pour ce qu'elle ne couvre pas encore.
_EXCHANGE_DIVERGENCE_PTS = float(
    os.environ.get("EXCHANGE_DIVERGENCE_PTS", str(_EXCHANGE_DIVERGENCE_DEFAULT)))

SPORT_EMOJI  = {
    "soccer": "⚽", "tennis": "🎾", "basketball": "🏀", "boxing": "🥊",
    "mma": "🥋", "darts": "🎯", "cricket": "🏏", "hockey": "🏒",
    "americanfootball": "🏈", "baseball": "⚾", "euroleague_basketball": "🏀",
    "rugby": "🏉", "rugbyleague": "🏉", "aussierules": "🦘",
    "college_football": "🏈",
}

# Portfolio Balancer — quotas max par sport par scan (6 sport-types actifs uniquement,
# pas à confondre avec les 19 SPORT_KEYS d'odds_api.py — voir constants.py KELLY_FRACTION)
# Les valeurs datent de l'été 2026 (Coupe du monde, Copa Libertadores, KBO/NPB,
# finales NBA/NHL) ; les ligues qu'elles visaient ne sont plus toutes au
# périmètre — les quotas, eux, n'ont pas bougé.
SPORT_QUOTA = {
    "soccer":      20,
    "baseball":    10,
    "basketball":   8,
    "hockey":       6,
    "rugbyleague":  5,   # NRL
    "aussierules":  5,   # AFL
    "mma":          4,   # cartes UFC/PFL — flux OddsAPI depuis le 2026-08-22
    "boxing":       2,   # marché mince
    "americanfootball":      6,   # NFL — ~16 matchs/semaine, concentrés dim.
    "euroleague_basketball": 6,   # jeu/ven
    "college_football":      6,   # NCAAF — 50+ matchs/week-end, concentrés sam.
    "tennis":                8,   # Slams : 64–128 matchs par tour
}
# Telegram report order — sports les plus générateurs de signaux en tête
_SPORT_ORDER = ["soccer", "basketball", "hockey", "baseball", "americanfootball",
                "college_football", "tennis",
                "euroleague_basketball", "rugbyleague", "aussierules", "mma", "boxing"]

# Sessions marché (UTC) — alignées sur les fenêtres d'inefficience
_SESSIONS = {
    (6,  12): "EU-OPEN  📈",   # 06:00–11:59 — KBO/NPB morning + lignes EU fraîches
    (12, 18): "EU-MID   ⚡",   # 12:00–17:59 — SA + WC afternoon + MLB opening
    (18, 22): "EU-CLOSE 🎯",   # 18:00–21:59 — Copa/WC soirée + NBA/NHL pré-match
}

def _market_session(hour_utc: int) -> str:
    for (start, end), label in _SESSIONS.items():
        if start <= hour_utc < end:
            return label
    return "OVERNIGHT 🌙"      # 22:00–05:59 UTC — NBA/NHL tip-off + MLB late


# ── helpers ──────────────────────────────────────────────────────────

def _telegram(text) -> bool:
    """Envoie `text`. True seulement si Telegram l'a accepté (HTTP 200) :
    l'appelant qui ne doit PAS perdre son message s'en sert pour ne poser sa
    clé de dédup qu'après un envoi réussi (_demander_reactivation)."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT:
        log.warning("Telegram non configuré — message non envoyé")
        return False
    # MARKDOWN REFUSÉ → TEXTE BRUT (2026-10-29). Un « _ » hors entité ouvre un
    # italique jamais fermé : l'alerte « pool OddsAPI sous 20 % » (qui cite
    # core/scan_windows) a été refusée en HTTP 400 « can't parse entities » le
    # 28/10 et le 29/10 — JAMAIS reçue, et son horodatage de dédup posé quand
    # même. Même parade que scripts/weekly_report._send : le contenu compte
    # plus que le gras.
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for brut in (False, True):
        corps = {"chat_id": TELEGRAM_CHAT,
                 "text": text.replace("*", "").replace("`", "") if brut else text}
        if not brut:
            corps["parse_mode"] = "Markdown"
        try:
            r = requests.post(url, json=corps, timeout=10)
        except Exception as e:
            log.error("Telegram: %s", e)
            return False
        if r.status_code == 200:
            log.info("Telegram envoyé (%d chars)%s", len(text), " en texte brut" if brut else "")
            return True
        log.error("Telegram HTTP %d: %s", r.status_code, r.text[:300])
        if not (r.status_code == 400 and "parse entities" in r.text):
            return False
    return False


# Columns optional at DB level — strip only as last-resort fallback
_OPTIONAL_COLS = {"selection_name", "kelly_pct", "advice", "sharp_sources", "consensus_score", "correlation_group",
                  # sql/migrate_v10_12_signals_shadow.sql — posées à l'émission, voir _shadow_partition
                  "is_shadow", "shadow_reason",
                  # sql/migrate_v10_13_soft_book.sql — le book qui fournit le prix
                  # (core/execution_books) ; rafraîchi AVEC le prix, jamais figé
                  "soft_book",
                  # sql/migrate_v10_21_prix_ouverture.sql — prix de la PREMIÈRE vue
                  "ouverture_sharp_prob", "ouverture_cote",
                  # sql/migrate_v10_22_ecart_sharp.sql — accord des deux avis sharp
                  "sharp_divergence_pts"}

# Le prix de la PREMIÈRE insertion (2026-10-23) : posé par _save à l'INSERT,
# jamais réécrit. Sans lui, un fantôme `basket_avant_effectifs` promu à T-4h
# perdait son prix de T-10h, et la mesure de la règle de réouverture ne
# gardait que les fantômes dont l'edge s'était évanoui.
_OUVERTURE = frozenset({"ouverture_sharp_prob", "ouverture_cote"})

# Le drapeau FANTÔME est figé à la PREMIÈRE insertion : un rafraîchissement
# (même match/marché revu par un tick ultérieur, typiquement à T-1h) ne doit
# jamais transformer une recommandation déjà envoyée en fantôme — le
# dashboard la cacherait alors que l'opérateur l'a peut-être déjà jouée.
# Le cas inverse n'existe que pour les raisons RÉVERSIBLES
# (_RAISONS_PROMOUVABLES : `basket_avant_effectifs`, `plafond_edge`,
# `nba_suspendue` et les refus de justesse) : _save les promeut par un UPDATE distinct,
# filtré en base sur ces raisons — aucune autre ligne fantôme ne peut basculer.
_FIGES_AU_RAFRAICHISSEMENT = frozenset({"is_shadow", "shadow_reason"}) | _OUVERTURE
_RAISON_PROMOUVABLE = "basket_avant_effectifs"
# NBA suspendue par l'opérateur (NBA_SUSPENDUE, 2026-12-04). Promouvable pour
# le RETOUR seulement : tant que la suspension tient, aucun signal NBA n'arrive
# sans raison de fantôme, donc rien n'est promu ; le jour où elle est levée,
# les lignes encore actives redeviennent des paris au scan qui les revoit.
_RAISON_NBA_SUSPENDUE = "nba_suspendue"

# Refus du plafond d'edge appris : FANTÔME mesuré, plus un DISCARD (2026-11-17).
# Un signal jeté n'est ni réglé ni appris : la bande haute ne recevait plus une
# ligne, `_top_band_verdict` rejugeait indéfiniment les mêmes, et le plafond ne
# pouvait plus tomber — basket 4,0 %, posé sur 15 lignes dont 10 de PRÉSAISON
# (coupée le 10-09), appliqué à la saison régulière. Reconstitué depuis les
# logs de 961 scans (20/10 → 17/11) et réglé contre ESPN : 42 paris refusés,
# 27-15, réussite 64 % [IC95 49–77] pour un point mort ~52 % ; les 13 vus à
# T-2..6 h, 6-7. Lever le plafond n'aurait rien changé à l'envoyé : on MESURE.
# RIEN ne change dans ce qui est envoyé, par construction :
#   · hors quota (_portfolio_balance trie par edge : il aurait pris la place
#     d'un recommandé) ;
#   · il ne « tient » jamais une famille contre un pari normal
#     (_sans_contradiction) ;
#   · revu SOUS le plafond dans la zone, il est PROMU comme l'aurait été le
#     signal neuf d'avant — seconde raison réversible, avec
#     `basket_avant_effectifs` ;
#   · il passe APRÈS les raisons de zone (_shadow_reason).
# La clé privée ne part jamais en base (_save la retire).
_RAISON_PLAFOND = "plafond_edge"
_CLE_PLAFOND = "_au_dessus_du_plafond"
# Refus de JUSTESSE (2026-12-01, core.constants.REFUS_DE_JUSTESSE) : un pari
# refusé juste sous la barre est noté À PART par _emit (_REFUS_DU_SCAN) et
# persisté en fantôme `sous_seuil` / `pire_cas` par _refus_a_persister, après
# les vrais paris. Promouvable : revu au-dessus de la barre, c'est un pari à
# envoyer, et l'index unique ne lui laisserait pas d'autre ligne.
_CLE_REFUS = "_refus_de_justesse"
_CLE_ECART = "_ecart_a_la_barre"     # points d'EV manquants pour passer la barre
_REFUS_DU_SCAN: list = []
_RAISONS_PROMOUVABLES = ((_RAISON_PROMOUVABLE, _RAISON_PLAFOND, _RAISON_NBA_SUSPENDUE)
                         + tuple(_RAISONS_REFUS))
# Lignes de MESURE : elles ne tiennent aucune famille contre un vrai pari.
_RAISONS_DE_MESURE = (_RAISON_PLAFOND,) + tuple(_RAISONS_REFUS)
_LOG_MUET = logging.getLogger("run_engine.mesure")
_LOG_MUET.disabled = True


def _save(sb, signal) -> bool:
    """Écrit un signal : INSERT, et sur collision d'unicité, UPDATE ciblé.

    C'ÉTAIT UN SELECT PUIS UN UPDATE-OU-INSERT (jusqu'au 2026-08-27, B2).
    Entre la lecture et l'écriture, rien ne tenait : deux runs qui se
    chevauchent — et ils se chevauchent, le scan standard et le tick golden
    partagent des ligues — lisaient tous les deux « aucune ligne », puis
    inséraient tous les deux. Le dashboard affichait le même pari deux fois,
    `_portfolio_balance` le comptait deux fois dans son quota par sport, et
    `risk_manager` doublait son exposition sans le savoir. Aucune erreur
    n'était levée : le doublon était parfaitement valide pour le schéma.

    Désormais c'est la BASE qui arbitre, via l'index unique partiel de
    `sql/migrate_v10_7_signals_unique_active.sql`. On tente l'INSERT ; s'il
    est refusé pour violation d'unicité, c'est qu'une ligne ACTIVE existe déjà
    pour ce (match_id, market_key) et on la met à jour. La décision ne repose
    plus sur une lecture qui peut être périmée à l'instant où on s'en sert.

    ⚠️ POURQUOI PAS `upsert(on_conflict=…)`. PostgreSQL n'infère un index
    unique PARTIEL comme cible de `ON CONFLICT` que si l'ordre porte lui-même
    le prédicat de l'index ; PostgREST ne prend que des noms de colonnes et
    n'a aucun moyen de le transmettre — un upsert sur cet index échouerait en
    42P10. Or l'index DOIT être partiel : sans `status='active'`, une ligne
    déjà réglée empêcherait tout nouveau signal sur le même match. Le détour
    INSERT-puis-UPDATE donne le même effet et la même absence de course.

    ⚠️ SANS `match_id` NI `market_key`, aucune contrainte n'existe — l'index
    les exclut, parce que `_emit` écrit `match_id=""` par défaut et que deux
    matchs sans identifiant se seraient écrasés l'un l'autre. Ces lignes
    gardent l'ancien chemin, course comprise : documenté plutôt que masqué.
    Mesuré le 2026-08-27 : 90 lignes actives, 0 sans `match_id`.

    Le payload de `_emit` ne nomme ni `id`, ni `created_at`, ni les colonnes
    de clôture : elles survivent mécaniquement à un UPDATE.
    """
    from core.constants import MAX_DB_RETRIES, DELAY_DB_RETRY
    from core.db import update_signal_fields

    payload = dict(signal)
    payload.pop(_CLE_PLAFOND, None)      # marqueur du moteur, pas une colonne
    payload.pop(_CLE_REFUS, None)        # idem
    payload.pop(_CLE_ECART, None)        # idem
    # Un refus de justesse ne rafraîchit QUE sa propre ligne : si l'emplacement
    # actif est tenu par un vrai pari (ou un autre fantôme), il n'y touche pas
    # — le prix d'un pari annoncé ne se réécrit pas avec un EV sous la barre.
    de_mesure = payload.get("shadow_reason") in _RAISONS_REFUS
    # MAPPING EXPLICITE — le moteur nomme le prix `executable_odd` depuis le
    # 2026-08-27, parce que c'est ce qu'il est : la cote qu'on peut réellement
    # jouer. La COLONNE reste `xbet_odd` : la renommer demanderait une
    # migration et casserait le dashboard, `closing_line`, `settlement` et
    # `audit_engine`, qui relisent tous cette colonne. La traduction se fait
    # ICI, au point unique de persistance, plutôt qu'en laissant les deux noms
    # cohabiter dans le moteur — c'est précisément la confusion qu'on retire.
    if "executable_odd" in payload:
        payload["xbet_odd"] = payload.pop("executable_odd")
    # Prix d'ouverture : n'atteint la base qu'à l'INSERT (figé au
    # rafraîchissement, _FIGES_AU_RAFRAICHISSEMENT).
    payload.setdefault("ouverture_sharp_prob", payload.get("sharp_prob"))
    payload.setdefault("ouverture_cote", payload.get("xbet_odd"))

    mid  = payload.get("match_id", "")
    mkey = payload.get("market_key", "")
    sig_label = f"{payload.get('match', '?')}/{payload.get('market', '?')}"
    protege = bool(mid and mkey)

    def _rafraichir():
        """UPDATE de la ligne ACTIVE de ce (match_id, market_key).

        True si elle a été mise à jour, False sur échec d'écriture, et None si
        AUCUNE ligne active ne correspond — cas réel : elle vient d'être
        réglée entre notre INSERT refusé et cet UPDATE. L'emplacement actif
        est alors libre et il faut retenter l'INSERT, pas abandonner le signal.
        """
        champs = {k: v for k, v in payload.items()
                  if k not in ("match_id", "market_key")
                  and k not in _FIGES_AU_RAFRAICHISSEMENT}
        try:
            q = (sb.table("signals").update(champs)
                 .eq("status", "active").eq("match_id", mid)
                 .eq("market_key", mkey))
            if de_mesure:
                q = q.in_("shadow_reason", list(_RAISONS_REFUS))
            res = q.execute()
        except Exception as e:
            log.error("Supabase update (signal %s): %s", sig_label, str(e)[:100])
            return False
        lignes = res.data or []
        if not lignes:
            return None
        if payload.get("is_shadow") is False:
            _promouvoir()
        elif (not de_mesure and payload.get("shadow_reason")
              and any((l or {}).get("shadow_reason") in _RAISONS_REFUS for l in lignes)):
            _reclasser()
        if DEBUG_MODE:
            log.debug("✓ Signal refreshed: %s [edge=%.2f%%]",
                      sig_label, payload.get("edge_pct", 0))
        return True

    def _reclasser() -> None:
        """Un AUTRE fantôme (délai, plafond d'edge…) vient de rafraîchir une
        ligne de refus de justesse : elle prend SA raison. Sans cela la ligne
        resterait `sous_seuil` avec un prix au-dessus de la barre — comptée à
        tort par `ops.py justesse`, et perdue pour la mesure de l'autre raison.
        Filtré en base sur les raisons de refus, comme la promotion."""
        try:
            (sb.table("signals").update({"shadow_reason": payload["shadow_reason"]})
             .eq("status", "active").eq("match_id", mid).eq("market_key", mkey)
             .in_("shadow_reason", list(_RAISONS_REFUS)).execute())
        except Exception as e:
            log.error("Supabase reclassement (signal %s): %s", sig_label, str(e)[:100])

    def _promouvoir() -> None:
        """Fantôme RÉVERSIBLE (_RAISONS_PROMOUVABLES : `basket_avant_effectifs`,
        `plafond_edge`, `nba_suspendue`, refus de justesse) revu SANS raison
        de fantôme → recommandé.
        Le filtre sur shadow_reason est en BASE : une ligne `t_minus_2h` ou
        `shadow_sport` ne matche pas, une recommandée non plus. Un échec
        laisse la ligne fantôme — le pari n'est pas envoyé deux fois, il est
        perdu une fois, logué."""
        try:
            res = (sb.table("signals")
                   .update({"is_shadow": False, "shadow_reason": None})
                   .eq("status", "active").eq("match_id", mid)
                   .eq("market_key", mkey)
                   .in_("shadow_reason", list(_RAISONS_PROMOUVABLES)).execute())
        except Exception as e:
            log.error("Supabase promotion (signal %s): %s", sig_label, str(e)[:100])
            return
        if res.data:
            log.info("PROMU | %s — fantôme réversible revu sans raison de fantôme, "
                     "recommandé", sig_label)

    def _rafraichir_sans_contrainte() -> bool:
        """Chemin des lignes SANS identifiant, que l'index ne protège pas : on
        retombe sur l'ancien select-then-update, course comprise. Le dire vaut
        mieux que de laisser croire que tout est couvert.

        Mêmes champs figés que `_rafraichir` (_FIGES_AU_RAFRAICHISSEMENT) :
        le drapeau fantôme ne bascule qu'en PROMOTION, depuis une raison
        réversible."""
        try:
            rows = (sb.table("signals").select("id, shadow_reason").eq("status", "active")
                    .eq("match", payload["match"])
                    .eq("market", payload.get("market", ""))
                    .order("created_at", desc=True).limit(1).execute().data) or []
        except Exception as e:
            if DEBUG_MODE:
                log.debug("Supabase select (signal %s): %s", sig_label, str(e)[:80])
            return False
        if not rows:
            return False
        champs = {k: v for k, v in payload.items() if k not in _FIGES_AU_RAFRAICHISSEMENT}
        if (payload.get("is_shadow") is False
                and rows[0].get("shadow_reason") in _RAISONS_PROMOUVABLES):
            champs.update(is_shadow=False, shadow_reason=None)     # promotion
        return update_signal_fields(sb, rows[0]["id"], champs,
                                    optional_cols=frozenset(_OPTIONAL_COLS))

    for attempt in range(1, MAX_DB_RETRIES + 1):
        if not protege and _rafraichir_sans_contrainte():
            return True
        try:
            sb.table("signals").insert(payload).execute()
            if DEBUG_MODE:
                log.debug("✓ Signal saved: %s [edge=%.2f%%]",
                          sig_label, payload.get("edge_pct", 0))
            return True
        except Exception as e:
            err = str(e)

            # La ligne active existe déjà : c'est le cas NOMINAL d'un re-scan,
            # pas une panne.
            if protege and _is_unique_violation(err):
                issue = _rafraichir()
                if issue is True:
                    return True
                if de_mesure and issue is None:
                    return True   # emplacement tenu par une autre ligne : observation abandonnée
                if issue is None and attempt < MAX_DB_RETRIES:
                    continue      # réglée entre-temps, l'emplacement est libre
                if attempt < MAX_DB_RETRIES:
                    time.sleep(DELAY_DB_RETRY)
                    continue
                log.error("Supabase update FAILED after %d retries (signal %s)",
                          MAX_DB_RETRIES, sig_label)
                return False

            # Erreurs transitoires : on retente.
            if "FATAL" in err or "connection" in err.lower() or "timeout" in err.lower():
                if attempt < MAX_DB_RETRIES:
                    log.warning("Supabase transient error (signal %s, attempt %d/%d): %s",
                                sig_label, attempt, MAX_DB_RETRIES, err[:60])
                    time.sleep(DELAY_DB_RETRY)
                    continue

            # Schéma en retard : on réessaie sans les colonnes optionnelles.
            if "does not exist" in err or "column" in err.lower():
                core = {k: v for k, v in payload.items() if k not in _OPTIONAL_COLS}
                try:
                    sb.table("signals").insert(core).execute()
                    log.warning("Signal saved (schema fallback): %s", sig_label)
                    return True
                except Exception as e2:
                    log.error("Supabase insert FAILED after retry (signal %s): %s",
                              sig_label, str(e2)[:80])
            else:
                log.error("Supabase insert FAILED (signal %s): %s", sig_label, err[:80])

            return False

    return False


def _get_cached(sb, key: str, ttl_hours: float, empty_ttl_hours: float = 3.0):
    """Return cached list from Supabase meta if within TTL, else None.

    Un résultat VIDE est un résultat : il se met en cache lui aussi, avec un
    TTL plus court (`empty_ttl_hours`). Sans ça, une recherche web qui ne
    renvoie rien (quota Groq mort, pas d'événement UFC ce jour-là…) n'était
    jamais mémorisée, donc chacun des ~62 runs quotidiens la relançait :
    le 2026-07-22, MMA/Search partait à chaque tick Golden Hour (48/jour,
    ~3,5k tokens l'appel) et vidait à lui seul les 100 000 TPD de
    llama-3.3-70b-versatile avant que l'audit ait pu settler quoi que ce soit.
    """
    try:
        row = sb.table("meta").select("value, updated_at").eq("key", key).maybe_single().execute()
        if not row.data:
            return None
        updated = datetime.fromisoformat(row.data["updated_at"])
        age_h = (datetime.now(timezone.utc) - updated).total_seconds() / 3600
        data = json.loads(row.data["value"])
        ttl = ttl_hours if data else min(empty_ttl_hours, ttl_hours)
        if age_h < ttl:
            log.info("Cache HIT [%s] — age %.1fh < %.0fh TTL (%d items)", key, age_h, ttl, len(data))
            return data
    except Exception as e:
        log.warning("Cache get [%s] : lecture impossible (%s) — tenu pour vide", key, str(e)[:80])
    return None


def _set_cached(sb, key: str, value: list):
    """Store list in Supabase meta table."""
    try:
        sb.table("meta").upsert({
            "key":        key,
            "value":      json.dumps(value),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="key").execute()
        log.debug("Cache SET [%s] — %d items", key, len(value))
    except Exception as e:
        log.warning("Cache set [%s]: %s", key, e)


# ── Slate soft en cache pour le mode REPRICE ─────────────────────────────
# Chaque scan COMPLET photographie son slate soft dans meta.cache_soft_slate ;
# le mode REPRICE (horaire, gratuit) le relit et le recompare à un prix sharp
# Matchbook FRAIS. Le côté rare du pipeline est le soft (budgets journaliers) ;
# le sharp est gratuit — c'est l'équivalent d'un « odds screen » de pro.
_SLATE_KEYS = ("id", "match", "home", "away", "league", "sport", "sport_id",
               "commence_time", "odds_1xbet", "totals_1xbet", "spreads_1xbet",
               "h2h_par_book", "_soft_source",
               # Pour relire le prix soft AVANT l'envoi d'un pari né en REPRICE
               # (_relire_avant_envoi) : identifiant et sport odds-api.io.
               "_io_id", "_io_sport")

# Le book publie une douzaine de handicaps et autant de totaux, et REPRICE a
# besoin de cette échelle : c'est elle qui permet de retrouver la ligne du
# Matchbook FRAIS dans le slate soft en cache (`_aligner_sur_meme_ligne`).
# Mais `_trim_soft_slate` existe pour BORNER le blob TEXT de meta, et une
# échelle entière × deux marchés × soixante matchs l'y ferait entrer par la
# fenêtre. On garde les lignes les plus ÉQUILIBRÉES, qui sont en tête : la
# ligne de référence d'un book sharp en fait toujours partie, les extrêmes
# (1.01 contre 8.60) ne sont la principale de personne.
_SLATE_LADDER_MAX = 8


def _trim_soft_slate(matches: list) -> list:
    """Slate soft minimal pour REPRICE — borne la taille du blob TEXT de meta.

    `odds_pinnacle` n'est sérialisé QUE s'il est réel et non-exchange
    (Pinnacle d'OddsAPI ou de Titan007) : un prix posé par
    `_enrich_from_exchange` (`_exchange`) est exclu, sinon
    `_enrich_from_exchange` le verrait comme valide au tick suivant et
    SAUTERAIT le re-pricing — le sharp resterait figé 4h, l'edge serait
    calculé contre une référence morte. `totals_pinnacle`/
    `spreads_pinnacle` et `_oracle_price` tombent pour la même raison
    (absents de _SLATE_KEYS). `_estimated` (prix estimé par l'IA) n'a plus
    de producteur depuis le 2026-09-02 ; sa garde reste, un test la lit."""
    out = []
    for m in matches:
        if not m.get("odds_1xbet"):
            continue                    # sans prix soft, rien à repricer
        row = {k: m[k] for k in _SLATE_KEYS if m.get(k) is not None}
        for cle in ("totals_1xbet", "spreads_1xbet"):
            if row.get(cle, {}).get("ladder"):
                row[cle] = {**row[cle], "ladder": row[cle]["ladder"][:_SLATE_LADDER_MAX]}
        pin = m.get("odds_pinnacle")
        if pin and not m.get("_estimated") and not m.get("_exchange"):
            row["odds_pinnacle"] = pin
        out.append(row)
    return out


# ── Horodatages meta : coupe-circuit harvest + alertes dédupliquées ─────
#
# 10-20 août 2026 : clé OddsAPI à 0 crédit, LineFeed 1xbet/Melbet injoignable,
# Tavily au plafond mensuel (432). Chacun des ~40 runs/jour relançait quand
# même le harvest web complet, brûlait les 100k tokens/jour des 3 clés Groq
# pour rien — et privait le SETTLEMENT (qui a besoin de Groq pour les scores)
# de tout budget. Le signal « 0 matchs — Melbet inaccessible » partait à
# chaque run sans jamais dire la vraie cause (clé OddsAPI morte), et
# personne n'a tourné la clé pendant dix jours.
#
# D'où : (1) un harvest qui n'a rien rendu n'est pas retenté avant
# HARVEST_EMPTY_TTL_H ; (2) les alertes portent la cause et ne se répètent
# pas avant _ALERT_TTL_H. Les deux vivent dans `meta` (clé → ISO timestamp).
_HARVEST_EMPTY_TTL_H = float(os.environ.get("HARVEST_EMPTY_TTL_H", "3"))
_ALERT_TTL_H         = float(os.environ.get("ALERT_TTL_H", "6"))


def _meta_stamp_age_h(sb, key: str) -> float | None:
    """Âge (heures) de l'horodatage ISO stocké dans meta[key] ; None si absent."""
    try:
        row = sb.table("meta").select("value").eq("key", key).maybe_single().execute()
        raw = (row.data or {}).get("value") if row and row.data else None
        if not raw:
            return None
        ts = datetime.fromisoformat(str(raw).strip('"').replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - ts).total_seconds() / 3600
    except Exception as e:
        log.debug("meta stamp get [%s]: %s", key, e)
        return None


def _meta_stamp(sb, key: str, value: str | None) -> None:
    """Pose (ISO maintenant) ou efface (None → "") l'horodatage meta[key]."""
    try:
        sb.table("meta").upsert({
            "key":        key,
            "value":      value if value is not None else "",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="key").execute()
    except Exception as e:
        log.warning("meta stamp set [%s]: %s", key, e)


def _harvest_recently_empty(sb) -> float | None:
    """Âge de la dernière tentative Tier 2 vide si elle date de moins de
    HARVEST_EMPTY_TTL_H, sinon None (= on peut retenter)."""
    if not sb:
        return None
    age = _meta_stamp_age_h(sb, "harvest_empty_at")
    return age if age is not None and age < _HARVEST_EMPTY_TTL_H else None


def _note_harvest_result(sb, found: list) -> None:
    if not sb:
        return
    _meta_stamp(sb, "harvest_empty_at",
                None if found else datetime.now(timezone.utc).isoformat())


def _journaliser_alerte(key: str, text: str) -> bool:
    """Une alerte de PROBLÈME TECHNIQUE : au journal ET sur Telegram
    (décision opérateur du 2026-10-29 : « garde les alertes de problèmes
    techniques »). Rend False si Telegram a refusé l'envoi."""
    log.warning("ALERTE [%s] %s", key, text.replace("\n", " | "))
    return _telegram(text)


def _alert_once(sb, key: str, text: str, ttl_h: float = _ALERT_TTL_H) -> bool:
    """Telegram `text` au plus une fois par `ttl_h` (horodatage dans meta).
    Sans Supabase : envoie (mieux vaut un doublon qu'un silence)."""
    if sb:
        age = _meta_stamp_age_h(sb, key)
        if age is not None and age < ttl_h:
            log.info("Alerte [%s] déjà envoyée il y a %.1fh — silence", key, age)
            return False
    # Le tampon ne se pose qu'après un envoi ACCEPTÉ : posé sur un refus, il
    # ferait taire l'alerte pendant tout le délai sans qu'elle soit partie
    # (même défaut que le tampon des paris, audit du 2026-12-12).
    if _journaliser_alerte(key, text) is False:
        log.warning("Alerte [%s] NON envoyée (Telegram a refusé) — pas de tampon, "
                    "elle repartira au prochain run", key)
        return False
    if sb:
        _meta_stamp(sb, key, datetime.now(timezone.utc).isoformat())
    return True


_POOL_ALERT_TIERS = ((5.0, "alert_oddsapi_pool_5", "🔴"), (20.0, "alert_oddsapi_pool_20", "🟠"))


def _alert_oddsapi_pool_levels(sb) -> str | None:
    """Surveillance du quota OddsAPI — invisible (le widget de la page Sys a
    été retiré le 2026-08-22) mais PAS muette : une ligne de log à chaque
    run, et une alerte Telegram quand le pool passe sous 20 % puis sous 5 %,
    UNE seule par palier et par 24 h (dédup meta via _alert_once). Rappel de
    l'incident du 10→20 août 2026 : une clé à 0 crédit pendant dix jours sans
    que personne ne le voie. Rend la clé d'alerte envoyée, ou None."""
    # Pool entier quand plusieurs clés sont connues (rythme mensuel) : une
    # clé n° 1 à 4 % avec quatre clés pleines derrière n'est pas une alerte.
    totals = _odds_pool_totals()
    c = totals or _odds_pool_counters()
    if c.get("pct") is None:
        log.info("Quota OddsAPI : inconnu (aucune réponse OddsAPI observée ce run)")
        return None
    log.info("Quota OddsAPI : %d restantes / %d (%.1f%%) — %s",
             c["remaining"], c["total"], c["pct"], "pool entier" if totals else "clé active")
    for threshold, key, icon in _POOL_ALERT_TIERS:
        if c["pct"] < threshold:
            sent = _alert_once(
                sb, key,
                f"{icon} *OddsAPI : pool sous {threshold:.0f}%* — {c['remaining']} crédits "
                f"restants sur {c['total']} ({c['pct']:.1f}%).\n"
                f"Fenêtres favorables et closing line restent prioritaires ; le fond "
                f"s'espace (core/scan_windows). Ajouter une clé : "
                f"`python scripts/rotate_odds_key.py --add <clé>`",
                ttl_h=24.0)
            return key if sent else None
    return None


def _sports_with_imminent_signals(sb, now) -> set[str]:
    """Sport-types ayant un signal ACTIF à moins de CLOSING_LINE_WINDOW_MIN du
    coup d'envoi : leurs ligues ne sont jamais espacées par la politique de
    dépense — le scan sert la capture de closing line (capture_from_scan),
    prioritaire sur l'économie de fond."""
    if not sb:
        return set()
    try:
        horizon = (now + timedelta(minutes=_CLOSING_LINE_WINDOW_MIN)).isoformat()
        res = (sb.table("signals").select("sport,shadow_reason")
               .eq("status", "active")
               .gte("match_time", now.isoformat())
               .lte("match_time", horizon)
               .limit(500).execute())
        # Un refus de justesse (2026-12-01) n'est pas un pari : il n'ouvre
        # AUCUNE exemption de dépense. Sans ce tri, une ligne de mesure
        # ferait payer les ligues de son sport « closing line imminente ».
        return {r.get("sport") for r in (res.data or [])
                if r.get("sport") and r.get("shadow_reason") not in _RAISONS_REFUS}
    except Exception as e:
        log.debug("imminent signals: %s", e)
        return set()


def _meta_get(sb, key: str) -> str | None:
    """Valeur brute de meta[key], None si absente ou illisible."""
    try:
        row = sb.table("meta").select("value").eq("key", key).maybe_single().execute()
        raw = (row.data or {}).get("value") if row and row.data else None
        return None if raw in (None, "") else str(raw).strip('"')
    except Exception as e:
        # WARNING, plus DEBUG (2026-12-12) : sur une panne de lecture, le
        # cumul OddsAPI du jour repart de 0 et les appelants prennent leur
        # défaut — sans une ligne au journal, rien ne le disait.
        log.warning("meta get [%s] : lecture impossible (%s) — valeur tenue pour absente",
                    key, str(e)[:80])
        return None


def _oddsapi_spent_today(sb, now) -> float:
    """Crédits engagés aujourd'hui (UTC), tous runs confondus —
    meta `oddsapi_spent_day` = "YYYY-MM-DD:crédits"."""
    raw = _meta_get(sb, "oddsapi_spent_day") or ""
    day, _, val = raw.partition(":")
    if day != now.strftime("%Y-%m-%d"):
        return 0.0
    try:
        return float(val)
    except ValueError:
        return 0.0


def _oddsapi_note_spent(sb, now, cost: float) -> None:
    total = _oddsapi_spent_today(sb, now) + float(cost)
    _meta_stamp(sb, "oddsapi_spent_day", f"{now.strftime('%Y-%m-%d')}:{total:.0f}")


def _oddsapi_note_demand(sb, now, engage: float, refuse: float) -> None:
    """Demande RÉELLE du jour = crédits engagés + crédits refusés au plafond,
    meta `oddsapi_demande_YYYYMMDD` = "engage/refuse" (même forme que les
    compteurs `quota_*`, une clé par jour, jamais écrasée d'un jour à
    l'autre).

    POURQUOI : la pondération par jour de la semaine (core/scan_windows) est
    STRUCTURELLE — elle compte les ligues qui ont une fenêtre, pas les matchs
    qui existent. Le samedi 2026-09-19 a demandé ≈ 178 crédits pour une
    allocation de 127, le lundi 21 en a demandé 46 : ×3.9, quand les poids
    structurels ne disent que ×1.36. Sans cette clé, remesurer veut dire
    re-télécharger huit logs de runs par jour — c'est ce qu'a coûté le
    diagnostic du 2026-09-22. Deux semaines de ces lignes suffisent à
    remplacer les poids par la mesure (règle : aucune politique de dépense
    changée sans chiffre)."""
    if not sb:
        return
    cle = f"oddsapi_demande_{now.strftime('%Y%m%d')}"
    vieux_e, vieux_r = 0.0, 0.0
    brut = _meta_get(sb, cle) or ""
    if "/" in brut:
        try:
            vieux_e, vieux_r = (float(x) for x in brut.split("/", 1))
        except ValueError:
            vieux_e, vieux_r = 0.0, 0.0
    _meta_stamp(sb, cle, f"{vieux_e + float(engage):.0f}/{vieux_r + float(refuse):.0f}")


def _build_spend_policy(sb, now):
    """Politique de dépense OddsAPI (core/scan_windows) adossée aux
    horodatages meta `scan_paid_<ligue>` et, depuis le 2026-09-01, au rythme
    mensuel : allocation du jour = pool restant ÷ jours restants avant la
    recharge du 1er du mois. Sans Supabase : None (on paie comme avant —
    mieux vaut un crédit de trop qu'un trou de couverture)."""
    if not sb:
        return None

    def _age_min(sport_key: str):
        age_h = _meta_stamp_age_h(sb, f"scan_paid_{sport_key}")
        return None if age_h is None else age_h * 60.0

    def _note(sport_key: str):
        _meta_stamp(sb, f"scan_paid_{sport_key}", datetime.now(timezone.utc).isoformat())

    pool_total = _odds_pool_total_remaining()          # sondes gratuites, toutes les clés
    # Fin du cycle = recharge d'OddsAPI le 1er du mois (core/scan_windows,
    # 2026-09-29) ; meta.oddsapi_cycle_start n'est plus lu.
    days_left = _odds_days_until_reset(now)
    allowance = _odds_daily_allowance(pool_total, days_left, now)
    spent = _oddsapi_spent_today(sb, now)
    if allowance is None:
        log.info("RYTHME | pool inconnu — pas de rythme ce run, politique classique")
    else:
        # Le poids du jour est DIT : une allocation qui change d'un jour à
        # l'autre sans raison lisible est une allocation qu'on finit par
        # contourner (2026-09-22).
        jours = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
        log.info("RYTHME | pool %d crédits, %.1f j avant la recharge du 1er ; %s ×%.2f "
                 "(demande du jour) → allocation %.0f/j ; engagés aujourd'hui %.0f",
                 pool_total, days_left, jours[now.weekday()],
                 _odds_weekday_relative(now), allowance, spent)

    # Seuls les sports RÉGLABLES sont payés (liste dérivée de
    # core/score_sources, jamais écrite ici) : le périmètre refuserait de
    # toute façon les matchs des autres (la boxe) à l'émission.
    reglables = _sports_reglables()
    log.info("RYTHME | cotes payées pour les sports réglables seulement : %s ; non payés : %s",
             " ".join(sorted(reglables & set(SPORT_KEYS.values()))),
             " ".join(sorted(set(SPORT_KEYS.values()) - reglables)) or "—")
    # Couverture d'exécution mesurée par ligue (2026-09-29) : une ligue où
    # OddsAPI ne cote aucun book d'exécution est achetée en DIFFÉRÉ, après
    # le Tier 2 (core/odds_api.acheter_sharp_differe).
    def _sans_execution(sport_key: str):
        return _motif_sans_execution(_meta_get(sb, f"oddsapi_exec_{sport_key}"))

    def _noter_execution(sport_key: str, k: int, n: int):
        _meta_stamp(sb, f"oddsapi_exec_{sport_key}", _valeur_execution(k, n))

    return _SpendPolicy(_age_min, _note,
                        exempt_sports=_sports_with_imminent_signals(sb, now),
                        log=log, allowance=allowance, spent_today=spent,
                        note_spent=lambda cost: _oddsapi_note_spent(sb, now, cost),
                        reglables=reglables,
                        sans_execution=_sans_execution,
                        noter_execution=_noter_execution)


_SIGNAL_ALERT_TTL_H = float(os.environ.get("SIGNAL_ALERT_TTL_H", "24"))


def _signal_fingerprint(s: dict) -> str:
    """Empreinte d'un PARI (match, marché, sélection) pour la dédup Telegram.

    Un handicap 0 côté extérieur s'est écrit « Équipe -0.0 » jusqu'au
    2026-12-13, puis « Équipe 0.0 » : l'empreinte garde l'ancienne forme,
    sinon chaque pari de ce type déjà annoncé repartirait une seconde fois
    sur Telegram au changement de libellé."""
    selection = s.get("selection_name", "?")
    if s.get("market_key") == "spreads_away" and str(selection).endswith(" 0.0"):
        selection = str(selection)[:-4] + " -0.0"
    return (f"{s.get('match_id') or s.get('match', '?')}:"
            f"{s.get('market_key', '?')}:{selection}")


def _cle_annonce(s: dict) -> str:
    return "alert_signal_" + hashlib.md5(_signal_fingerprint(s).encode()).hexdigest()[:16]


def _dedup_signals_for_telegram(sb, signals: list) -> list:
    """Écarte les paris déjà annoncés il y a moins de _SIGNAL_ALERT_TTL_H.

    Le tick REPRICE ré-émet le même slate chaque heure : sans ceci, chaque
    pari repasserait sur Telegram ~23×/jour. La clé identifie le PARI
    (match, marché, sélection), pas le tick. 24 h : un pari est annoncé UNE
    fois par le scan ; les rappels sont l'affaire du digest (run_rapport,
    section ⏳). Sans Supabase, tout passe (mieux vaut un doublon qu'un
    silence).

    NE POSE PLUS le tampon (2026-12-12, audit général) : il était posé ICI,
    avant l'envoi, et `_telegram_signals` ignorait le retour de `_telegram`.
    Telegram en panne (réseau, 429, 5xx) : les paris étaient marqués annoncés
    et ne repartaient jamais — le défaut déjà écrit pour `_alert_once` et
    évité pour `_demander_reactivation`. Le tampon est posé par
    `_marquer_annonces`, APRÈS un envoi accepté."""
    if not sb or not signals:
        return signals
    fresh = []
    for s in signals:
        fp = _signal_fingerprint(s)
        age = _meta_stamp_age_h(sb, _cle_annonce(s))
        if age is not None and age < _SIGNAL_ALERT_TTL_H:
            log.info("Pari déjà annoncé il y a %.1fh — silence (%s)", age, fp[:60])
            continue
        fresh.append(s)
    return fresh


def _marquer_annonces(sb, signals: list) -> None:
    """Pose le tampon de dédup des paris que Telegram vient d'ACCEPTER."""
    if not sb:
        return
    maintenant = datetime.now(timezone.utc).isoformat()
    for s in signals or []:
        _meta_stamp(sb, _cle_annonce(s), maintenant)


def _reactivations_dues(now) -> list[tuple[str, dict]]:
    """Les ligues suspendues dont la date de revue est atteinte. Pure."""
    jour = now.date().isoformat()
    return [(cle, fiche) for cle, fiche in _LIGUES_SUSPENDUES.items()
            if fiche.get("revue") and fiche["revue"] <= jour]


def _question_posee(sb, key: str) -> bool | None:
    """La question `key` a-t-elle déjà été REÇUE ? None si la base ne répond
    pas : on ne sait pas, donc on se tait et on repasse au scan suivant."""
    try:
        res = sb.table("meta").select("value").eq("key", key).limit(1).execute()
    except Exception as e:                                       # noqa: BLE001
        log.warning("question [%s] : lecture meta impossible (%s) — reportée", key, str(e)[:80])
        return None
    return bool(res.data and (res.data[0] or {}).get("value"))


def _demander_reactivation(sb, now) -> None:
    """« Demander réactivation le 2 janvier 2027 » (instruction opérateur du
    2026-12-04) : à partir de la date de revue d'une ligue suspendue, UNE
    question sur Telegram. Rien ne se rouvre ici : la réponse est une
    instruction opérateur (règle 11).

    PAS `_alert_once` : son tampon expire au bout de _ALERT_TTL_H et l'alerte
    repartirait toutes les 6 h. Une question se pose UNE fois : la clé meta
    (datée par la revue, sans expiration) n'est posée qu'APRÈS un envoi
    accepté ; tant qu'il échoue, chaque scan standard repose la question —
    sinon la ligue resterait suspendue sans que personne ne le sache.
    (`_alert_once` posait en plus son tampon même quand Telegram refusait le
    message, vécu les 28 et 29/10 ; corrigé le 2026-12-13.)
    Sans Supabase, ou base muette : silence, on repasse au scan suivant."""
    if not sb:
        return
    for cle, fiche in _reactivations_dues(now):
        key = f"alert_reactivation_{cle}_{fiche['revue']}"
        if _question_posee(sb, key) is not False:
            continue
        text = (f"⏸ {fiche.get('libelle') or cle} suspendue depuis le "
                f"{fiche.get('depuis', '?')} — la réactiver ?")
        log.warning("QUESTION [%s] %s", key, text)
        if _telegram(text):
            _meta_stamp(sb, key, datetime.now(timezone.utc).isoformat())
        else:
            log.warning("QUESTION [%s] non reçue — reposée au prochain scan standard", key)


def _alert_oddsapi_pool_if_dead(sb) -> None:
    """Tier 1 vide : si c'est parce que TOUTES les clés du pool sont mortes,
    le dire en clair — c'est une action humaine, pas une panne transitoire."""
    st = _odds_pool_status()
    if st["total"] == 0:
        _alert_once(sb, "alert_oddsapi_nokey",
                    "🔑 *OddsAPI : aucune clé configurée* — ni `ODDS_API_KEYS`/`ODDS_API_KEY` "
                    "dans app_secrets ni dans l'environnement. Tier 1 à l'arrêt.")
    elif st["live"] == 0:
        _alert_once(sb, "alert_oddsapi_pool_dead",
                    f"🔑 *OddsAPI : {st['dead']}/{st['total']} clé(s) épuisée(s)/invalide(s)* "
                    f"({st['reason']}).\nTier 1 à l'arrêt jusqu'à rotation :\n"
                    f"`python scripts/rotate_odds_key.py --add <nouvelle_clé>`\n"
                    f"(plusieurs clés = bascule automatique, plus de scan perdu)")


def _prob_home(block: dict) -> float:
    """Probabilité DÉVIGORISÉE du côté domicile pour un carnet 1X2 (ou 1-2).

    Sert à comparer deux sources sharp entre elles, et rien d'autre : côté
    sharp, dévigoriser est exactement ce qu'on cherche à faire (estimer une
    probabilité), à l'inverse du côté soft — voir `core.math_engine`.
    Rend 0.0 sur carnet inexploitable.
    """
    o1 = float(block.get("1") or 0)
    o2 = float(block.get("2") or 0)
    ox = float(block.get("X") or 0)
    if o1 <= 1.01 or o2 <= 1.01:
        return 0.0
    probs = _devig([o1, ox, o2]) if ox > 1.01 else _devig([o1, o2])
    return probs[0] if probs else 0.0


def _sharp_divergence_pts(a: dict, b: dict) -> float | None:
    """Écart entre deux carnets SHARP, en POINTS de probabilité.

    En points et non en pourcentage relatif : un seuil relatif crie au loup
    sur tout outsider (0,02 → 0,03 est +50 % relatif mais 1 point réel) et
    reste muet sur les favoris, où le point de probabilité coûte le plus cher.
    C'est la même leçon que `core/source_adapter.py`.

    Rend None quand la comparaison n'est pas possible — auquel cas on ne juge
    PAS : une source illisible n'est pas une source en désaccord.
    """
    pa, pb = _prob_home(a), _prob_home(b)
    if pa <= 0.0 or pb <= 0.0:
        return None
    return round(abs(pa - pb) * 100, 3)


def _poser_lignes_sharp(m: dict, bf: dict, log) -> None:
    """Pose les totals/handicaps de l'exchange sur le match, s'ils manquent.

    POURQUOI CE GESTE MANQUAIT À LA CONTRE-EXPERTISE (2026-08-27)
    ------------------------------------------------------------
    Ces deux affectations vivaient dans le seul rôle BOUCHE-TROU de
    `_enrich_from_exchange`. Conséquence : dès qu'un match avait DÉJÀ un prix
    sharp 1X2 — ce que servent titan007 et la recherche web sur la quasi-
    totalité du foot — l'enrichissement partait en contre-expertise, et les
    totals/handicaps de l'exchange étaient jetés au passage.

    Or aucune autre source ne les cote : titan007 ne rend que du 1X2, et le
    plan gratuit d'odds-api.io ne sert AUCUN book sharp (« sharp or exchange
    books are only available on our paid plans », relevé le 2026-08-27).
    `totals_pinnacle` et `spreads_pinnacle` restaient donc vides, la garde
    d'entrée de `run()` (« les deux côtés ou rien ») n'était jamais franchie,
    et `_process_totals`/`_process_spreads` n'étaient JAMAIS APPELÉS. Deux
    marchés sur trois étaient morts, en silence.

    Symptôme qui aurait dû alerter : le run du 2026-08-27 19:20 ne porte pas
    un seul `LINESKIP` — alors que Matchbook cotait ce jour-là 55 totals et
    40 handicaps. Une garde qui ne refuse jamais rien, ici, n'était pas
    franchie : elle n'était pas ATTEINTE.

    N'écrase jamais un prix sharp déjà posé par une autre source.
    """
    poses = []
    for cle, cible in (("totals", "totals_pinnacle"), ("spreads", "spreads_pinnacle")):
        if bf.get(cle) and not m.get(cible):
            m[cible] = bf[cle]
            poses.append(cle)
    if poses:
        log.info("LIGNES  | %s — %s pose %s (seule référence sharp sur ces marchés)",
                 m.get("match", "?"), bf.get("_source", "exchange"), " + ".join(poses))


# Échantillon loggé par sport par `_diagnostic_sans_sharp` — un log lisible,
# pas un inventaire (mesure du 2026-09-29 : ~137 écartés sur un seul scan).
SANS_SHARP_ECHANTILLON = 10


def _diagnostic_sans_sharp(ecartes: list, pools: list, log) -> dict[str, int]:
    """Nomme, pour les matchs du Tier 2 écartés « Échec prix Sharp », le prix
    sharp le plus proche par le NOM (`core.exchange_match.candidat_proche`).
    Ne pose AUCUN prix : c'est une MESURE, pour trancher combien de ces refus
    sont un nom que `lookup_exchange` n'a pas su apparier (« Köln » /
    « Cologne ») plutôt qu'un marché sans sharp. Décision pré-enregistrée
    (mesure du 2026-09-29) : sous 5 % des écartés, rien ne se construit.

    Rend {sport: nombre de « nom probable »}. Ne lève jamais : un diagnostic
    ne coûte pas un scan."""
    probables: dict[str, int] = {}
    try:
        lignes = _preparer_candidats([row for pool in pools if isinstance(pool, dict)
                                      for row in pool.values()])
        par_sport: dict[str, list] = {}
        for m in ecartes:
            c = _candidat_proche(m, lignes)
            sp = m.get("sport") or "?"
            par_sport.setdefault(sp, []).append((m, c))
            if _nom_probable(c):
                probables[sp] = probables.get(sp, 0) + 1
        for sp, items in sorted(par_sport.items()):
            # Les noms probables d'abord : ce sont eux que la mesure cherche.
            items.sort(key=lambda mc: (not _nom_probable(mc[1]), -(mc[1][1] if mc[1] else 0)))
            for m, c in items[:SANS_SHARP_ECHANTILLON]:
                proche = (f"proche : {c[0]} ({c[1]:.2f}/{c[2]:.2f})" if c
                          else "aucun candidat au même horaire")
                log.info("SANS SHARP | %s | %s (%s) — %s%s", sp, m.get("match", "?"),
                         m.get("league", "?"), proche,
                         " — NOM PROBABLE" if _nom_probable(c) else "")
        log.info("TIER 2 | écartés sans sharp dont le nom est probablement apparié "
                 "ailleurs : %s", ", ".join(f"{sp}={probables.get(sp, 0)}/{len(it)}"
                                            for sp, it in sorted(par_sport.items())) or "—")
    except Exception as e:
        log.warning("diagnostic sans sharp : %s", e)
    return probables


def _enrich_from_exchange(items: list, prices: dict, log) -> int:
    """Confronte l'exchange au prix sharp, et le pose quand il n'y en a pas.

    DEUX RÔLES, et c'est le changement du 2026-08-27 (A5).

    1. CONTRE-EXPERTISE — le rôle qui compte. Jusqu'ici cette fonction faisait
       `continue` dès qu'un prix sharp existait : Matchbook n'était consulté
       que sur les matchs SANS Pinnacle. Or api-sports (retiré le 2026-09-03)
       servait alors Pinnacle sur 100 % de ses matchs foot, et 100 % des
       signaux étaient du foot — l'exchange était donc écarté PRÉCISÉMENT sur
       les matchs qui portaient les signaux.
       Câblé en bouche-trou, il ne pouvait pas faire le seul travail qui
       compte : repérer un Pinnacle PÉRIMÉ, qui est la fabrique à faux edge.
       Un prix sharp périmé produit un edge qui n'existe pas, et rien en aval
       ne peut le distinguer d'un vrai.
       Désormais, quand les DEUX prix existent :
         · divergence > `_EXCHANGE_DIVERGENCE_PTS` points de probabilité → on
           REFUSE le match entier (`_sharp_conflict`). Deux avis sharp
           indépendants qui se contredisent ne peuvent pas être tous les deux
           à jour ; on ne choisit pas lequel croire, le désaccord EST
           l'information ;
         · sinon → l'exchange entre au CONSENSUS (`odds_exchange`) sans jamais
           écraser Pinnacle, qui reste la référence.

    2. BOUCHE-TROU — inchangé. Sans prix sharp (ou avec un prix marqué
       `_estimated`, sans producteur depuis le 2026-09-02 mais gardé par
       deux tests), l'exchange le pose : c'est ce qui rend un edge
       calculable sur les matchs d'odds-api.io.

    Appelée DEUX fois par scan, et c'est le point important : une seule fois
    ne suffit pas. Le Tier 1.5 s'exécute avant le Tier 2, donc les matchs
    ramenés par odds-api.io/titan007 n'existent pas encore au moment du
    premier passage — avec un seul appel ils repartaient sans prix sharp, donc sans edge
    calculable, donc sans signal (constaté sur le run Golden Hour du
    2026-08-20 19:07 : 10 marchés Matchbook chargés, 0 match à enrichir).

    Le second appel a lieu AVANT le tri sharp du Tier 2 : chaque match servi
    par l'exchange est un match de plus qui garde son edge calculable au lieu
    d'être écarté « Échec prix Sharp ».

    ⚠️ N'écrit toujours RIEN dans le prix de clôture : `capture_from_exchange`
    reçoit le dict de prix BRUT, jamais ces matchs enrichis (voir sa
    docstring). Le rôle 1 renforce cet invariant plutôt que de l'affaiblir —
    il n'écrase jamais `odds_pinnacle`.

    Renvoie le nombre de matchs ENRICHIS (rôle 2). Les contre-expertises ne
    sont pas comptées : elles ne posent aucun prix.
    """
    enriched = 0
    for m in items:
        bf = _lookup_exchange(m, prices)
        if not (bf and bf.get("1", 0) > 1.01 and bf.get("2", 0) > 1.01):
            continue

        # Hors football, un exchange qui cote le NUL publie un 1X2 de TEMPS
        # RÉGLEMENTAIRE (Smarkets `WINNER_3_WAY`, 2e division tchèque), pas
        # la moneyline prolongation comprise que cote le book soft. Le poser
        # en prix sharp faisait déviguer deux issues sur trois : 1,70 / 4,80
        # donnait 73,9 % au favori au lieu de ~70 (signal 10604, 2026-09-30).
        # Ni bouche-trou ni contre-expertise : ses totaux et handicaps sont
        # de la même famille de marchés. Sport inconnu → règle muette.
        sport = (m.get("sport") or "").lower()
        if sport and sport != "soccer" and _nul_cote(bf):
            log.info("1X2 RÉGL. | %s — %s cote le nul (@ %.2f) hors football : prix de "
                     "temps réglementaire, pas une moneyline — exchange ignoré",
                     m.get("match", "?"), bf.get("_source", "exchange"),
                     float(bf.get("X") or 0))
            continue

        pin = m.get("odds_pinnacle") or {}
        a_un_sharp = (pin.get("1", 0) > 1.01 and pin.get("2", 0) > 1.01
                      and not m.get("_estimated"))

        # ── Rôle 1 : contre-expertise ────────────────────────────────────
        if a_un_sharp:
            ecart = _sharp_divergence_pts(pin, bf)
            if ecart is None:
                continue          # incomparable : on ne juge pas
            if ecart > _EXCHANGE_DIVERGENCE_PTS:
                m["_sharp_conflict"] = {
                    "pts": ecart, "limite": _EXCHANGE_DIVERGENCE_PTS,
                    "source": bf.get("_source", "exchange"),
                }
                log.warning("CONFLIT SHARP | %s — Pinnacle et %s divergent de "
                            "%.2f pts de probabilité (> %.2f) — match REFUSÉ, "
                            "l'un des deux prix est périmé",
                            m.get("match", "?"), bf.get("_source", "exchange"),
                            ecart, _EXCHANGE_DIVERGENCE_PTS)
                continue
            m["odds_exchange"] = {"1": bf["1"], "X": bf.get("X", 0.0), "2": bf["2"]}
            # L'écart mesuré part avec le signal (sql/migrate_v10_22) : la
            # seule donnée du ledger qui dise À QUEL POINT deux avis sharp
            # s'accordaient à l'entrée — jusqu'ici calculé, loggé, jeté.
            m["_sharp_divergence_pts"] = round(ecart, 3)
            # Loggé À CHAQUE comparaison, pas seulement aux refus : le seuil
            # a été posé sur 5 paires liquides et sa vraie distribution ne
            # peut venir que de la production (voir constants).
            log.info("CONTRE-EXP | %s — %s d'accord avec Pinnacle à %.2f pt "
                     "près, entre au consensus",
                     m.get("match", "?"), bf.get("_source", "exchange"), ecart)
            # L'exchange vient d'être reconnu D'ACCORD avec Pinnacle : son
            # carnet n'est pas périmé, et ses totals/handicaps sont la seule
            # référence sharp qui existe pour ces marchés — voir
            # `_poser_lignes_sharp`.
            _poser_lignes_sharp(m, bf, log)
            continue

        # ── Rôle 2 : bouche-trou ─────────────────────────────────────────
        src = bf.get("_source", "exchange")
        m["odds_pinnacle"] = {"1": bf["1"], "X": bf.get("X", 0.0), "2": bf["2"]}
        m["_exchange"] = src
        m.pop("_estimated", None)
        _poser_lignes_sharp(m, bf, log)
        enriched += 1
        log.info("💹 %s enrichi — %s (%.2f / %.2f)%s", src, m["match"], bf["1"], bf["2"],
                 "".join(f" +{k}" for k in ("totals", "spreads") if bf.get(k)))
    if enriched:
        log.info("💹 Exchange: %d matchs enrichis (prix sharp réel)", enriched)
    return enriched


def _repartir_par_sport(items: list, plafond: int) -> list:
    """Au plus `plafond` matchs, pris À TOUR DE RÔLE dans chaque sport, en
    gardant l'ordre de chaque sport (celui des sources : priorité de ligue,
    zone jouable). Sous le plafond, tout passe. Voir la sélection du Tier 2
    dans `run` : couper la liste brute ne laissait que du foot."""
    if len(items) <= plafond:
        return list(items)
    files: dict[str, list] = {}
    for m in items:
        files.setdefault(m.get("sport") or "?", []).append(m)
    out: list = []
    rang = 0
    while len(out) < plafond:
        pris = False
        for file in files.values():
            if rang < len(file) and len(out) < plafond:
                out.append(file[rang])
                pris = True
        if not pris:
            break
        rang += 1
    return out


def _plafonner_tier2(matches: list, tier2: list, plafond: int, log) -> list:
    """Le plafond du Tier 2, posé APRÈS le périmètre (2026-11-10).

    `matches` : ce que `_filtrer_perimetre` a gardé (Tier 1 + Tier 2).
    `tier2`   : les matchs du Tier 2 tels qu'ils y sont ENTRÉS (identité des
    objets — le filtre rend les mêmes dictionnaires). Le Tier 1 n'est jamais
    coupé ; le Tier 2 l'est à `plafond`, à tour de rôle par sport.

    Avant, la coupe précédait le filtre. Mesuré sur les quatre scans standard
    du 2026-11-10 : 123 à 141 matchs avec prix sharp, 50 retenus, puis 22 à 28
    seulement réglables — Challengers (7 à 11 des 13 places du tennis), AHL
    (6 des 12 du hockey), Eurocup/FIBA (les 12 du basket) prenaient la place
    de matchs réglables jamais regardés (Musetti–Samuel, Kostyuk–Pegula à
    13:10). Une place ne se donne plus qu'à un match qu'on saura régler."""
    ids = {id(m) for m in tier2}
    gardes_t2 = [m for m in matches if id(m) in ids]
    retenus = _repartir_par_sport(gardes_t2, plafond)
    par_sport: dict[str, int] = {}
    for m in retenus:
        par_sport[m.get("sport") or "?"] = par_sport.get(m.get("sport") or "?", 0) + 1
    if tier2:
        log.info("TIER 2 | %d match(s) avec prix sharp, %d au périmètre, %d retenu(s) "
                 "(plafond %d réparti par sport, posé APRÈS le périmètre) : %s",
                 len(tier2), len(gardes_t2), len(retenus), plafond,
                 ", ".join(f"{sp}={n}" for sp, n in sorted(par_sport.items())) or "—")
    if len(retenus) == len(gardes_t2):
        return matches
    coupes = {id(m) for m in gardes_t2} - {id(m) for m in retenus}
    return [m for m in matches if id(m) not in coupes]


def _heartbeat(sb, scan_time: datetime, matches: int | None, signals: int | None):
    """matches/signals à None = tick qui n'a PAS scanné (REPRICE à cache vide,
    sortie anticipée) : il rafraîchit `at` pour prouver sa vie, mais CONSERVE
    les comptes du dernier scan réel. Le step REPRICE du même tick écrasait
    « 41 matchs » par « 0 » six secondes après le scan — le dashboard annonçait
    un slate vide alors que le scan venait d'en voir 41 (2026-08-28).

    `scan_at` DATE ces comptes. Sans lui, `at` (l'heure du tick) et `matches`
    (l'heure du dernier vrai scan) étaient affichés comme un seul couple :
    le 2026-09-04 le dashboard annonçait « Dernier scan 07:30 · 33 analysés »
    alors que le tick de 07:30 était un reprice qui n'avait rien analysé, les
    33 datant de 04:46. Le report reste — c'est le correctif du 2026-08-28 —
    mais il ne se fait plus passer pour du frais."""
    try:
        scan_at = scan_time.isoformat()
        if matches is None or signals is None:
            prev = {}
            try:
                row = sb.table("meta").select("value").eq("key", "last_scan").maybe_single().execute()
                if row.data:
                    prev = json.loads(row.data["value"]) or {}
            except Exception:
                prev = {}
            # `scan_at` remonte d'un cran à chaque tick muet : c'est la date du
            # dernier scan RÉEL, pas celle du dernier report.
            scan_at = prev.get("scan_at") or prev.get("at") or scan_at
            matches = prev.get("matches", 0) if matches is None else matches
            signals = prev.get("signals", 0) if signals is None else signals
        sb.table("meta").upsert({
            "key":        "last_scan",
            "value":      json.dumps({
                "at":      scan_time.isoformat(),
                "scan_at": scan_at,
                "matches": matches,
                "signals": signals,
            }),
            "updated_at": scan_time.isoformat(),
        }, on_conflict="key").execute()
        log.info("Heartbeat: last_scan updated (%d matchs, %d signaux du scan de %s)",
                 matches, signals, scan_at[11:16])
    except Exception as e:
        log.error("Supabase heartbeat: %s", e)




def _archive_before_purge(sb, signals: list):
    """Archive les signaux actifs dans ai_learning_ledger avant purge
    (outcome=expired, CLV nul : voir la règle 14 plus bas).

    Passe par core.db.log_to_ledger — l'insert manuel qu'il remplace
    OMETTAIT clv_pct_real, kelly_pct, sharp_prob et les closing_* : tous les
    expirés arrivaient au ledger avec un CLV réel NULL, ce qui affamait le
    `n` de learning_layer._clv_stats (le CLV converge ~3x plus vite que le
    win-rate — c'est l'échantillon qu'on ne peut pas se permettre de jeter).
    log_to_ledger porte aussi la dégradation colonne par colonne et le log
    CRITICAL en dernier recours : le contrat « un signal purgé ne disparaît
    jamais sans trace » reste tenu."""
    if not signals:
        return
    # RÈGLE 14 (2026-12-12, audit général) : ce chemin passait encore
    # `xbet_odd / pinnacle_price − 1` — l'edge d'ENTRÉE re-dérivé — comme CLV,
    # écrit dans `clv_final` et `was_clv_positive`. L'incident du 2026-09-09
    # l'avait retiré des trois autres écritures ; celle-ci était oubliée
    # (0 ligne `expired` au ledger à ce jour : rien n'a été écrit faux).
    # Sans prix postérieur observé, la colonne reste NULLE.
    for sig in signals:
        _log_to_ledger(sb, sig, None, "expired")
    log.info("Archived %d signals to ledger before purge", len(signals))



_STARVED_TTL_H = 24   # au-delà, le marqueur est considéré comme périmé


def _settlement_affame(sb) -> bool:
    """`meta.settlement_starved_at` est-il frais ? Jamais bloquant."""
    try:
        res = (sb.table("meta").select("value").eq("key", "settlement_starved_at")
               .limit(1).execute())
        rows = res.data or []
        if not rows:
            return False
        pose = datetime.fromisoformat(str(rows[0]["value"]).replace("Z", "+00:00"))
        if pose.tzinfo is None:
            pose = pose.replace(tzinfo=timezone.utc)
        frais = (datetime.now(timezone.utc) - pose) < timedelta(hours=_STARVED_TTL_H)
        if frais:
            log.warning("PURGE | famine de settlement signalée le %s — fenêtre portée "
                        "à 96 h pour ne pas détruire d'échantillon", pose.isoformat()[:16])
        return frais
    except Exception as e:                                       # noqa: BLE001
        log.debug("lecture settlement_starved_at: %s", e)
        return False

# Âge au-delà duquel un signal actif SANS coup d'envoi lisible est purgé.
_PURGE_AGE_SANS_DATE_H = 48


def _perime(sig: dict, now: datetime, heures_match: int) -> bool:
    """Ce signal ACTIF doit-il être archivé (`expired`) puis purgé ? Pur.

    UNE horloge par signal, jamais deux :
      · coup d'envoi lisible → `heures_match` après LUI (48 h, 96 h en
        famine de settlement) ;
      · sinon → `_PURGE_AGE_SANS_DATE_H` après l'émission.

    Jusqu'au 2026-10-01 la purge appliquait les DEUX à tout signal, et la
    règle d'âge (« >48h old », comptée depuis l'émission) gagnait toujours
    sur un signal émis tôt. Depuis que la zone jouable va jusqu'à T-24 h
    (2026-09-22), elle coupait le règlement ~24 h après le coup d'envoi —
    sous les 36 h de `audit_engine.EXPIRE_AFTER_H` — et ignorait la famine,
    qui ne doublait que la fenêtre du coup d'envoi. Vécu : signal 10547
    (WTA Pékin, émis le 29/09 à 11:21, match reporté au 01/10), expiré à
    12:31 alors qu'ESPN publiait le score depuis 11:00 et que l'audit
    suivant l'aurait réglé. Voir INCIDENTS.md « La purge d'âge expirait un
    signal que l'audit allait régler »."""
    coup = _coup_d_envoi(sig.get("match_time")) if sig.get("match_time") else None
    if coup is not None:
        return now - coup > timedelta(hours=heures_match)
    emis = _coup_d_envoi(sig.get("created_at")) if sig.get("created_at") else None
    return emis is not None and now - emis > timedelta(hours=_PURGE_AGE_SANS_DATE_H)


def _purge_old_signals(sb):
    """Delete stale signals. IMPROVED: batched operations + better logging."""
    maintenant = datetime.now(timezone.utc)
    cutoff_48h = (maintenant - timedelta(hours=_PURGE_AGE_SANS_DATE_H)).isoformat()

    # ── Past-match purge — scoped to status=active AND a real grace window ──
    # BUGFIX #1 (earlier): this used to be `.lt("match_time", now_iso)` with
    # no status filter, deleting settled/closed/expired signals instantly.
    # Scoping to status=active fixed THAT, but not the actual starvation —
    # core/audit_engine.py's fetch_pending() deliberately waits
    # SETTLEMENT_GRACE_H (4h, see audit_engine.py) past match_time before a
    # signal is even eligible for settlement, and only runs every 6h. This
    # purge ran on every scan (golden_hour ~30min, engine ~2-3h) with a bare
    # `lt("match_time", now_iso)` cutoff — i.e. zero grace — so it deleted
    # every signal the instant its match ended, hours before audit's own
    # grace period even opened. Confirmed live 2026-07-09: signals 6994/6977
    # (WNBA, match_time 07-08 23:30 UTC) were gone by the next golden_hour
    # run at 01:09 UTC (+1h39), audit never got a chance — this is the real
    # root cause of the long-running ai_learning_ledger drought, not just a
    # one-off. BUGFIX #2: give audit generous headroom (grace period + several
    # 6h audit cycles, consistent with the 48h window used elsewhere in this
    # function) before purging an active-but-unsettled signal at all.
    # BUGFIX #3 (2026-07-21): 24h was too tight once audit_engine.py started
    # RETRYING signals it could not settle (EXPIRE_AFTER_H=36h) instead of
    # expiring them on the first search failure. A retried signal must survive
    # long enough to reach its terminal audit — purging at 24h would delete it
    # mid-retry and it would never reach ai_learning_ledger at all. 48h matches
    # the window already used elsewhere in this function and leaves a full 6h
    # audit cycle of headroom past EXPIRE_AFTER_H.
    # ── Famine de settlement : on ne purge pas ce qu'on n'a pas pu lire ──
    # Un signal non réglé part en `expired`, et learning_layer._clv_stats
    # exclut ces lignes : une panne de recherche de score ne retarde pas
    # l'apprentissage, elle DÉTRUIT l'échantillon. Le 2026-08-26, les deux
    # chemins de score étaient morts en même temps (Tavily HTTP 432, Groq
    # compound-mini en limite par minute) et un audit a rendu « 0 settled |
    # 52 skipped » — 52 échantillons condamnés par une panne d'API.
    # `core/audit_engine` pose `meta.settlement_starved_at` dans ce cas ; tant
    # qu'il est frais, on double la fenêtre. BORNÉ à 96 h : au-delà, le score
    # n'est plus retrouvable de toute façon et laisser gonfler la table
    # créerait une seconde panne pour en éviter une première.
    _heures_purge = 96 if _settlement_affame(sb) else 48
    # Candidats : actifs émis depuis plus de 48 h. C'est un sur-ensemble de
    # tout ce que `_perime` peut retenir — un coup d'envoi vieux de 48 h ou
    # plus appartient à un signal émis avant lui (garde « MATCH PASSÉ » de
    # `_emit`). Le tri se fait en Python, par signal, puis on archive et on
    # supprime EXACTEMENT les mêmes lignes : avant le 2026-10-01 l'archivage
    # et les deux suppressions suivaient trois filtres différents.
    try:
        candidats = (sb.table("signals")
                     .select("*")
                     .eq("status", "active")
                     .lt("created_at", cutoff_48h)
                     .execute()).data or []
    except Exception as e:
        log.warning("PURGE | lecture des périmés impossible (%s) — rien archivé ni purgé", str(e)[:80])
        candidats = []
    perimes = [s for s in candidats if _perime(s, maintenant, _heures_purge)]
    if perimes:
        _archive_before_purge(sb, perimes)
        try:
            res = (sb.table("signals").delete().eq("status", "active")
                   .in_("id", [s["id"] for s in perimes]).execute())
            n = len(res.data or []) if res is not None else 0
            if n:
                dates = sum(1 for s in perimes
                            if s.get("match_time") and _coup_d_envoi(s.get("match_time")))
                log.info("PURGE | %d signal(s) actifs retirés — %d coup d'envoi > %dh, "
                         "%d sans date émis > %dh", n, dates, _heures_purge,
                         len(perimes) - dates, _PURGE_AGE_SANS_DATE_H)
        except Exception as e:
            log.warning("PURGE | suppression des périmés refusée (%s) — archivés, restés actifs", str(e)[:80])
    gardes = len(candidats) - len(perimes)
    if gardes:
        log.info("PURGE | %d signal(s) émis depuis plus de %dh GARDÉS actifs — coup d'envoi "
                 "à moins de %dh, l'audit peut encore les régler",
                 gardes, _PURGE_AGE_SANS_DATE_H, _heures_purge)

    # ── Purge Rules (more efficient than 13 individual calls) ──────────
    # active_only=True: these are data-quality gates meant to discard bad
    # ACTIVE candidates before betting — NOT to be applied to settled/closed/
    # expired rows, which must survive for the 48h /ledger + /audit window
    # (see the status='active' scoping rationale above). A settled signal
    # can legitimately have edge_pct > 10 (MAX_EDGE caps it at 15, not 10 —
    # 10-15% is merely a pre-bet SUSPECT_DATA trigger, not a data error once
    # the outcome is known) and must not be deleted for that reason alone.
    # (La règle `status=pending` a été retirée le 2026-09-02 : rien dans le
    # dépôt n'écrit jamais ce statut — seul un état d'API externe porte ce
    # nom, core/odds_api_io.py. Règle morte depuis sa création.)
    # (La règle d'âge « >48h old » a été retirée le 2026-10-01 : elle vit
    # dans `_perime`, une horloge par signal — voir sa docstring.)
    purge_rules = [
        ("gt",  "edge_pct", 15.0,                                       "edge > 15% (hard cap)",           True),
        ("lte", "edge_pct", _PURGE_EDGE_FLOOR,                          f"edge <= {_PURGE_EDGE_FLOOR}% (bruit)", True),
        ("lte", "sharp_prob", 0.0,                                       "sharp_prob <= 0",                 True),
        ("is_", "market", "null",                                        "null market",                      True),
        ("is_", "sharp_prob", "null",                                    "sharp_prob=null",                 True),
        ("eq",  "risk_flag", "SUSPECT_DATA",                            "SUSPECT_DATA",                     True),
        ("lte", "xbet_odd", 1.01,                                       "xbet_odd <= 1.01",                True),
        ("lte", "pinnacle_price", 1.01,                                 "pinnacle_price <= 1.01",           True),
    ]

    for op_type, field, value, label, active_only in purge_rules:
        try:
            query = sb.table("signals").delete()
            if active_only:
                query = query.eq("status", "active")
            if op_type == "eq":
                query = query.eq(field, value)
            elif op_type == "lt":
                query = query.lt(field, value)
            elif op_type == "gt":
                query = query.gt(field, value)
            elif op_type == "lte":
                query = query.lte(field, value)
            elif op_type == "is_":
                query = query.is_(field, value)
            res = query.execute()

            # Une destruction ne doit jamais être muette (« aucune réduction
            # silencieuse », .env.example) : jusqu'au 2026-09-02 ces retraits
            # n'étaient visibles qu'en DEBUG_MODE. Le silence reste la norme
            # quand la règle n'a rien retiré.
            n = len(res.data or []) if res is not None else 0
            if n:
                log.info("PURGE | %d signal(s) actifs retirés — %s", n, label)
            elif DEBUG_MODE:
                log.debug("Purged: %s (0 ligne)", label)
        except Exception as e:
            log.warning("PURGE | règle « %s » en échec : %s", label, str(e)[:80])

    # SUSPECT_DATA purge, scoped to match _emit()'s creation-time suspect_cap
    # exactly (h2h: 10%, totals/spreads: 15% — the >15% hard cap above already
    # covers everyone past that). A flat >10% purge here previously deleted
    # legitimate totals/spreads signals in the 10-15% band within one purge
    # cycle of being created — e.g. a HIGH_VALUE 11.4% totals signal purged
    # ~1h after creation, before it could ever settle. See _emit()'s comment
    # on suspect_cap for why 10-15% is valid for non-h2h markets.
    try:
        (sb.table("signals").delete()
         .eq("status", "active")
         .eq("market_key", "h2h")
         .in_("sport", list(_MAJOR_SPORTS))
         .gt("edge_pct", _SUSPECT_EDGE)
         .execute())
    except Exception as e:
        log.warning("PURGE | règle h2h SUSPECT en échec : %s", str(e)[:80])

    # ── Legacy market_key cleanup ──────────────────────────────────────
    # Scopé `status='active'` comme toute purge (2026-09-29) : ces deux
    # DELETE ne l'étaient pas. Aucune ligne n'y répond aujourd'hui (plus rien
    # n'écrit `totals`/`spreads` nus ni « Moneyline » en foot), mais une
    # purge non scopée détruirait des lignes RÉGLÉES le jour où un libellé
    # reviendrait — c'est la panne qui a affamé le ledger des mois durant.
    for legacy_key in ("totals", "spreads"):
        try:
            sb.table("signals").delete().eq("status", "active").eq("market_key", legacy_key).execute()
            if DEBUG_MODE:
                log.debug("Purged legacy market_key='%s'", legacy_key)
        except Exception as e:
            log.warning("PURGE | market_key hérité « %s » en échec : %s", legacy_key, str(e)[:80])
    try:
        sb.table("signals").delete().eq("status", "active").eq("sport", "soccer").eq("market", "Moneyline").execute()
    except Exception as e:
        log.error("Supabase purge (soccer Moneyline): %s", e)

    # ── Tampons de dé-doublonnage Telegram expirés ────────────────────
    # `alert_signal_<empreinte>` ne sert que _SIGNAL_ALERT_TTL_H (24 h) ; rien
    # ne les retirait : 191 clés au 2026-09-29, ~8 de plus par jour, qui
    # noyaient `ops.py status`. Marge d'une semaine : jamais un tampon vivant.
    try:
        seuil = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        res = (sb.table("meta").delete().like("key", "alert_signal_%")
               .lt("updated_at", seuil).execute())
        n = len(res.data or []) if res is not None else 0
        if n:
            log.info("PURGE | %d tampon(s) alert_signal_* de plus de 7 jours retirés de meta", n)
    except Exception as e:
        log.warning("PURGE | tampons alert_signal_* en échec : %s", str(e)[:80])


def _noter_refus(raison: str, seuil: float, ecart: float, log, sb, now, name, sport, league,
                 mkt_key, mkt_label, executable_odd, pin_odd, sharp_prob, emoji, **appel) -> None:
    """Note À PART (_REFUS_DU_SCAN) un pari que la barre `raison` vient de
    refuser de justesse — core.constants.REFUS_DE_JUSTESSE.

    Le pari est REJOUÉ dans `_emit` en mode mesure : barre abaissée à `seuil`
    pour `sous_seuil`, porte du pire cas levée pour `pire_cas`, TOUTES les
    autres portes intactes (plafonds, cote, Kelly, sport retiré). Rien n'est
    recopié de `_emit`, et rien ne revient dans la liste des vrais paris :
    l'appelant fait son `return` comme avant. Scans standard seulement (un
    tick REPRICE recompare un prix soft en cache, ce n'est pas un refus à
    mesurer). Un refus qui serait AUSSI au-dessus du plafond d'edge n'est pas
    gardé : il relève d'une autre mesure. `ecart` : ce qui manquait pour
    passer (points d'EV sous le seuil, ou EV du pire cas sous zéro) — c'est
    lui qui classe les refus quand il y en a plus que le plafond par scan.
    Un `sous_seuil` peut AUSSI être non robuste au dévig : la porte du pire
    cas n'est pas rejouée pour lui, à savoir à la lecture."""
    if not _REFUS_DE_JUSTESSE or REPRICE:
        return
    essai: list = []
    _emit(essai, sb, now, _LOG_MUET, name, sport, league, mkt_key, mkt_label,
          executable_odd, pin_odd, sharp_prob, emoji, min_edge=seuil,
          sharp_prob_cons=None, _mesure=True, **appel)
    if not essai or essai[0].get(_CLE_PLAFOND):
        return
    essai[0][_CLE_REFUS] = raison
    essai[0][_CLE_ECART] = float(ecart)
    _REFUS_DU_SCAN.append(essai[0])
    log.info("JUSTESSE | %s %s | %s — EV %+.2f%% refusé (%s) — FANTÔME (mesuré, non envoyé)",
             emoji, name, mkt_label, essai[0].get("edge_pct", 0.0), raison)


def _emit(signals, sb, now, log, name, sport, league, mkt_key, mkt_label,
          executable_odd, pin_odd, sharp_prob, emoji, selection_name="", min_edge=None,
          match_time="", match_id="", sharp_sources=None, consensus_score=None,
          ah0_value: bool = False, sharp_prob_cons=None, dnb_draw_odd: float = 0.0,
          soft_book: str | None = None, sharp_divergence_pts: float | None = None,
          _mesure: bool = False):
    """Calcule l'EV, applique les gates de qualité, collecte le signal.

    `soft_book` : le book d'EXÉCUTION qui fournit `executable_odd`
    (core/execution_books) — persisté dans `signals.soft_book`, affiché sur
    la fiche et dans Telegram. None quand le prix n'est pas attribuable
    (repli sharp, slate d'avant le 2026-09-08) : on l'écrit tel quel plutôt
    que d'étiqueter le prix au book principal, l'artefact du 2026-09-07.

    `sharp_prob_cons` est la borne worst-case de devig_bounds() : quand elle
    est fournie, le signal doit rester EV-positif SOUS LA MÉTHODE DE
    DÉVIGORISATION LA PLUS DÉFAVORABLE pour sortir — c'est le filet standard
    des outils professionnels contre l'edge d'artefact de modèle."""
    # Le plancher EV_EDGE_FLOOR s'applique ICI et pas seulement au chargement
    # des seuils : la règle AH0 (h2h_min_edge=0.8) et tout futur appelant
    # passent par ce point unique. Sous le plancher, on parie l'erreur de
    # mesure du devig, pas un edge.
    effective_min = max(min_edge if min_edge is not None else MIN_EDGE, _EV_EDGE_FLOOR)
    if _mesure:
        # Appel de MESURE (_noter_refus) : le seuil demandé vaut tel quel,
        # sous le plancher compris — c'est précisément ce qu'on mesure.
        effective_min = float(min_edge)
    # Ce qu'il faut pour rejouer CE pari en mesure, si une barre le refuse.
    appel = dict(selection_name=selection_name, match_time=match_time, match_id=match_id,
                 sharp_sources=sharp_sources, consensus_score=consensus_score,
                 ah0_value=ah0_value, dnb_draw_odd=dnb_draw_odd, soft_book=soft_book,
                 sharp_divergence_pts=sharp_divergence_pts)
    if sport in _RETIRED_SPORTS:
        # Retirés le 2026-08-22 (bruit : prix de référence issu d'une recherche
        # web, jamais d'un book sharp). Le garde vit ICI, au point unique
        # d'émission, pour qu'un cache meta résiduel, un slate REPRICE ou un
        # harvest tiers ne puisse plus jamais produire un signal — le
        # settlement des lignes historiques, lui, ne passe pas par _emit.
        log.info("RETIRED | %s %s | %s — sport retiré, aucun signal", emoji, name, mkt_label)
        return
    if sharp_prob <= 0:
        log.info("DISCARD | %s %s | %s — sharp_prob=0 (stale/missing data)", emoji, name, mkt_label)
        return
    edge, status = compute_alpha(executable_odd, sharp_prob, min_edge=effective_min)
    if status == "DISCARD":
        log.info("DISCARD | %s %s | %s — EV %.2f%%", emoji, name, mkt_label, edge)
        # Borne basse STRICTE : la purge retire une ligne active dont l'edge
        # vaut PURGE_EDGE_FLOOR (0,5 %) ou moins, avant tout règlement.
        if not _mesure and 0.0 < edge < effective_min and edge > effective_min - _REFUS_MARGE_PTS:
            _noter_refus(_RAISON_SOUS_SEUIL, max(effective_min - _REFUS_MARGE_PTS, 0.01),
                         effective_min - edge, log,
                         sb, now, name, sport, league, mkt_key, mkt_label,
                         executable_odd, pin_odd, sharp_prob, emoji, **appel)
        return
    if sharp_prob_cons is not None:
        ev_cons = (sharp_prob_cons * executable_odd - 1) * 100
        if ev_cons <= 0:
            log.info("DISCARD | %s %s | %s — EV worst-case %.2f%% <= 0 (médiane %.2f%%) — "
                     "edge non robuste au choix de devig", emoji, name, mkt_label, ev_cons, edge)
            if not _mesure:
                _noter_refus(_RAISON_PIRE_CAS, effective_min, -ev_cons, log,
                             sb, now, name, sport, league, mkt_key, mkt_label,
                             executable_odd, pin_odd, sharp_prob, emoji, **appel)
            return

    # Safety Trigger: edge trop élevé = probable erreur de données.
    # H2H : seuil strict 10% (risque inversion team mapping).
    # Totals/Spreads : seuil large 15% (pas d'inversion possible, lag légitime sur baseball/KBO).
    suspect_cap = _SUSPECT_EDGE if mkt_key == "h2h" else _SUSPECT_EDGE * 1.5
    if edge > suspect_cap and sport in _MAJOR_SPORTS:
        log.warning("SUSPECT | %s %s | %s — Edge=+%.2f%% > %.0f%% — DISCARD",
                    emoji, name, mkt_label, edge, suspect_cap)
        return

    # Plafond d'edge APPRIS (core/learning_layer._top_band_verdict) — plus
    # serré que suspect_cap et propre à chaque sport. Le cap global à 10/15%
    # suppose qu'un edge intermédiaire est crédible ; le ledger dit le
    # contraire là où il a assez de résultats. Mesuré le 2026-08-02 : soccer
    # au-dessus de 6% affichait 36,7% de réussite sur 49 paris pour 47,8%
    # requis, quand la bande 1,5-4% gagnait. Un edge trop gros n'est pas une
    # inefficience, c'est un prix mal apparié.
    # Depuis le 2026-11-17 le refus n'est plus un DISCARD : le signal continue,
    # marqué, et sort FANTÔME `plafond_edge` (_shadow_reason) — voir
    # _RAISON_PLAFOND. Il n'est toujours pas envoyé.
    ceiling = _EDGE_CEILINGS.get(sport)
    au_dessus_du_plafond = ceiling is not None and edge > ceiling
    if au_dessus_du_plafond:
        log.warning("PLAFOND | %s %s | %s — Edge=+%.2f%% > %.1f%% appris — FANTÔME "
                    "(mesuré, non envoyé)", emoji, name, mkt_label, edge, ceiling)

    # Plafond de COTE appris — au-dessus, la sélection n'est pas un favori mais
    # un quasi pile-ou-face que le ledger a prouvé perdant pour ce sport.
    odds_cap = _ODDS_CEILINGS.get(sport)
    if odds_cap is not None and executable_odd > odds_cap:
        log.warning("PLAFOND COTE | %s %s | %s — cote %.2f > %.2f appris — DISCARD",
                    emoji, name, mkt_label, executable_odd, odds_cap)
        return

    # Filtre J+72h : un signal à plus de 72 h du coup d'envoi n'est gardé
    # qu'avec un edge ≥ 2 × ELITE_EDGE.
    if match_time:
        try:
            mt_dt = datetime.fromisoformat(match_time.replace("Z", "+00:00"))
            if mt_dt.tzinfo is None:          # sans fuseau : UTC, comme _kickoff
                mt_dt = mt_dt.replace(tzinfo=timezone.utc)
            hours_ahead_mt = (mt_dt - now).total_seconds() / 3600
            # Match DÉJÀ COMMENCÉ — refus sec, aucune exception d'edge.
            #
            # Ce garde manquait : tout le bloc ne filtrait que le « trop loin »
            # (J+72h, lineup MLB), jamais le « déjà joué ». Constaté le
            # 2026-08-04 dans ai_learning_ledger : 20 paris réglés avec un
            # time_to_match_minutes NÉGATIF, jusqu'à -30 181 min (21 jours dans
            # le passé), exclusivement en mma/esports/tabletennis — les sports
            # dont le match_time vient de la recherche web (Groq/Tavily) et
            # n'est donc pas une donnée de flux vérifiée.
            #
            # Ces lignes « gagnaient » 15 fois sur 20 : on pariait sur des
            # événements déjà disputés, et le settlement retrouvait forcément le
            # bon résultat. C'est ce qui donnait au MMA un 8/8 flatteur et qui
            # gonflait la tranche golden_hour de faux gagnants — un filtre
            # `time_to_match_minutes < 120` embarque tous les négatifs.
            #
            # Corollaire pour toute analyse du ledger : borner par le bas
            # (`between 0 and 120`), les lignes négatives d'avant ce correctif
            # sont toujours en base.
            if hours_ahead_mt < 0:
                log.warning("MATCH PASSÉ | %s %s | %s — coup d'envoi il y a %.0f h "
                            "(match_time=%s) — signal refusé",
                            emoji, name, mkt_label, -hours_ahead_mt, match_time)
                return
            if hours_ahead_mt > 72 and edge < _ELITE_EDGE * 2:
                log.info("J+3 FILTER | %s %s | %s — edge %.2f%% < %.1f%% (T+%.0fh)",
                         emoji, name, mkt_label, edge, _ELITE_EDGE * 2, hours_ahead_mt)
                return
            # MLB Totals lineup filter: starters confirmed ~1h before first pitch.
            # Signals generated >6h before game time are pre-lineup — ERA/matchup
            # not yet priced in. Discard to avoid acting on stale total lines.
            if sport == "baseball" and "totals" in mkt_key and hours_ahead_mt > _MLB_LINEUP_WINDOW_H:
                log.info("MLB LINEUP FILTER | %s | %s — T+%.0fh > 6h (lineup unconfirmed)",
                         name, mkt_label, hours_ahead_mt)
                return
        except (TypeError, ValueError, OverflowError):
            pass

    # Seuil VALUE sport-spécifique — évite LOW_VALUE invisible sur le dashboard
    if sport == "soccer":
        elite = _SOCCER_ELITE_EDGE        # 1.5% — AH0 marché serré
    elif sport in ("basketball", "euroleague_basketball"):
        elite = _BASKETBALL_ELITE_EDGE    # 2.0% — NBA Finales edges typiques 1.5–2.5% (Euroleague : mêmes mécaniques)
    else:
        elite = _ELITE_EDGE               # 2.5% — autres sports
    risk = _risk_flag(edge, elite)
    # Soccer AH0 Value Rule : si la cote DNB du favori > 1.5, upgrade LOW_VALUE → VALUE
    if ah0_value and risk == "LOW_VALUE":
        risk = "VALUE"

    # Mise via core/tax_engine (Kelly fiscalisé, optimisation bornée) — la
    # formule inline qu'il remplaçait ignorait TAX_RATE et surtout n'empêchait
    # pas d'émettre à mise nulle : 37 signaux sur 91 sont partis avec
    # kelly_pct=0, c'est-à-dire refusés par la couche de mise et publiés
    # quand même (constaté le 2026-08-22, concentrés sur les cotes 1,08-1,30).
    kelly_fraction = _KELLY_FRACTION.get(sport, 0.12)   # fraction de Kelly par sport (core.constants)
    kelly_pct = round(_optimal_stake_fraction(sharp_prob, executable_odd,
                                              tax_rate=_TAX_RATE,
                                              kelly_multiplier=kelly_fraction) * 100, 2)
    if kelly_pct <= 0:
        log.info("DISCARD | %s %s | %s — mise Kelly nulle (EV %.2f%% insuffisant après taxe) — "
                 "un signal qu'on ne miserait pas ne sort pas", emoji, name, mkt_label, edge)
        return

    # `dnb_draw_odd` n'est fourni que quand le prix d'entrée est un DNB
    # SYNTHÉTIQUE : il engage alors DEUX jambes chez le même book, et
    # `kelly_pct` est l'exposition TOTALE, pas une mise à poser sur l'équipe.
    # Taire la répartition ferait miser tout sur l'équipe et laisserait une
    # exposition au nul que le calcul d'EV n'a pas modélisée.
    # Aucune MISE n'est proposée (décision opérateur 2026-09-09) : le conseil
    # dit d'où vient l'edge, pas combien miser. `kelly_pct` reste calculé et
    # persisté — il refuse les signaux non misables et pondère le ROI.
    advice = (
        f"EV +{edge:.1f}% — cote soft exécutable {executable_odd:.2f} vs sharp "
        f"{pin_odd:.2f} (prob. dévigorisée {sharp_prob * 100:.1f}%)."
    )
    if dnb_draw_odd and dnb_draw_odd > 1.01:
        part_nul, part_equipe = _dnb_leg_split(dnb_draw_odd)
        advice += (
            f" DNB synthétique — DEUX jambes chez le MÊME book : "
            f"{part_equipe * 100:.1f}% sur {selection_name or name} et "
            f"{part_nul * 100:.1f}% sur le nul (@ {dnb_draw_odd:.2f})."
        )

    # Normalize match_time to ISO UTC (+00:00)
    mt = match_time.replace("Z", "+00:00") if match_time else ""

    log.info("SIGNAL  | %s %s | %s: %s=%.3f Pin=%.3f Edge=+%.2f%% Prob=%.0f%% %s",
             emoji, name, mkt_label, soft_book or "book?", executable_odd, pin_odd, edge,
             sharp_prob * 100, risk)
    signal = {
        "match":          name,
        "league":         league or "",
        "sport":          sport,
        "market":         mkt_label,
        "market_key":     mkt_key,
        "executable_odd": float(executable_odd),
        "pinnacle_price": float(pin_odd),
        "sharp_prob":     float(sharp_prob),
        "edge_pct":       float(edge),
        "risk_flag":      risk,
        "scanned_at":     now.isoformat(),
        "match_time":     mt,
        "match_id":       match_id,
        "status":         "active",
        "selection_name": selection_name or name,
        "soft_book":      soft_book,
        "kelly_pct":      kelly_pct,
        "advice":         advice,
        "sharp_sources":  json.dumps(sharp_sources) if sharp_sources else None,
        "consensus_score": consensus_score,
        # Écart Pinnacle–exchange du MATCH (moneyline), en points de
        # probabilité, mesuré par _enrich_from_exchange ; None quand une
        # seule source sharp cotait le match (sql/migrate_v10_22).
        "sharp_divergence_pts": sharp_divergence_pts,
        "correlation_group": _correlation_group(sport, league or "", mt),
    }
    if au_dessus_du_plafond:
        signal[_CLE_PLAFOND] = True
    signals.append(signal)


def _dnb_draw_odd(bloc: dict, sport: str) -> float:
    """
    Cote du nul QUAND le prix d'entrée est un DNB synthétique, 0.0 sinon.

    Miroir exact de la branche football de `core.math_engine.to_binary` : si la
    source expose un vrai AH 0.0 sur le côté favori, le pari n'a qu'une jambe
    et il n'y a aucune répartition à annoncer. Hors football non plus.
    Diverger de `to_binary` ici ferait annoncer une répartition sur un pari qui
    n'en a pas — ou taire celle d'un pari qui en a une.
    """
    if sport != "soccer":
        return 0.0
    # `bloc` = le 1X2 du book RETENU (core/execution_books.choisir_bloc_h2h) :
    # la cote du nul doit venir du même book que les deux jambes du DNB.
    o = bloc or {}
    o1, o2 = float(o.get("1") or 0), float(o.get("2") or 0)
    if o1 <= 1.01 or o2 <= 1.01:
        return 0.0
    ah0 = float(o.get("ah0_1" if o1 <= o2 else "ah0_2") or 0)
    if ah0 > 1.01:
        return 0.0
    return float(o.get("X") or 0.0)


def _mesurer_outsider(par_book: dict, sport: str, name: str, emoji: str,
                      outsider: str, cle: str, prob: float, log) -> float | None:
    """MESURE SEULE, jamais une émission (2026-09-27) : l'EV du côté que le
    moteur n'évalue pas.

    Hors football, `to_binary` ne teste que le FAVORI du book soft. Mesuré
    le week-end du 26/09 : chaque combat MMA sortait à EV négatif sur ce
    côté (−1,4 à −7 %), la marge de 1xbet/Bet365 sur un combat (~5-8 %)
    dépassant celle de Pinnacle (~3 %). Reste une question ouverte :
    l'OUTSIDER, jamais regardé, porte-t-il un prix trop généreux quand le
    book soft est en retard ? Aucun historique ne permet d'y répondre
    (cache_soft_slate est écrasé à chaque scan), d'où cette ligne de log,
    à zéro crédit.

    Prix : meilleur prix brut de l'outsider parmi les books d'exécution
    (une moneyline hors football n'a qu'une jambe, prendre le meilleur
    book est légitime). Probabilité : 1 − sharp_prob du favori, le même
    devig binaire que le moteur. Lecture prévue après deux week-ends de
    cartes (échéance 2026-10-13) : part des lignes « OUTSIDER » à EV ≥
    seuil du sport, par sport. Élargir l'évaluation aux deux côtés est une
    décision OPÉRATEUR (périmètre : des cotes > 2,0 jamais proposées).

    REVUE DU 2026-10-13, faite le 2026-10-22 — PAS DE GISEMENT. 132 scans
    standard du 11 au 22/10, dernière mesure par match, outsider à EV ≥
    seuil du sport : tennis 0/112 (EV médian −7,25 %), hockey 0/91, MMA 1/19,
    NFL 4/29, basket 4/34. Les rares EV > +20 % ressemblent à des côtés
    inversés ou à des prix périmés. Rien n'a été élargi ; la ligne de log
    reste pour une relecture, sans échéance."""
    meilleur, book_retenu = 0.0, None
    for book, bloc in (par_book or {}).items():
        prix = _prix_executable(bloc or {}, sport, cle)
        if prix > meilleur:
            meilleur, book_retenu = prix, book
    if meilleur <= 1.01 or not 0 < prob < 1:
        return None
    ev = prob * meilleur - 1
    log.info("OUTSIDER | %s %s — %s @ %.2f (%s) · prob sharp %.1f%% · EV %+.2f%% — "
             "mesuré, jamais émis", emoji, name, outsider, meilleur,
             book_retenu or "?", prob * 100, ev * 100)
    return ev


def _mesurer_books_candidats(sb, xbet_matches: list, now, log) -> int:
    """MESURE SEULE, jamais une émission (2026-10-23) : le DNB du favori
    chez chaque book candidat (core/mesure_books), cumulé par jour dans
    `meta.mesure_books_AAAAMMJJ`. Zone jouable et périmètre seulement (ni
    jeunes, ni ligue exclue par l'opérateur). Rend le nombre de matchs
    mesurés. Best-effort : une panne se logge, le scan continue."""
    from core import mesure_books as mb
    from core.source_adapter import LEAGUE_PRIORITY, league_rank
    if not sb:
        return 0
    try:
        motifs = _ligues_exclues(sb)
        retenus = []
        for m in xbet_matches:
            mesure = m.get("_mesure_books")
            if not mesure or (m.get("sport") or "") != "soccer":
                continue
            league = m.get("league") or ""
            if _section_jeunes(league) or _ligue_exclue(league, motifs):
                continue
            try:
                ko = datetime.fromisoformat(str(m.get("commence_time")).replace("Z", "+00:00"))
            except ValueError:
                continue
            minutes = (ko - now).total_seconds() / 60
            if not _PLAYABLE_MIN_MINUTES <= minutes <= _PLAYABLE_MAX_MINUTES:
                continue
            evs = mb.ev_par_book(mesure.get("blocs"), mesure.get("sharp"),
                                 m.get("home") or "", m.get("away") or "")
            if evs:
                retenus.append((m, league, evs))
        if not retenus:
            return 0
        cle = mb.cle_du_jour(now)
        raw = _meta_get(sb, cle)
        try:
            blob = json.loads(raw) if raw else {}
        except ValueError:
            blob = {}
        for m, league, evs in retenus:
            blob = mb.accumuler(blob, str(m.get("id") or m.get("match")), m.get("match") or "",
                                league, m.get("commence_time") or "",
                                league_rank(league) < len(LEAGUE_PRIORITY), evs)
        _meta_stamp(sb, cle, json.dumps(blob, separators=(",", ":")))
        log.info("BOOKS CANDIDATS | %d match(s) de foot mesurés (DNB par book, jamais émis) — "
                 "%d au cumul du jour (%s)", len(retenus), len(blob.get("matchs") or {}), cle)
        return len(retenus)
    except Exception as e:
        log.warning("BOOKS CANDIDATS | mesure ignorée ce cycle : %s", e)
        return 0


def _corriger_domicile(sharp_prob: float, sharp_cons: float, sport: str, cote: str,
                       name: str, marche: str, emoji: str, log) -> tuple[float, float]:
    """Applique `core.math_engine.corriger_domicile` aux deux bornes de la
    probabilité sharp d'un marché de CÔTÉ, et logge chaque correction : un
    moteur qui déplace une probabilité en silence est indéchiffrable au
    diagnostic. Sport sans correction → valeurs rendues telles quelles."""
    p2 = corriger_domicile(sharp_prob, sport, cote)
    c2 = corriger_domicile(sharp_cons, sport, cote)
    if p2 != sharp_prob:
        log.info("DOMICILE | %s %s %s %s — Prob.Sharp %.1f%% → %.1f%% "
                 "(biais domicile mesuré, CORRECTION_DOMICILE_LOGIT)",
                 emoji, name, marche, cote, sharp_prob * 100, p2 * 100)
    return p2, c2


def _corriger_favori(sharp_prob: float, sharp_cons: float, sport: str, league: str,
                     name: str, marche: str, emoji: str, log) -> tuple[float, float]:
    """Applique `core.math_engine.corriger_favori` aux deux bornes de la
    probabilité sharp d'un « nul remboursé » de FOOTBALL (1X2 dévigué en DNB,
    handicap 0), pour les ligues de core.constants.CORRECTION_FAVORI_LOGIT —
    Süper Lig turque depuis le 2026-12-01. Loggé comme la correction
    domicile. Autre sport, autre ligue → valeurs rendues telles quelles."""
    if sport != "soccer":
        return sharp_prob, sharp_cons
    cle = _league_key(league or "")
    p2 = corriger_favori(sharp_prob, cle)
    c2 = corriger_favori(sharp_cons, cle)
    if p2 != sharp_prob:
        log.info("FAVORI  | %s %s %s — Prob.Sharp %.1f%% → %.1f%% "
                 "(biais favori mesuré, CORRECTION_FAVORI_LOGIT[%s])",
                 emoji, name, marche, sharp_prob * 100, p2 * 100, cle)
    return p2, c2


def _process_h2h(m, name, sport, league, home, away, emoji, signals, sb, now, log, min_edge=None):
    """H2H market: DNB for soccer, Moneyline for NBA/Tennis + Prob.Sharp filter."""
    prob_min    = SHARP_PROB_BY_MARKET.get("h2h_soccer" if sport == "soccer" else "h2h", 0.52)
    sources_found: dict = {}

    # La branche `_oracle_price` (prix « Pinnacle » rendu par un LLM, sans
    # contre-cote pour deviguer) a été SUPPRIMÉE le 2026-09-02 avec l'oracle
    # web-search : plus rien ne pose cette clé.
    # Plusieurs books d'exécution (2026-09-08) : UN bloc 1X2 entier, celui
    # dont le prix FINAL exécutable est le meilleur — jamais un maximum par
    # issue, un DNB synthétique engage deux jambes chez le même book.
    par_book = m.get("h2h_par_book") or {}
    if sport != "soccer":
        # Un nul coté hors football = 1X2 de temps réglementaire, un AUTRE
        # pari que la moneyline (core.math_engine.nul_cote). Côté soft le bloc
        # ne donne aucun prix exécutable ; côté sharp la probabilité serait
        # déviguée sur deux issues de trois. Loggé : un refus muet est la
        # panne n°1 du dépôt.
        regl = sorted(b for b, bloc in (par_book or {"book ?": m.get("odds_1xbet")}).items()
                      if _nul_cote(bloc))
        if regl:
            log.info("1X2 RÉGL. | %s %s h2h — %s cote le nul : 1X2 de temps réglementaire, "
                     "pas une moneyline — bloc écarté", emoji, name, "/".join(regl))
        if _nul_cote(m.get("odds_pinnacle")):
            log.info("1X2 RÉGL. | %s %s h2h — prix sharp à trois issues (temps "
                     "réglementaire) : non comparable à une moneyline, pari non émis",
                     emoji, name)
            return
    if par_book:
        soft_book, bloc_h2h, executable_price, soft_fav = choisir_bloc_h2h(par_book, sport, home, away)
    else:
        bloc_h2h, soft_book = m["odds_1xbet"], None
        executable_price, _, soft_fav = to_binary(bloc_h2h, sport, home, away)
    # Strict Matching: lock Pinnacle lookup to the same position as 1XBet
    # (fav_key "1"=home, "2"=away). Never run to_binary() on Pinnacle
    # independently — it could pick a different favourite and silently
    # compare Como's 1XBet odd against Parma's Pinnacle odd.
    fav_key = "1" if soft_fav == home else "2"
    opp_key = "2" if fav_key == "1" else "1"
    po = m.get("odds_pinnacle", {})
    if sport == "soccer":
        from core.math_engine import calc_dnb
        # Pinnacle DNB — correct 3-arg formula (fav, opp, draw)
        pin_fav_raw = float(po.get(fav_key, 0) or 0)
        pin_opp_raw = float(po.get(opp_key, 0) or 0)
        pin_draw    = float(po.get("X", 0) or 0)
        pin_price = calc_dnb(pin_fav_raw, pin_opp_raw, pin_draw)
        dnb_other = calc_dnb(pin_opp_raw, pin_fav_raw, pin_draw)

        # Weighted Power devig: build source prices for BOTH sides
        source_prices_fav = {"pinnacle": pin_price}
        source_prices_opp = {"pinnacle": dnb_other}
        # `odds_exchange` est posé par _enrich_from_exchange UNIQUEMENT
        # quand l'exchange s'accorde avec Pinnacle : sa contribution est
        # donc bornée par EXCHANGE_DIVERGENCE_PTS, par construction.
        for src_key, src_name in (("odds_circa", "circa"), ("odds_cris", "cris"),
                                  ("odds_exchange", "exchange")):
            so = m.get(src_key) or {}
            s_fav  = float(so.get(fav_key, 0) or 0)
            s_opp  = float(so.get(opp_key, 0) or 0)
            s_draw = float(so.get("X", 0) or 0)
            sp_f = calc_dnb(s_fav, s_opp, s_draw)
            sp_o = calc_dnb(s_opp, s_fav, s_draw)
            if sp_f > 1.01:
                source_prices_fav[src_name] = sp_f
            if sp_o > 1.01:
                source_prices_opp[src_name] = sp_o

        con_fav, sources_found, is_volatile, consensus_score = calculate_consensus_price(source_prices_fav, sport)
        if is_volatile:
            log.info("VOLATILE | %s %s — CV>1.2%% — DISCARD", emoji, name)
            return
        con_opp, _, _, _ = calculate_consensus_price(source_prices_opp, sport)
        if con_fav > 1.01:
            pin_price = con_fav
        if con_opp > 1.01:
            dnb_other = con_opp
        sharp_prob, sharp_cons = devig_bounds(pin_price, dnb_other)
        sharp_prob, sharp_cons = _corriger_favori(
            sharp_prob, sharp_cons, sport, league, name, "h2h", emoji, log)
    else:
        pin_price = float(po.get(fav_key, 0) or 0)
        opp_price = float(po.get(opp_key, 0) or 0)

        # Weighted Power devig: build source prices for BOTH sides
        source_prices_fav = {"pinnacle": pin_price}
        source_prices_opp = {"pinnacle": opp_price}
        for src_key, src_name in (("odds_circa", "circa"), ("odds_cris", "cris"),
                                  ("odds_exchange", "exchange")):
            so = m.get(src_key) or {}
            if _nul_cote(so):
                continue                 # 1X2 réglementaire : hors consensus
            sp_f = float(so.get(fav_key, 0) or 0)
            sp_o = float(so.get(opp_key, 0) or 0)
            if sp_f > 1.01:
                source_prices_fav[src_name] = sp_f
            if sp_o > 1.01:
                source_prices_opp[src_name] = sp_o

        con_fav, sources_found, is_volatile, consensus_score = calculate_consensus_price(source_prices_fav, sport)
        if is_volatile:
            log.info("VOLATILE | %s %s — CV>1.2%% — DISCARD", emoji, name)
            return
        con_opp, _, _, _ = calculate_consensus_price(source_prices_opp, sport)
        if con_fav > 1.01:
            pin_price = con_fav
        opp_for_devig = con_opp if con_opp > 1.01 else opp_price
        sharp_prob, sharp_cons = devig_bounds(pin_price, opp_for_devig)
        sharp_prob, sharp_cons = _corriger_domicile(
            sharp_prob, sharp_cons, sport, "home" if fav_key == "1" else "away",
            name, "h2h", emoji, log)
        _mesurer_outsider(par_book or {"?": bloc_h2h}, sport, name, emoji,
                          home if soft_fav != home else away,
                          opp_key, 1 - sharp_prob, log)

    # Le prix sharp est lu à la position du favori soft (fav_key) : même
    # issue par construction, aucune comparaison de noms à refaire ici.
    if executable_price <= 1.01 or pin_price <= 1.01:
        return
    if sharp_prob < prob_min:
        # MESURE SEULE (2026-10-11) : l'EV du favori que le plancher arrête.
        # Sur la carte UFC du 10/10, 3 combats sur 11 tombaient ici sans que
        # le log dise ce qu'ils auraient valu — « le plancher retient-il des
        # paris ? » n'avait qu'une déduction pour réponse. Même calcul que
        # `_mesurer_outsider`, zéro crédit, aucune émission ; abaisser
        # le plancher (SHARP_PROB_BY_MARKET) reste une décision OPÉRATEUR
        # (règles 10 et 11).
        log.info("LOWPROB | %s %s h2h — Prob.Sharp=%.0f%% < %.0f%% · %s @ %.2f (%s) · "
                 "EV %+.2f%% — mesuré, jamais émis",
                 emoji, name, sharp_prob * 100, prob_min * 100, soft_fav,
                 executable_price, soft_book or "?",
                 (sharp_prob * executable_price - 1) * 100)
        return

    # Soccer AH0 Value Rule : cote DNB fav > 1.5 → signal de valeur intrinsèque
    ah0_value = sport == "soccer" and executable_price > _AH0_VALUE_THRESHOLD
    # Abaisser le seuil d'edge à 0.8% pour ne pas étouffer ces signaux
    h2h_min_edge = min(min_edge if min_edge is not None else MIN_EDGE, 0.8) if ah0_value else min_edge

    lbl = market_label("h2h", "", 0.0, sport)
    _emit(signals, sb, now, log, name, sport, league,
          "h2h", lbl, executable_price, pin_price, sharp_prob, emoji,
          sharp_prob_cons=sharp_cons,
          selection_name=soft_fav, min_edge=h2h_min_edge,
          dnb_draw_odd=_dnb_draw_odd(bloc_h2h, sport),
          match_time=m.get("commence_time", ""), match_id=m.get("id", ""),
          sharp_sources=sources_found if sources_found else None,
          consensus_score=consensus_score if sources_found else None,
          ah0_value=ah0_value, soft_book=soft_book,
          sharp_divergence_pts=m.get("_sharp_divergence_pts"))


def _emit_book_prefere(bloc: dict, side: str, meilleur_prix: float, sides: list,
                       sb, now, log, name, sport, league, mkt_key, mkt_label,
                       pin_odd, sharp_prob, emoji, ref_cote_le_match: bool = True,
                       **kw) -> None:
    """Marchés à ligne : le book de RÉFÉRENCE d'abord, le meilleur prix ensuite
    (2026-09-27, demande opérateur : « je ne joue que 1xbet, sans couper
    Bet365 »).

    TOTAUX (MEILLEUR_PRIX_MARCHES, décision opérateur du 2026-10-23) : le
    meilleur prix à ligne égale, quel que soit le book — mais seulement si le
    book de référence cote le MATCH (`ref_cote_le_match`, calculé par
    l'appelant avec `reference_cote_le_match`) : « l'essentiel c'est que le
    match existe dans 1xbet ». Sinon, aucun signal.

    La fusion garde le meilleur prix par côté : Bet365 à 1,95 contre 1xbet à
    1,90 sur la MÊME ligne envoyait le signal chez Bet365, 48 recommandés sur
    141 du 09/09 au 27/09. Désormais, si le book de référence
    (core.execution_books.prix_reference) cote ce côté de cette ligne,
    `_emit` est tenté d'abord à SON prix ; s'il émet, c'est ce signal,
    au prix que l'opérateur prend vraiment. Sinon (ligne absente chez lui, ou
    prix sous les barrières), `_emit` au meilleur prix comme avant : Bet365
    continue de servir ce que 1xbet ne sert pas.

    `_emit` est pur (aucune écriture) : l'appeler deux fois réutilise TOUTES
    ses barrières sans en recopier une. Aucune équivalence entre lignes
    différentes (+0.5 ≠ +0.25/+0.75, A6)."""
    meilleur_book = book_du_cote(bloc, side)
    reference, prix_ref = prix_reference(bloc, side)
    if famille_de_marche(mkt_key) in MEILLEUR_PRIX_MARCHES:
        if not ref_cote_le_match:
            log.info("BOOK    | %s %s | %s — match absent chez %s : pas de signal "
                     "au meilleur prix (%s)", emoji, name, mkt_label, reference,
                     meilleur_book or "book ?")
            return
        _emit(sides, sb, now, log, name, sport, league, mkt_key, mkt_label,
              meilleur_prix, pin_odd, sharp_prob, emoji, soft_book=meilleur_book, **kw)
        return
    if meilleur_book and meilleur_book != reference and prix_ref > 1.01:
        avant = len(sides)
        _emit(sides, sb, now, log, name, sport, league, mkt_key, mkt_label,
              prix_ref, pin_odd, sharp_prob, emoji, soft_book=reference, **kw)
        if len(sides) > avant:
            log.info("BOOK    | %s %s | %s — %s @ %.2f retenu (%s @ %.2f meilleur prix)",
                     emoji, name, mkt_label, reference, prix_ref,
                     meilleur_book, meilleur_prix)
            return
    _emit(sides, sb, now, log, name, sport, league, mkt_key, mkt_label,
          meilleur_prix, pin_odd, sharp_prob, emoji, soft_book=meilleur_book, **kw)


def _keep_best_side(sides: list, log, emoji, name) -> list:
    """Sur un marché à deux côtés opposés (Over/Under, handicap home/away),
    ne garder que celui au plus gros edge.

    Les deux côtés peuvent passer les filtres en même temps quand le book soft est
    moins margé que Pinnacle sur ce marché : le devig répartit alors une prob.
    sharp favorable des DEUX bords. C'est un artefact de marge, pas deux
    opportunités — et sur le dashboard ça produisait deux signaux
    contradictoires sur le même match ("Over 2.5 VALEUR" + "Under 2.5 VALEUR").
    """
    if not sides:
        return []
    best = max(sides, key=lambda s: s["edge_pct"])
    if len(sides) > 1:
        log.info("OPPOSITE | %s %s | %s — %d côtés positifs, on garde %s (+%.2f%%)",
                 emoji, name, best["market_key"], len(sides),
                 best["selection_name"], best["edge_pct"])
    return [best]


def _famille_et_camp(sig: dict) -> tuple[str, str] | None:
    """(famille, camp) d'un signal : ("total", "over"|"under") ou
    ("cote", "home"|"away"). h2h et handicap sont la MÊME famille : ils
    parient sur le même camp (en foot, le h2h EST un handicap 0). None quand
    le camp n'est pas lisible — on ne devine pas."""
    mk = sig.get("market_key") or ""
    if mk in ("totals_over", "totals_under"):
        return "total", mk.split("_", 1)[1]
    if mk in ("spreads_home", "spreads_away"):
        return "cote", mk.split("_", 1)[1]
    match = sig.get("match") or ""
    if mk == "h2h" and " vs " in match:
        home, away = (p.strip() for p in match.split(" vs ", 1))
        side = resolve_selection_side(sig.get("selection_name") or "", home, away)
        if side is not None:
            return "cote", "home" if side else "away"
    return None


# ── Jumeaux inter-sources (2026-09-30) ──────────────────────────────────
# Le même match réel arrive par deux sources sous deux match_id : uuid
# OddsAPI d'un côté, `oai_…` odds-api.io de l'autre. Toutes les gardes
# d'émission raisonnaient par match_id EXACT : Toronto–Montréal Over 6.5 est
# sorti recommandé DEUX FOIS le 29/09 (19:15 puis 20:31), deux pertes, la
# mise Kelly doublée sur un seul pari. Voir INCIDENTS.md, « Le même pari
# annoncé deux fois ».
# L'appariement flou avait été REJETÉ le 2026-09-02 (Green Gully U23 apparié
# aux seniors, Atletico Junior–Once Caldas à Atletico Nacional–Cali). Il
# revient sur instruction opérateur, borné par ce qui manquait alors :
#   - `strict_team_match` refuse depuis le 09-04 deux ÉTAGES différents
#     (jeunes, réserve, féminines) et depuis le 09-13 deux clubs qui ne se
#     ressemblent que par un mot commun (« Atletico », « Real ») ;
#   - les DEUX camps doivent concorder, et le coup d'envoi à
#     `fenetre_jumeau_min(sport)` près — une équipe ne joue pas deux matchs en
#     30 minutes, et un doubleheader est à des heures d'écart.
# Rejoué le 2026-09-30 sur les 677 signaux en base : voir le test gardien.
# La définition vit dans core/match_reel.py depuis le 2026-10-02 : le
# dashboard regroupe ses cartes avec la MÊME fonction (règle n°6), et le
# tennis y a sa fenêtre (ordre de jeu, pas de coup d'envoi) et sa lecture des
# noms (« Xinran Sun » / « Sun Xinran »). Les noms privés restent pour les
# appelants et les tests de ce module (import en tête de fichier).


def _sans_contradiction(candidats: list, actifs: list, log) -> list:
    """Un match = UN pari par famille (côté, total), d'un scan à l'autre.

    `_keep_best_side` n'arbitre que les deux côtés d'un même marché DANS un
    scan, et l'index unique (match_id, market_key) laisse coexister
    `spreads_home` et `spreads_away`, deux clés différentes. Le 2026-09-14,
    CD Santa Cruz 0.0 (16:16) puis Deportes Recoleta +0.5 (18:24) sont sortis
    recommandés sur le même match, chez le même book, et le digest les a
    montrés l'un sous l'autre. Même défaut sans contradiction : Shelbourne en
    h2h ET en handicap 0.0 — le même pari deux fois.

    Le PREMIER arrivé tient : il a déjà été annoncé, peut-être joué. Revoir
    le même pari (même match_id, même market_key, même camp) passe toujours
    — c'est le rafraîchissement de `_save`. Un h2h qui changerait de camp
    sous la même clé est refusé : `_save` aurait réécrit le pari annoncé.

    LE MATCH RÉEL, PAS LE match_id (2026-09-30). La clé était le match_id
    EXACT : un JUMEAU venu d'une autre source (autre match_id, même match
    réel selon `_meme_match_reel`) passait, et Toronto–Montréal Over 6.5 est
    sorti deux fois. Un jumeau est désormais refusé dans la famille tenue,
    MÊME s'il porte le même pari : sous un autre match_id, `_save` ne le
    rafraîchirait pas, il l'insérerait à côté. Pure : les actifs sont lus
    par `_actifs_des_matchs`."""
    matchs: list[dict] = []          # un représentant par match réel
    tenus: dict[tuple[int, str], dict] = {}

    def _rang(sig: dict) -> int:
        for i, rep in enumerate(matchs):
            if _meme_match_reel(rep, sig):
                return i
        matchs.append(sig)
        return len(matchs) - 1

    for a in actifs:
        fc = _famille_et_camp(a)
        if fc and a.get("match_id"):
            tenus.setdefault((_rang(a), fc[0]), a)
    gardes = []
    for s in candidats:
        fc, mid = _famille_et_camp(s), s.get("match_id")
        if not fc or not mid:
            gardes.append(s)
            continue
        cle = (_rang(s), fc[0])
        occupant = tenus.get(cle)
        if occupant is None:
            tenus[cle] = s
            gardes.append(s)
        elif occupant.get("match_id") != mid:
            log.info("JUMEAU  | %s | %s refusé — même match réel que « %s », "
                     "déjà tenu par %s", s.get("match", "?"),
                     s.get("selection_name", "?"), occupant.get("match", "?"),
                     occupant.get("selection_name", "?"))
        elif (occupant.get("market_key") == s.get("market_key")
              and _famille_et_camp(occupant) == fc):
            gardes.append(s)
        else:
            log.info("CONTRADICTOIRE | %s | %s refusé — %s tient déjà ce match",
                     s.get("match", "?"), s.get("selection_name", "?"),
                     occupant.get("selection_name", "?"))
    return gardes


def _actifs_des_matchs(sb, candidats: list, log) -> list:
    """Signaux ACTIFS des matchs candidats, pour `_sans_contradiction`.

    Deux lectures : par match_id (le même match, même source), et par
    FENÊTRE de coup d'envoi sur les sports des candidats — sans elle, un
    jumeau venu d'une autre source, donc d'un autre match_id, n'était jamais
    lu et ne pouvait rien tenir (Toronto–Montréal, 2026-09-29).
    Erreur réseau → [] + log : la garde inter-scans s'ouvre ce tour (la
    garde intra-scan tient toujours) plutôt que de faire tomber le scan."""
    ids = sorted({s["match_id"] for s in candidats if s.get("match_id")})
    if not sb or not ids:
        return []
    champs = "id,match_id,market_key,selection_name,match,sport,match_time,shadow_reason"
    instants = [t for t in (_coup_d_envoi(s.get("match_time")) for s in candidats) if t]
    sports = sorted({s.get("sport") for s in candidats if s.get("sport")})
    try:
        vus: dict = {}
        res = (sb.table("signals").select(champs)
               .eq("status", "active").in_("match_id", ids).execute())
        for r in res.data or []:
            vus[r.get("id")] = r
        if instants and sports:
            # La plus large des fenêtres des sports candidats : celle du
            # tennis est de 12 h (ordre de jeu), 30 min ne liraient pas son
            # jumeau.
            marge = timedelta(minutes=max(_fenetre_jumeau_min(sp) for sp in sports))
            res = (sb.table("signals").select(champs).eq("status", "active")
                   .in_("sport", sports)
                   .gte("match_time", (min(instants) - marge).isoformat())
                   .lte("match_time", (max(instants) + marge).isoformat())
                   .execute())
            for r in res.data or []:
                vus.setdefault(r.get("id"), r)
        return list(vus.values())
    except Exception as e:
        log.warning("CONTRADICTOIRE | lecture des actifs impossible (%s) — "
                    "garde inter-scans ouverte ce tour", str(e)[:100])
        return []


def _aligner_sur_meme_ligne(soft: dict, sharp: dict, marche: str, nom: str,
                            emoji: str, log) -> tuple[dict, dict]:
    """Fait coter la MÊME ligne aux deux books, quand ils l'ont tous les deux.

    LE PROBLÈME QUE ÇA RÉSOUT — ET CE QUE ÇA NE RÉSOUT PAS
    ------------------------------------------------------
    `_meme_ligne` refuse une paire de lignes différentes, et il a raison :
    deux handicaps différents sont deux paris différents (A6). Mais la
    divergence qu'il constatait était en grande partie FABRIQUÉE en amont.
    Chaque source cote une douzaine de lignes ; `core/odds_api_io.py` et
    `core/matchbook.py` n'en gardaient qu'une, « la plus équilibrée », chacune
    calculée sur SON carnet. Rien n'oblige un book soft à équilibrer sa cote
    sur le même handicap qu'un exchange — les deux choix tombaient donc
    souvent à côté l'un de l'autre, et la paire était refusée alors que la
    ligne du sharp était cotée chez le soft aussi : on venait juste de la
    jeter.

    Mesuré le 2026-08-27 sur les matchs communs aux deux sources : 1 total sur
    2, et 0 spread sur 2, survivaient à la comparaison.

    Cette fonction ne relâche AUCUNE garde : elle choisit dans les deux
    échelles une ligne RÉELLEMENT commune, puis laisse `_meme_ligne` trancher
    comme avant. Sans ligne commune, elle rend la paire telle quelle et le
    refus a lieu.

    QUELLE LIGNE COMMUNE. Celle du sharp d'abord, sinon la plus proche. JAMAIS
    celle qui donnerait le plus gros edge : parcourir une échelle en retenant
    la ligne la mieux payée, c'est retenir l'erreur de cote la plus grosse —
    la queue positive qu'A6 a précisément identifiée comme un artefact.
    """
    try:
        p_soft, p_sharp = float(soft.get("point")), float(sharp.get("point"))
    except (TypeError, ValueError):
        return soft, sharp          # ligne absente/illisible : `_meme_ligne` refusera
    if p_soft == p_sharp:
        return soft, sharp

    def _echelle(d: dict) -> dict:
        out = {}
        for r in d.get("ladder") or []:
            try:
                out[float(r["point"])] = r
            except (TypeError, ValueError, KeyError):
                continue
        return out

    ech_soft, ech_sharp = _echelle(soft), _echelle(sharp)
    communes = set(ech_soft) & set(ech_sharp)
    if not communes:
        return soft, sharp

    cible = min(communes, key=lambda p: (abs(p - p_sharp), abs(p - p_soft), abs(p)))
    log.info("ALIGNE  | %s %s %s — soft %+.2f / sharp %+.2f : les deux cotent "
             "%+.2f, comparaison sur cette ligne",
             emoji, nom, marche, p_soft, p_sharp, cible)
    return {**soft, **ech_soft[cible]}, {**sharp, **ech_sharp[cible]}


def _meme_ligne(soft: dict, sharp: dict, marche: str, nom: str, emoji: str,
                log) -> float | None:
    """La ligne du book SOFT et celle du SHARP sont-elles la MÊME ?

    Rend la ligne commune, ou None s'il faut refuser le marché.

    POURQUOI C'EST DEVENU STRICT (2026-08-27)
    -----------------------------------------
    La garde précédente s'écrivait :

        if xs_line and ps_line and abs(abs(xs_line) - abs(ps_line)) > 0.5

    Elle portait TROIS défauts, et chacun fabrique exactement l'objet qu'elle
    prétend écarter — un « edge » qui n'est que l'écart de prix entre deux
    paris DIFFÉRENTS :

      1. `if xs_line and ps_line` — en Python, **0.0 est faux**. Une ligne à
         AH 0.0 d'un côté DÉSACTIVAIT donc la garde entièrement : le moteur
         pouvait comparer un Draw No Bet soft à un handicap −1,5 sharp sans
         rien signaler. C'est le cas le plus fréquent du football.
      2. Une tolérance de 0,5 — AH −1,0 contre AH −1,5 passait. Sur un
         handicap, une demi-unité change le pari : l'un rembourse sur une
         victoire d'un but exact, l'autre la perd.
      3. `abs(abs(x) - abs(p))` — le double `abs` DÉTRUIT LE SIGNE. −0,5
         contre +0,5 passait, −1,0 contre +1,0 aussi. Ce sont les handicaps
         OPPOSÉS : on comparait le prix du favori chez un book à celui de
         l'outsider chez l'autre. L'écart est énorme et ressemble toujours à
         un edge.

    Mesuré le 2026-08-27 : sur le premier run du moteur corrigé, les 7 refus
    LINESKIP portaient TOUS sur des totals — pas un seul sur un spread, alors
    que les deux seuls signaux émis étaient des spreads (« SOC PS -0.0 » et
    « SOC PS -1.0 »).

    La règle est donc l'ÉGALITÉ EXACTE, signe compris. Deux handicaps
    différents sont deux paris différents ; il n'y a pas de « presque le même
    pari ». Et une ligne ABSENTE fait refuser au lieu de passer : on ne peut
    pas vérifier qu'on compare la même chose sans la voir. C'est le même
    contrat que le football sans prix de nul (A1) — le refus silencieux plutôt
    qu'un prix posé au hasard.
    """
    brut_soft, brut_sharp = soft.get("point"), sharp.get("point")
    if brut_soft is None or brut_sharp is None:
        log.info("LINESKIP | %s %s %s — ligne absente d'un côté "
                 "(soft=%s sharp=%s), impossible de vérifier qu'on compare "
                 "le même pari", emoji, nom, marche, brut_soft, brut_sharp)
        return None
    try:
        ligne_soft, ligne_sharp = float(brut_soft), float(brut_sharp)
    except (TypeError, ValueError):
        log.info("LINESKIP | %s %s %s — ligne illisible", emoji, nom, marche)
        return None
    # `+0.0 == -0.0` est vrai en Python, et c'est ce qu'on veut : les deux
    # écritures désignent le même handicap nul.
    if ligne_soft != ligne_sharp:
        log.info("LINESKIP | %s %s %s — soft %+.2f ≠ sharp %+.2f : deux paris "
                 "différents, l'écart de prix n'est pas un edge",
                 emoji, nom, marche, ligne_soft, ligne_sharp)
        return None
    # Ligne en quart : réglée en demi-gain/demi-perte chez le book, que ce
    # dépôt ne sait pas représenter (voir `paim_engine.ligne_en_quart`).
    if _ligne_en_quart(ligne_sharp):
        log.info("QUARTSKIP | %s %s %s — ligne en quart %+.2f : demi-issue non "
                 "réglable, pari non émis", emoji, nom, marche, ligne_sharp)
        return None
    return ligne_sharp


def _sans_temps_reglementaire(bloc: dict, marche: str, sport: str, name: str, emoji: str, log):
    """Le marché soft sans les prix qu'un book règle sur le TEMPS RÉGLEMENTAIRE
    quand le sharp compte la prolongation (core.execution_books, 2026-10-01).
    None s'il ne reste rien de comparable. Le moteur ne nomme aucun book : la
    table vit dans execution_books. Chaque retrait est loggé."""
    filtre, retires = retirer_temps_reglementaire(bloc, marche, sport)
    if retires:
        log.info("TEMPS RÉGL. | %s %s %s — %s règle ce sport sur le temps réglementaire, "
                 "le sharp compte la prolongation : deux paris différents, %s",
                 emoji, name, marche, "/".join(retires),
                 "ses prix sont écartés" if filtre else "plus aucun prix comparable")
    return filtre


def _process_totals(m, name, sport, league, emoji, signals, sb, now, log, min_edge=None):
    """Over/Under market for all sports."""
    prob_min = SHARP_PROB_BY_MARKET["totals"]
    xt = _sans_temps_reglementaire(m["totals_1xbet"], "totals", sport, name, emoji, log)
    pt = m["totals_pinnacle"]
    if not xt:
        return

    # Les deux books doivent coter LE MÊME total — voir `_meme_ligne`. On
    # cherche d'abord la ligne commune dans leurs échelles respectives.
    xt, pt = _aligner_sur_meme_ligne(xt, pt, "totals", name, emoji, log)
    point = _meme_ligne(xt, pt, "totals", name, emoji, log)
    if point is None:
        return

    # Round-line push detection: integer totals (8.0, 9.0) can push.
    # Half-lines (.5) never push — no adjustment needed.
    # PUSH_PROB_ROUND_LINE (10%) is calibrated specifically for MLB/baseball
    # integer totals — applying it to other sports' round lines (basketball,
    # hockey, soccer, rugbyleague, aussierules) would bake in a push
    # probability with no empirical basis for those markets.
    is_round_line = sport == "baseball" and is_round_number_line(point)
    if is_round_line:
        log.info("ROUNDLINE | %s %s totals %.1f — P(push)=%.0f%% → sharp_prob adjusted",
                 emoji, name, point, _PUSH_PROB_ROUND_LINE * 100)

    circa_t = m.get("totals_circa") or {}
    cris_t  = m.get("totals_cris")  or {}

    sides: list = []
    for side, other in [("over", "under"), ("under", "over")]:
        x_odd = float(xt.get(side) or 0)       # une jambe à None = non cotée
        p_odd = float(pt.get(side) or 0)
        p_lay = float(pt.get(other) or 0)
        if x_odd <= 1.01 or p_odd <= 1.01:
            # debug : une jambe non cotée est l'état normal d'un carnet, pas
            # un filtre — le niveau info est réservé aux gates qui décident.
            log.debug("NOPRICE | %s %s totals %s — x=%.2f p=%.2f",
                      emoji, name, side, x_odd, p_odd)
            continue

        src_side  = {"pinnacle": p_odd}
        src_other = {"pinnacle": p_lay}
        for src, key in ((circa_t, "circa"), (cris_t, "cris")):
            sp_s = float(src.get(side, 0) or 0)
            sp_o = float(src.get(other, 0) or 0)
            if sp_s > 1.01:
                src_side[key] = sp_s
            if sp_o > 1.01:
                src_other[key] = sp_o

        con_side, sources_found, is_volatile, consensus_score = calculate_consensus_price(src_side, sport)
        if is_volatile:
            log.info("VOLATILE | %s %s totals — CV>1.2%% — DISCARD", emoji, name)
            continue
        con_other, _, _, _ = calculate_consensus_price(src_other, sport)
        if con_side > 1.01:
            p_odd = con_side
        if con_other > 1.01:
            p_lay = con_other

        sharp_prob, sharp_cons = devig_bounds(p_odd, p_lay)
        # Probabilité de gain sur ligne ronde : P(gain) × (1 − P(push)) —
        # abaisse mécaniquement l'EV des lignes rondes face aux demi-lignes.
        if is_round_line:
            sharp_prob = round(sharp_prob * (1 - _PUSH_PROB_ROUND_LINE), 4)
            sharp_cons = round(sharp_cons * (1 - _PUSH_PROB_ROUND_LINE), 4)
        if sharp_prob < prob_min:
            # Même visibilité que le gate h2h : muet, ce filtre a coûté du
            # volume sans qu'on puisse le mesurer (audit du 2026-09-02).
            log.info("LOWPROB | %s %s totals %s — Prob.Sharp=%.0f%% < %.0f%%",
                     emoji, name, side, sharp_prob * 100, prob_min * 100)
            continue
        lbl = market_label("totals", side, point, sport)
        sel = f"{'Over' if side == 'over' else 'Under'}{(' ' + str(point)) if point else ''}"
        _emit_book_prefere(xt, side, x_odd,
              sides, sb, now, log, name, sport, league,
              f"totals_{side}", lbl, p_odd, sharp_prob, emoji,
              ref_cote_le_match=reference_cote_le_match(
                  m.get("h2h_par_book"), xt, m.get("totals_1xbet"), m.get("spreads_1xbet")),
              sharp_prob_cons=sharp_cons,
              selection_name=sel, min_edge=min_edge,
              match_time=m.get("commence_time", ""), match_id=m.get("id", ""),
              sharp_sources=sources_found if sources_found else None,
              consensus_score=consensus_score if sources_found else None,
              sharp_divergence_pts=m.get("_sharp_divergence_pts"))

    signals.extend(_keep_best_side(sides, log, emoji, name))


def _process_spreads(m, name, sport, league, home, away, emoji, signals, sb, now, log, min_edge=None):
    """Spread/Handicap market for NBA + Soccer."""
    prob_min = SHARP_PROB_BY_MARKET["spreads"]
    xs = _sans_temps_reglementaire(m["spreads_1xbet"], "spreads", sport, name, emoji, log)
    ps = m["spreads_pinnacle"]
    if not xs:
        return

    # Les deux books doivent coter LE MÊME handicap, SIGNE COMPRIS — voir
    # `_meme_ligne`. Le libellé du signal reprend cette ligne unique : quand
    # les deux divergeaient, l'ancien code étiquetait le pari avec la ligne
    # SHARP tout en misant au prix de la ligne SOFT.
    xs, ps = _aligner_sur_meme_ligne(xs, ps, "spreads", name, emoji, log)
    home_point = _meme_ligne(xs, ps, "spreads", name, emoji, log)
    if home_point is None:
        return
    # `x or 0.0` : jamais « Équipe -0.0 » dans la sélection (str(-0.0)).
    home_point = home_point or 0.0
    away_point = -home_point or 0.0

    circa_s = m.get("spreads_circa") or {}
    cris_s  = m.get("spreads_cris")  or {}

    sides: list = []
    for side, team, pt in [("home", home, home_point), ("away", away, away_point)]:
        x_odd = float(xs.get(side) or 0)       # une jambe à None = non cotée
        p_odd = float(ps.get(side) or 0)
        p_lay = float(ps.get("away" if side == "home" else "home") or 0)
        if x_odd <= 1.01 or p_odd <= 1.01:
            log.debug("NOPRICE | %s %s spreads %s — x=%.2f p=%.2f",
                      emoji, name, side, x_odd, p_odd)
            continue

        other_side = "away" if side == "home" else "home"
        src_side  = {"pinnacle": p_odd}
        src_other = {"pinnacle": p_lay}
        for src, key in ((circa_s, "circa"), (cris_s, "cris")):
            sp_s = float(src.get(side, 0) or 0)
            sp_o = float(src.get(other_side, 0) or 0)
            if sp_s > 1.01:
                src_side[key] = sp_s
            if sp_o > 1.01:
                src_other[key] = sp_o

        con_side, sources_found, is_volatile, consensus_score = calculate_consensus_price(src_side, sport)
        if is_volatile:
            log.info("VOLATILE | %s %s spreads — CV>1.2%% — DISCARD", emoji, name)
            continue
        con_other, _, _, _ = calculate_consensus_price(src_other, sport)
        if con_side > 1.01:
            p_odd = con_side
        if con_other > 1.01:
            p_lay = con_other

        sharp_prob, sharp_cons = devig_bounds(p_odd, p_lay)
        sharp_prob, sharp_cons = _corriger_domicile(
            sharp_prob, sharp_cons, sport, side, name, "spreads", emoji, log)
        if pt == 0:      # handicap 0 = nul remboursé : le même pari que le h2h du football
            sharp_prob, sharp_cons = _corriger_favori(
                sharp_prob, sharp_cons, sport, league, name, "spreads 0", emoji, log)
        if sharp_prob < prob_min:
            log.info("LOWPROB | %s %s spreads %s — Prob.Sharp=%.0f%% < %.0f%%",
                     emoji, name, side, sharp_prob * 100, prob_min * 100)
            continue
        lbl = market_label("spreads", side, pt, sport)
        pt_str = f"+{pt}" if pt > 0 else str(pt)
        _emit_book_prefere(xs, side, x_odd,
              sides, sb, now, log, name, sport, league,
              f"spreads_{side}", lbl, p_odd, sharp_prob, emoji,
              sharp_prob_cons=sharp_cons,
              selection_name=f"{team} {pt_str}", min_edge=min_edge,
              match_time=m.get("commence_time", ""), match_id=m.get("id", ""),
              sharp_sources=sources_found if sources_found else None,
              consensus_score=consensus_score if sources_found else None,
              sharp_divergence_pts=m.get("_sharp_divergence_pts"))

    signals.extend(_keep_best_side(sides, log, emoji, name))


# ── PÉRIMÈTRE : prix sharp réel avec liquidité, ligue réglable (2026-09-03) ──
#
# Décision opérateur, dans ses mots : « ligues sans sources fiables,
# artefacts et marchés morts à bannir ; garder prix sharps réels avec
# liquidité et ligues réglables avec nos outils ». Deux gardes DÉRIVÉES des
# données du run — aucune liste de ligues tenue à la main (règle n°6) :
#
#   1. MARCHÉ VIVANT — le prix sharp d'un match du Tier 2 doit être confirmé
#      par un EXCHANGE (Matchbook/Smarkets : contre-expertise `odds_exchange`
#      ou bouche-trou `_exchange`). L'exchange ne publie un marché qu'avec un
#      back ET un lay serrés (core/matchbook.py, MAX_SPREAD_RATIO) : c'est la
#      liquidité mesurée. Une copie « Pinnacle » d'une source soft sans
#      marché d'exchange derrière est un prix que personne ne prend — un
#      marché mort, la fabrique d'edge d'artefact d'A6. Le Tier 1 (OddsAPI,
#      sans `_soft_source`) est un flux Pinnacle réel : il passe.
#   2. RÉGLABLE — le match doit être réglable par nos outils : MLB statsapi
#      règle le baseball, ESPN règle ce qu'il LISTE
#      (core/score_sources.fixtures_espn : à venir compris). Un match
#      qu'aucune de ces sources ne connaît sortirait en `expired` : mesuré le
#      2026-09-03, 8 signaux sur 14 en souffrance venaient de divisions
#      qu'aucune source gratuite ne couvre (Azerbaïdjan, Finlande D3,
#      Géorgie, U20 australiens…). Sports sans source de scores (boxe,
#      tennis) : refusés — un pari qu'on ne peut pas régler n'apprend rien.
#      ESPN muet sur un sport qu'il couvre (panne) → REFUS, pas laisser-
#      passer : le tick suivant réessaie dans l'heure.
#
# Les deux gardes LOGGENT chaque match écarté (tests/test_tier2_toujours.py :
# un gate qui jette en silence est la panne n°1 du dépôt).

def _marche_vivant(m: dict) -> bool:
    if not m.get("_soft_source"):
        return True                      # Tier 1 OddsAPI : Pinnacle réel
    return bool(m.get("odds_exchange") or m.get("_exchange"))


def _reglable(m: dict, fixtures_par_sport: dict) -> bool:
    # Ligues de jeunes HORS PÉRIMÈTRE (décision opérateur du 2026-09-08) :
    # ESPN ne les couvre pas, et leurs équipes portent le nom du club senior
    # chez odds-api.io — le match passait la garde ci-dessous grâce à
    # l'homonyme senior, puis se réglait sur SON score (Dortmund–Villarreal,
    # U19 perdu 2-3, seniors 3-2 le même soir). Voir INCIDENTS.md.
    if _section_jeunes(m.get("league") or ""):
        return False
    sport = (m.get("sport") or "").lower()
    if sport in _SPORTS_SANS_ESPN:
        return True                      # baseball : MLB statsapi, sans clé
    events = fixtures_par_sport.get(sport)
    if not events:                       # None (pas de source) ou [] (ESPN muet)
        return False
    # Football : UN camp suffit (ESPN écrit « FC Cologne », LiveScore règle ce
    # qu'ESPN nomme autrement). Hors football, ESPN est la voie de règlement
    # et son scoreboard ne liste qu'UNE ligue par sport : un seul camp
    # apparié y est un HOMONYME, pas une couverture. Mesuré le 2026-10-01 :
    # « HC Slavia Prague vs HC Havirov Panthers » (2e division tchèque) admis
    # grâce aux Florida Panthers, « Mora IK vs Nybro Vikings IF » de même —
    # signaux jamais réglables, audit stérile. Rejeu sur le slate du jour :
    # hockey 8/8, NFL/NCAAF 3/3 conservés avec les deux camps exigés.
    return _fixture_connue(m.get("match") or "", events,
                           min_sides=1 if sport == "soccer" else 2)


# NHL : saison régulière seulement (décision opérateur, 2026-09-30).
# OddsAPI sert présaison et saison sous la MÊME clé `icehockey_nhl`, et
# odds-api.io sous le même libellé « USA - NHL » : seul le scoreboard ESPN,
# déjà lu par `_reglable`, dit de quelle saison est le match. Les séries
# (type 3) passent : la consigne visait les matchs amicaux de septembre.
# Saison INCONNUE (ESPN ne trouve pas le match) → refus : la consigne est
# « seulement », il faut la preuve.
_NHL = re.compile(r"\bnhl\b", re.I)


def _nhl_hors_saison(m: dict, fixtures_par_sport: dict) -> str | None:
    """Raison d'écarter un match NHL hors saison régulière, None s'il passe
    (ou s'il n'est pas un match NHL). Pur."""
    if (m.get("sport") or "").lower() != "hockey" or not _NHL.search(m.get("league") or ""):
        return None
    saison = _saison_espn(m.get("match") or "", fixtures_par_sport.get("hockey") or [])
    if saison is None:
        return "saison NHL non confirmée par ESPN"
    if saison == _ESPN_PRESAISON:
        return "présaison NHL"
    return None


# NBA : saison régulière seulement (décision opérateur, 2026-10-09). Mesuré ce
# jour-là, zone jouable, hors shadow, mise plate : basket 6-13, −6,94 u,
# réussite 31,6 % [IC95 15–54] pour un point mort à 53,1 %, CLV réel −1,57 %
# — le seul sport dont le marché part CONTRE nos sélections ; les 20 lignes
# sont toutes « USA - NBA Preseason » (odds-api.io). Règle 7 : l'intervalle
# touche encore le point mort, c'est une décision de périmètre (règle 11),
# pas une preuve. Le libellé suffit quand il dit « preseason » ; sinon le
# scoreboard ESPN tranche, comme pour la NHL (saison inconnue → refus). La
# garde se lève seule à l'ouverture de la saison : rien à retirer.
# La lecture du LIBELLÉ vit dans core.source_adapter depuis le 2026-11-17 : le
# verdict par sport (learning_layer) coupe au même endroit que le scan.


def _nba_hors_saison(m: dict, fixtures_par_sport: dict) -> str | None:
    """Raison d'écarter un match NBA hors saison régulière, None s'il passe
    (ou s'il n'est pas un match NBA — « WNBA » n'est pas le mot « NBA »). Pur."""
    sport, league = m.get("sport"), m.get("league") or ""
    if not _ligue_nba(sport, league):
        return None
    if _presaison_nba_par_libelle(sport, league):
        return _RAISON_PRESAISON_NBA
    saison = _saison_espn(m.get("match") or "", fixtures_par_sport.get("basketball") or [])
    if saison is None:
        return "saison NBA non confirmée par ESPN"
    if saison == _ESPN_PRESAISON:
        return _RAISON_PRESAISON_NBA
    return None


# Motifs de libellés de ligue exclus par l'opérateur (règle 11) : la clé meta
# et sa lecture sont définies dans core.source_adapter (LIGUES_EXCLUES_META_KEY,
# motifs_ligues), partagées avec le verdict par sport.


def _ligues_exclues(sb) -> tuple[str, ...]:
    """Motifs opérateur, vides sans base ou sans clé.

    UNE RELANCE sur lecture impossible (2026-12-12) : `_meta_get` rend None
    pour « clé absente » comme pour « base muette », et une erreur passagère
    remettait Argentine, WNBA, NCAA et Brésil au périmètre le temps d'un scan
    (décisions opérateur, règle 11), sans trace. Deux échecs de suite : le
    scan continue sans les motifs, et le DIT en ERROR."""
    if not sb:
        return ()
    for essai in (1, 2):
        try:
            row = (sb.table("meta").select("value")
                   .eq("key", LIGUES_EXCLUES_META_KEY).maybe_single().execute())
            brut = (row.data or {}).get("value") if row and row.data else None
            return _motifs_ligues(None if brut in (None, "") else str(brut).strip('"'))
        except Exception as e:                                    # noqa: BLE001
            if essai == 2:
                log.error("PÉRIMÈTRE | ligues exclues ILLISIBLES (%s) — les exclusions "
                          "opérateur ne sont PAS appliquées à ce scan", str(e)[:80])
    return ()


# ── Alerte sur le CONTENU d'un scan (2026-09-10) ──────────────────────
# Le chien de garde surveille la cadence des runs, pas ce qu'ils produisent :
# un scan qui jette ses matchs (proxy en 402 le 09-09, relais 403 du 09-09
# au 09-10) reste vert, le dashboard reste « frais », et rien ne sonne — 27 h
# de fenêtre d'émission fermée avant qu'un humain ouvre un journal (INCIDENTS
# « Le relais resté posé a détourné ESPN »). Ici on regarde le RATIO
# réglables/vivants du run : à partir de _PERIMETRE_ALERTE_MIN_VIVANTS marchés
# vivants, si plus de _PERIMETRE_ALERTE_PART_MAX sont écartés, Telegram est
# prévenu, au plus une fois par _ALERT_TTL_H (clé meta `alert_perimetre`).
_PERIMETRE_ALERTE_MIN_VIVANTS = 5
_PERIMETRE_ALERTE_PART_MAX = 0.5
_RAISON_NON_COUVERTE = "absent des sources de scores (ligue non couverte)"
# Une EXCLUSION VOLONTAIRE n'est pas un trou de couverture (2026-11-11) : les
# ligues de jeunes sont écartées par décision opérateur (2026-09-08), comme les
# ligues exclues et les hors-saison, qui sortent déjà AVANT le décompte. Les
# jeunes, elles, étaient comptées comme « vivants non réglables » : le soir du
# 2026-11-10 (qualifs Euro U19), 44/90 réglables → alerte, dont 16 U19 ; sans
# elles 44/74, 40 % écartés, sous le seuil. Elles restent loggées NON RÉGLABLE.
_RAISON_JEUNES = "ligue de jeunes, hors périmètre depuis le 2026-09-08"

# ── Périmètre élargi à LiveScore (2026-09-21, DÉCISION OPÉRATEUR, règle 11) ──
# `_reglable` ne demandait qu'« ESPN liste-t-il ce match ? », posé le 09-03,
# alors que le RÈGLEMENT lit aussi LiveScore depuis le 09-05 : la porte
# d'émission était plus stricte que la capacité de règlement.
#
# MESURE qui a motivé la décision (8 scans standard du 2026-09-21) : 23 des 54
# marchés vivants écartés « ligue non couverte » (43 %), et LiveScore en
# connaissait 21 sur 21 — la TOTALITÉ, dans chaque scan où la mesure apparaît.
# Le scan de 13:10 : Bulgarie Vtora Liga ×3, Danemark 1st Division, Roumanie
# Superliga. Ces matchs étaient jetés AVANT d'être valorisés : on ne saura
# jamais ce qu'ils valaient. Base de marchés attendue : 31 → ~52 (+68 %).
#
# BUDGET CHIFFRÉ (règle 13) : ZÉRO requête supplémentaire. `livescore_connait`
# est DÉJÀ appelé sur chacun de ces matchs depuis le 09-10 pour la mesure, avec
# un cache par journée et par processus sur le budget partagé
# `livescore_results` (LIVESCORE_DAILY_BUDGET, 120/jour alors). On rend décisif un
# appel qui avait déjà lieu.
#
# CRITÈRE DE RETRAIT DATÉ (règle 13) — revue le 2026-10-19, même échéance que
# l'expérience de frontière. L'élargissement SORT si les ligues nouvellement
# admises montrent un taux de résolution (réglés / réglés+expired,
# `perf_view.resolution_rate`) inférieur à celui des ligues couvertes par ESPN :
# « LiveScore connaît le match » n'est PAS « LiveScore publie un score final
# fiable », et un signal non réglé finit `expired` — ce qui DÉTRUIT la ligne
# d'échantillon au lieu de simplement la perdre. Les ligues admises apparaissent
# nommément dans `weekly_report.league_breakdown`, avec leur compte d'`expired`.
# REVUE DU 2026-10-19, faite le 2026-12-01 (43 jours de retard, trouvée par
# `ops.py revues`) — L'ÉLARGISSEMENT RESTE. Football, signaux du 09-21 au
# 12-01, chacun reclassé avec `_fixture_connue` contre le scoreboard ESPN de
# sa journée (74 journées relues) : 37 signaux admis par LiveScore SEUL,
# 37 réglés (100 %, Wilson [90,6 ; 100]) ; 848 listés par ESPN, 848 réglés.
# Aucun `expired` ni `closed` de football au ledger depuis le 09-21 (890
# lignes), aucun actif en souffrance. Le critère de retrait n'est pas rempli.
# À savoir : l'élargissement pèse 4 % des signaux de football (25 envoyés,
# 14-4, +6,88 u — trop peu pour juger), loin des +68 % de marchés attendus.
# Prochaine revue le 2027-03-01, même critère.
#
# INTERRUPTEUR D'ARRÊT, sur le précédent de `meta.betfair_suspendu` : poser
# `ops.py supabase meta-set perimetre_livescore off` coupe l'élargissement au
# scan suivant, sans déploiement. Toute autre valeur (ou l'absence de clé)
# le laisse actif.
PERIMETRE_LIVESCORE_META_KEY = "perimetre_livescore"
_PERIMETRE_LIVESCORE_OFF = ("off", "0", "false", "non")


def _perimetre_livescore_actif(sb) -> bool:
    """L'élargissement est-il actif ? Actif par défaut (décision opérateur du
    2026-09-21) ; coupé par `meta.perimetre_livescore` = off/0/false/non.
    Sans base : actif — on ne restreint pas le périmètre sur une panne de
    lecture, on le restreint sur une décision."""
    if sb is None:
        return True
    valeur = _meta_get(sb, PERIMETRE_LIVESCORE_META_KEY)
    return (valeur or "").strip().lower() not in _PERIMETRE_LIVESCORE_OFF


def _alerte_perimetre(sb, vivants: int, gardes: int, motifs: dict, log,
                      ls_connus: int = 0, non_couverts: int = 0) -> bool:
    """Telegram quand un run écarte plus de la moitié de ses marchés vivants.
    Rend True si l'alerte est partie. Sans Supabase (tests, base en panne) :
    rien — la dédup vit dans meta, et sans elle on spammerait à chaque tick.

    LE TEXTE DOIT DÉSIGNER LA BONNE CAUSE (2026-09-21). Il envoyait vérifier
    ESPN et relire l'incident du relais dans TOUS les cas — y compris quand le
    log immédiatement au-dessus disait « LiveScore connaît 5 des 5 matchs
    écartés ». Mesuré ce jour-là sur 8 scans standard : 23 des 54 marchés
    vivants écartés, et LiveScore en connaissait 21 sur 21 — soit la TOTALITÉ,
    dans chaque scan où la mesure apparaît. Ce n'est donc pas une panne ESPN,
    c'est l'écart connu entre la porte d'émission (`_reglable` : « ESPN
    liste-t-il ce match ? ») et la capacité de RÈGLEMENT, qui lit aussi
    LiveScore depuis le 2026-09-05. L'alerte a coûté un aller-retour de
    diagnostic vers le mauvais endroit : elle nomme désormais la cause.

    Élargir la porte reste une DÉCISION OPÉRATEUR (règle 11) — le message la
    pose, il ne la prend pas."""
    if sb is None or vivants < _PERIMETRE_ALERTE_MIN_VIVANTS:
        return False
    ecartes = vivants - gardes
    if ecartes <= vivants * _PERIMETRE_ALERTE_PART_MAX:
        return False
    detail = " · ".join(f"{k} ×{v}" for k, v in sorted(motifs.items(), key=lambda kv: -kv[1]))
    # Le trou de couverture connu, et non une panne : LiveScore couvre TOUT ce
    # qui a été écarté « ligue non couverte ». Envoyer vérifier ESPN serait
    # envoyer au mauvais endroit.
    if non_couverts and ls_connus == non_couverts:
        cause = (f"LiveScore connaît les {ls_connus} écarté(s) « ligue non couverte » : "
                 f"ce n'est PAS une panne ESPN, c'est la porte d'émission (_reglable, "
                 f"« ESPN liste-t-il ce match ? ») plus stricte que le règlement, qui "
                 f"lit LiveScore depuis le 2026-09-05. Élargir = décision opérateur.")
    elif non_couverts:
        cause = (f"LiveScore n'en connaît que {ls_connus} sur {non_couverts} — "
                 f"vérifier ESPN et les sources de scores (INCIDENTS « Le relais "
                 f"resté posé a détourné ESPN »).")
    else:
        cause = ("Un scan qui jette ses matchs n'émet rien — vérifier ESPN et les "
                 "sources de scores (INCIDENTS « Le relais resté posé a détourné ESPN »).")
    text = (f"⚠️ PÉRIMÈTRE — {gardes}/{vivants} marchés vivants réglables, "
            f"{ecartes} écartés ({ecartes / vivants:.0%}) : {detail}. {cause}")
    log.warning("PÉRIMÈTRE | %d/%d réglables seulement — alerte Telegram", gardes, vivants)
    return _alert_once(sb, "alert_perimetre", text)


def _filtrer_perimetre(matches: list, log, ligues_exclues: tuple = (), sb=None) -> list:
    """Applique les gardes du périmètre, loggue chaque refus, rend les
    matchs conservés. Une requête ESPN par sport présent, sur une fenêtre
    couvrant tous les coups d'envoi du run (cache de run, budget partagé).
    `ligues_exclues` : motifs opérateur (voir `_ligues_exclues`), appliqués
    AVANT tout le reste — un match d'une ligue exclue ne coûte rien.
    `sb` : pour l'alerte de contenu (`_alerte_perimetre`) ; None = muet."""
    if ligues_exclues:
        restants = []
        for m in matches:
            motif = _ligue_exclue(m.get("league") or "", ligues_exclues)
            if motif:
                log.info("HORS PÉRIMÈTRE | %s (%s) — ligue exclue par l'opérateur "
                         "(motif « %s »), écarté", m.get("match", "?"), m.get("league", "?"), motif)
            else:
                restants.append(m)
        if len(restants) < len(matches):
            log.info("PÉRIMÈTRE | %d match(s) en ligue exclue par l'opérateur",
                     len(matches) - len(restants))
        matches = restants
    vivants = []
    for m in matches:
        if _marche_vivant(m):
            vivants.append(m)
        else:
            log.info("MARCHÉ MORT | %s (%s) — prix sharp de %s sans marché d'exchange "
                     "derrière : personne ne le prend, écarté", m.get("match", "?"),
                     m.get("league", "?"), m.get("_soft_source"))
    fixtures_par_sport: dict[str, list | None] = {}
    # Les sports réglés hors ESPN (baseball → MLB statsapi) passent la garde
    # sans fixtures : les demander était une requête ESPN par jour et par run
    # pour rien (~100/jour sur 32 runs, mesuré le 2026-09-17).
    for sport in {(m.get("sport") or "").lower() for m in vivants} - _SPORTS_SANS_ESPN:
        dates = sorted(str(m.get("commence_time") or "")[:10]
                       for m in vivants if (m.get("sport") or "").lower() == sport
                       and m.get("commence_time"))
        if not dates:
            fixtures_par_sport[sport] = None
            continue
        try:
            fixtures_par_sport[sport] = _fixtures_espn(sport, dates[0], dates[-1])
        except Exception as e:                                    # noqa: BLE001
            log.warning("PÉRIMÈTRE | ESPN %s : %s — sport traité comme muet", sport, e)
            fixtures_par_sport[sport] = []
    gardes = []
    motifs: dict[str, int] = {}
    ls_connus = 0          # écartés QUAND MÊME, que LiveScore connaît
    ls_admis = 0           # admis GRÂCE à LiveScore (élargissement du 21/09)
    elargi = _perimetre_livescore_actif(sb)
    # Écartés AVANT le décompte : un match hors saison n'est ni « vivant non
    # réglable » ni une panne de source, il ne doit pas peser dans
    # `_alerte_perimetre`.
    en_saison = []
    for m in vivants:
        hors_saison = (_nhl_hors_saison(m, fixtures_par_sport)
                       or _nba_hors_saison(m, fixtures_par_sport))
        if hors_saison:
            log.info("HORS PÉRIMÈTRE | %s (%s) — %s : saison régulière "
                     "seulement (décision opérateur), écarté",
                     m.get("match", "?"), m.get("league", "?"), hors_saison)
        else:
            en_saison.append(m)
    vivants = en_saison
    for m in vivants:
        if _reglable(m, fixtures_par_sport):
            gardes.append(m)
            continue
        sport = (m.get("sport") or "").lower()
        raison = (_RAISON_JEUNES
                  if _section_jeunes(m.get("league") or "")
                  else "aucune source de scores pour ce sport"
                  if fixtures_par_sport.get(sport) is None
                  else "ESPN muet sur ce sport (panne ?)" if fixtures_par_sport.get(sport) == []
                  else _RAISON_NON_COUVERTE)
        if raison == _RAISON_NON_COUVERTE and _livescore_connait(
                m.get("match") or "", sport, str(m.get("commence_time") or "")[:10]):
            # Décisif depuis le 2026-09-21 (voir PERIMETRE_LIVESCORE_META_KEY) ;
            # simple mesure du 09-10 au 09-21, et à nouveau si l'opérateur
            # coupe l'élargissement.
            if elargi:
                ls_admis += 1
                gardes.append(m)
                log.info("RÉGLABLE VIA LIVESCORE | %s (%s, %s) — ESPN ne couvre pas "
                         "cette ligue ; LiveScore la règle depuis le 2026-09-05, admis",
                         m.get("match", "?"), m.get("league", "?"), sport)
                continue
            ls_connus += 1
            libelle = raison + " — LiveScore le connaît"
        else:
            libelle = raison
        # On compte sur la raison NUE : le suffixe est un libellé de log, pas
        # une catégorie. L'y mettre scindait `_RAISON_NON_COUVERTE` en deux
        # clés et ramenait `non_couverts` à 0 — donc une alerte qui repartait
        # désigner ESPN, exactement le défaut corrigé le 2026-09-21.
        motifs[raison] = motifs.get(raison, 0) + 1
        log.info("NON RÉGLABLE | %s (%s, %s) — %s, écarté",
                 m.get("match", "?"), m.get("league", "?"), sport, libelle)
    log.info("PÉRIMÈTRE | %d matchs → %d marchés vivants → %d réglables",
             len(matches), len(vivants), len(gardes))
    if ls_admis:
        log.info("PÉRIMÈTRE | %d match(s) admis GRÂCE à LiveScore (élargissement du "
                 "2026-09-21, prochaine revue le 2027-03-01) — sans eux : %d réglables",
                 ls_admis, len(gardes) - ls_admis)
    non_couverts = motifs.get(_RAISON_NON_COUVERTE, 0)
    if non_couverts:
        log.info("PÉRIMÈTRE | LiveScore connaît %d des %d matchs écartés « ligue non "
                 "couverte » — restés écartés (élargissement %s)", ls_connus, non_couverts,
                 "coupé par l'opérateur" if not elargi else "actif")
    # Les exclusions volontaires sortent du ratio ET du détail de l'alerte
    # (voir _RAISON_JEUNES) : l'alerte ne parle que de trous de couverture.
    jeunes = motifs.get(_RAISON_JEUNES, 0)
    motifs_alerte = {k: v for k, v in motifs.items() if k != _RAISON_JEUNES}
    _alerte_perimetre(sb, len(vivants) - jeunes, len(gardes), motifs_alerte, log,
                      ls_connus, non_couverts)
    return gardes


# ── Portfolio Balancer ────────────────────────────────────────────────

def _minutes_avant_coup_denvoi(s: dict) -> float | None:
    """match_time − scanned_at en minutes, None si l'un des deux manque ou ne
    se lit pas. L'inconnu n'est pas classé fantôme (même contrat que
    learning_layer.playable_rows : on ne peut pas prouver qu'il est hors zone)."""
    mt, sc = s.get("match_time"), s.get("scanned_at")
    if not mt or not sc:
        return None
    try:
        a = datetime.fromisoformat(str(mt).replace("Z", "+00:00"))
        b = datetime.fromisoformat(str(sc).replace("Z", "+00:00"))
        # Sans fuseau : UTC, la MÊME lecture que _emit. Sinon la soustraction
        # levait, le délai devenait « inconnu » et un pari à T-30 min sortait
        # recommandé — _emit, lui, l'avait laissé passer.
        if a.tzinfo is None:
            a = a.replace(tzinfo=timezone.utc)
        if b.tzinfo is None:
            b = b.replace(tzinfo=timezone.utc)
        return (a - b).total_seconds() / 60
    except (TypeError, ValueError):
        return None


def _shadow_reason(s: dict) -> str | None:
    """Pourquoi ce signal est fantôme — None s'il est à recommander.

    Les raisons de ZONE d'abord (_raison_de_zone), puis `plafond_edge` : un
    signal au-dessus du plafond d'edge appris (marqué par _emit), que rien
    d'autre n'écarte — exception de la bande de cote comprise. L'ordre garde
    à un basket d'avant les effectifs sa raison promouvable d'origine.
    En DERNIER, `nba_suspendue` (NBA_SUSPENDUE, décision opérateur du
    2026-12-04) : elle ne prend que les signaux NBA qui seraient partis."""
    raison = _raison_de_zone(s)
    if raison is None and s.get(_CLE_REFUS):
        return s[_CLE_REFUS]          # filet : un refus de justesse n'est jamais recommandé
    if raison is None and s.get(_CLE_PLAFOND):
        return _RAISON_PLAFOND
    if raison is None and NBA_SUSPENDUE and _ligue_nba(s.get("sport"), s.get("league")):
        return _RAISON_NBA_SUSPENDUE
    return raison


def _raison_de_zone(s: dict) -> str | None:
    """Raison de fantôme tenant au sport ou au délai — None s'il n'y en a pas.

    Quatre raisons, dans l'ordre, et TOUTES par SIGNAL (aucune ne dépend
    du mode du run) :
      · `shadow_sport`  — sport listé dans SHADOW_SPORTS (décision opérateur) ;
      · `t_minus_2h`    — le signal est à moins de
        core.learning_layer._PLAYABLE_MIN_MINUTES du coup d'envoi. La mesure
        du 2026-08-04 (39 % de réussite sur la tranche T-2h) portait sur la
        TRANCHE HORAIRE ; jusqu'au 2026-09-03 le fantôme n'était appliqué
        qu'au MODE golden — un scan standard tiré à 13:54 pour un match de
        15:00 émettait un signal T-66 min recommandé, envoyé, affiché. Borne
        IMPORTÉE, pas recopiée (règle n°6) : le moteur, la couche
        d'apprentissage et /performance découpent au même endroit.
      · `hors_zone_haute` — le signal est à PLUS de
        core.learning_layer._PLAYABLE_MAX_MINUTES du coup d'envoi (2026-09-21).
        La borne BASSE était importée et testée ici depuis le 2026-09-03 ; la
        borne HAUTE ne l'était pas, et la symétrie était rompue en silence.
        `HOURS_AHEAD` (run() — surchargeable par dispatch) et
        _PLAYABLE_MAX_MINUTES sont deux constantes INDÉPENDANTES qui
        coïncident aujourd'hui par hasard : dès qu'elles se découplent, un
        signal à T+30 h n'était pas fantôme, donc recommandé et envoyé, tout
        en étant exclu de learning_layer.playable_rows ET de
        perf_view.is_phantom — un pari conseillé que RIEN ne juge, le
        symétrique exact de l'incident des fantômes de septembre. Ce n'est pas
        théorique : 2 lignes de début août portent `is_shadow = false` au-delà
        de 48 h (ère du mode guerrilla, horizon 48 h, retiré le 2026-09-03).
        Aujourd'hui la branche ne change RIEN — 0 signal au-delà de 24 h dans
        tout le ledger post-A6 — c'est un filet posé avant d'en avoir besoin,
        pour qu'élargir la fenêtre un jour ne recrée pas le bug à l'autre bout
        de l'échelle.
      · `basket_avant_effectifs` — basket à plus de BASKET_AVANT_EFFECTIFS_MIN
        du coup d'envoi, dans la zone (2026-10-23) : la seule raison qu'un
        rafraîchissement plus proche du match lève (_save, promotion). La NBA
        de saison régulière en est sortie le 2026-12-01 (_nba_rouverte).
    Exception à `t_minus_2h` (BANDE_COTE_PROPOSEE, décision opérateur du
    2026-09-27) : une cote exécutable dans la bande 1,50-1,75 reste
    recommandée sous T-2h.
    La raison `golden_hour` (tout le run en mode golden) a disparu avec le
    mode le 2026-09-03 ; les lignes qui la portent en base sont de l'histoire,
    jamais réécrites (règle n°9).
    """
    if s.get("sport") in SHADOW_SPORTS:
        return "shadow_sport"
    minutes = _minutes_avant_coup_denvoi(s)
    if SHADOW_GOLDEN_HOUR and minutes is not None and minutes < _PLAYABLE_MIN_MINUTES:
        if BANDE_COTE_PROPOSEE and _dans_bande(s):
            return None
        return "t_minus_2h"
    if minutes is not None and minutes > _PLAYABLE_MAX_MINUTES:
        return "hors_zone_haute"
    if (s.get("sport") in BASKET_SPORTS_EFFECTIFS and minutes is not None
            and minutes > BASKET_AVANT_EFFECTIFS_MIN and not _nba_rouverte(s)):
        return _RAISON_PROMOUVABLE
    return None


def _nba_rouverte(s: dict) -> bool:
    """La NBA de saison régulière se recommande aussi au-delà de T-6h
    (NBA_AVANT_EFFECTIFS_ROUVERTE, 2026-12-01). Par LIBELLÉ de ligue, pas par
    sport : « basketball » sans le mot NBA, l'Euroleague et un libellé de
    présaison gardent la règle d'avant les effectifs. Un fantôme
    `basket_avant_effectifs` déjà en base est promu au scan suivant qui le
    revoit avec un edge (_save) — rien n'est réécrit à la main."""
    sport, league = s.get("sport"), s.get("league")
    return (NBA_AVANT_EFFECTIFS_ROUVERTE and _ligue_nba(sport, league)
            and not _presaison_nba_par_libelle(sport, league))


def _dans_bande(s: dict) -> bool:
    """Cote exécutable du signal dans la bande 1,50-1,75. `executable_odd`
    avant persistance, `xbet_odd` une fois en base (renommée à l'écriture)."""
    cote = s.get("executable_odd")
    return dans_bande_cote(cote if cote is not None else s.get("xbet_odd"))


def _hors_plafond(candidats: list) -> tuple[list, list]:
    """(candidats normaux, refus du plafond d'edge) — ordre conservé. Pure."""
    normaux = [c for c in candidats if not c.get(_CLE_PLAFOND)]
    return normaux, [c for c in candidats if c.get(_CLE_PLAFOND)]


def _arbitrer_familles(signals: list, au_plafond: list, actifs: list, log) -> list:
    """`_sans_contradiction` en deux temps, pour qu'un fantôme `plafond_edge`
    ne coûte jamais un pari envoyé (voir _RAISON_PLAFOND). Pure.

    1. Les signaux normaux s'arbitrent contre les actifs SAUF les lignes
       `plafond_edge` : avant le 2026-11-17 ces lignes n'existaient pas, elles
       ne tiennent donc aucune famille. Le même pari revu sous le plafond
       rafraîchit sa ligne et la promeut (_save).
    2. Les refus du plafond s'arbitrent ensuite contre TOUT — actifs et
       signaux normaux de ce scan : le premier arrivé tient, eux passent
       derrière."""
    tenants = [a for a in actifs if a.get("shadow_reason") not in _RAISONS_DE_MESURE]
    signals = _sans_contradiction(signals, tenants, log)
    if not au_plafond:
        return signals
    # Un refus de justesse (2026-12-01) ne tient rien non plus contre un
    # refus du plafond : deux mesures ne s'évincent pas.
    autres = [a for a in actifs if a.get("shadow_reason") not in _RAISONS_REFUS]
    return signals + _sans_contradiction(au_plafond, autres + signals, log)


def _refus_a_persister(refus: list, signals: list, actifs: list) -> list:
    """Les refus de justesse de CE scan à écrire en fantômes, marqués
    (`is_shadow`, `shadow_reason`) — core.constants.REFUS_DE_JUSTESSE. Pure.

    Passent DERRIÈRE tout le reste, dans cet ordre :
      1. hors zone jouable (2-24 h, bornes strictes, délai inconnu compris),
         sport en ombre, basket d'avant les effectifs : écarté — ces lignes
         ont déjà leur raison de fantôme, y ranger un pari sous la barre
         fausserait LEUR mesure ;
      2. sans identifiant de match ou de marché : écarté (l'index unique ne
         protégerait rien) ; `_emit` rejoué au prix de référence puis au
         meilleur prix : un seul par (match, marché), le plus proche de la barre ;
      3. emplacement (match, marché) tenu par une ligne d'une AUTRE nature
         — un vrai pari dont l'EV vient de glisser sous la barre, cas
         courant : écarté ici, il ne serait pas écrit et prendrait une place ;
      4. famille déjà tenue par un actif ou par un vrai pari de ce scan :
         écarté (_sans_contradiction — le premier arrivé tient) ;
      5. les REFUS_MAX_PAR_SCAN plus proches de LEUR barre (`_CLE_ECART`),
         pas les plus gros edges : sinon les `pire_cas` et les sports à
         seuil haut passeraient toujours devant."""
    occupes = {(a.get("match_id"), a.get("market_key")) for a in actifs
               if a.get("shadow_reason") not in _RAISONS_REFUS}
    par_cle: dict = {}
    for s in sorted(refus, key=lambda s: float(s.get(_CLE_ECART) or 0.0)):
        if not s.get("match_id") or not s.get("market_key") or _raison_de_zone(s) is not None:
            continue
        if (s["match_id"], s["market_key"]) in occupes:
            continue
        # Zone STRICTE : l'exception de la bande de cote laisse recommander un
        # pari sous T-2h, mais un refus n'y serait lu par aucune mesure de zone.
        minutes = _minutes_avant_coup_denvoi(s)
        if minutes is None or not _PLAYABLE_MIN_MINUTES <= minutes <= _PLAYABLE_MAX_MINUTES:
            continue
        par_cle.setdefault((s["match_id"], s["market_key"]), s)
    gardes = _sans_contradiction(list(par_cle.values()), list(actifs) + list(signals), _LOG_MUET)
    gardes = gardes[:_REFUS_MAX_PAR_SCAN]
    for s in gardes:
        s["is_shadow"], s["shadow_reason"] = True, s[_CLE_REFUS]
    return gardes


def _shadow_partition(signals: list) -> tuple[list, list]:
    """Sépare (à_recommander, fantômes) et MARQUE chaque signal
    (`is_shadow`, `shadow_reason`) — voir SHADOW_SPORTS en tête de fichier.

    Appelée AVANT la persistance depuis le 2026-09-03 : le drapeau part en
    base avec le signal (sql/migrate_v10_12_signals_shadow.sql), et le
    dashboard filtre dessus. Avant cela, rien au niveau de la ligne ne
    distinguait un fantôme : /api/signals et la page d'accueil montraient
    comme paris à poser des signaux que Telegram, lui, taisait. Les fantômes
    ne sont PAS jetés : ils sont persistés, réglés et appris comme les autres.
    """
    kept, shadowed = [], []
    for s in signals:
        raison = _shadow_reason(s)
        s["is_shadow"] = raison is not None
        s["shadow_reason"] = raison
        (shadowed if raison else kept).append(s)
    return kept, shadowed


def _portfolio_balance(candidates: list) -> list:
    """
    Enforce per-sport quota and sort by edge descending.
    A +5% NBA edge beats a +3% soccer edge even if soccer starts sooner.
    Returns at most SPORT_QUOTA[sport] signals per sport.
    """
    by_sport: dict[str, list] = {}
    for s in sorted(candidates, key=lambda x: x["edge_pct"], reverse=True):
        sport = s.get("sport", "soccer")
        by_sport.setdefault(sport, []).append(s)

    result = []
    for sport in _SPORT_ORDER:
        quota = SPORT_QUOTA.get(sport, 3)
        result.extend(by_sport.get(sport, [])[:quota])
    # Any sport not in _SPORT_ORDER (future-proofing)
    for sport, sigs in by_sport.items():
        if sport not in _SPORT_ORDER:
            result.extend(sigs[:SPORT_QUOTA.get(sport, 3)])
    return result


def _urgency_sort(s: dict, now) -> tuple:
    """Sort key: signaux < 4h d'abord (par heure ASC), puis par edge DESC."""
    mt = s.get("match_time") or ""
    try:
        mt_dt = datetime.fromisoformat(mt.replace("Z", "+00:00"))
        mins  = (mt_dt - now).total_seconds() / 60
        if 0 < mins <= 240:
            return (0, mins, -(s.get("edge_pct") or 0))
    except (TypeError, ValueError, OverflowError):
        pass
    return (1, 9999.0, -(s.get("edge_pct") or 0))


def _kickoff(leg: dict, now) -> str:
    """' · 21:00 UTC' for a match today, ' · 22/07 21:00 UTC' otherwise.
    Empty string when match_time is unusable — never a fabricated hour."""
    raw = leg.get("match_time") or ""
    if not raw:
        return ""
    try:
        mt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if mt.tzinfo is None:
        mt = mt.replace(tzinfo=timezone.utc)
    same_day = mt.date() == now.date()
    return f" · {mt.strftime('%H:%M') if same_day else mt.strftime('%d/%m %H:%M')} UTC"


def _signal_block(s: dict, now) -> str:
    """Un pari, format opérateur (2026-10-29) : événement, coup d'envoi,
    sélection, cote, book — rien d'autre, aucune mise."""
    emoji = SPORT_EMOJI.get(s.get("sport", "?"), "🎯")
    sel   = s.get("selection_name") or s.get("match", "?")
    lines = [f"{emoji} *{s.get('match', '?')}*{_kickoff(s, now)}\n"]
    # SIMPLE ET LISIBLE (décision opérateur du 2026-10-29) : le pari, la cote,
    # le book — plus de favori, de valeur ni de tranche.
    book = s.get("soft_book")
    chez = f" · {book}" if book else ""
    lines.append(f"   → {sel} @ {s.get('executable_odd', 0):.2f}{chez}\n")
    # Book autre que celui de référence (2026-09-27) : l'opérateur ne joue
    # que celui-là, il doit voir d'un coup d'œil ce qu'il ne peut pas prendre.
    hors_ref = avertissement_hors_reference(book, s.get("market_key"))
    if hors_ref:
        lines.append(f"   {hors_ref}\n")
    return "".join(lines)


def _telegram_signals(signals: list, now, matches: int, no_pin_count: int,
                      shadowed: list | None = None, encore: list | None = None) -> bool:
    """Envoie CHAQUE pari recommandé, en simple — décision opérateur du
    2026-09-03 : « oublie les combinés, affiche ce qui est disponible ».
    Jusqu'ici Telegram ne recevait qu'un combiné viable après taxe par
    fenêtre horaire (core/tax_engine.suggest_system) : des journées entières
    de paris persistés, mesurés, jamais annoncés. Les paris sont classés par
    urgence (coup d'envoi < 4 h d'abord, puis par edge).

    Format : `_signal_block` — aucune mise ni bankroll. Sans libellé de
    session (jargon). `no_pin_count` et `shadowed` ne sont plus lus.

    Rend True seulement si des paris ont été envoyés et que Telegram a
    accepté CHAQUE message : l'appelant ne pose le tampon de dédup qu'alors
    (un envoi partiel repartira en entier — un doublon plutôt qu'un silence).
    """
    # TELEGRAM SIMPLE (décisions opérateur du 2026-10-29) : les paris à jouer,
    # puis TOUJOURS le NOMBRE de paris encore jouables (`encore`, déjà
    # annoncés, coup d'envoi devant nous ; le nombre seul depuis le
    # 2026-10-31). Plus de « N matchs analysés · écartés ».
    # Rien de neuf ni d'encore jouable : SILENCE.
    jouables = section_encore_jouables(encore or [])
    if not signals and not jouables:
        log.info("Telegram : rien à jouer — silence (%d matchs analysés)", matches)
        return False
    if not signals:
        _telegram(f"📡 *PREDATOR* · {now.strftime('%H:%M')} UTC — aucun nouveau pari\n\n{jouables}")
        return False
    header = f"📡 *PREDATOR* · {now.strftime('%H:%M')} UTC — {len(signals)} pari(s) à jouer\n"
    blocks = ["\n" + _signal_block(s, now) for s in sorted(signals, key=lambda s: _urgency_sort(s, now))]
    if jouables:
        blocks.append("\n" + jouables + "\n")

    # Telegram : 4096 caractères par message — on coupe entre deux paris,
    # jamais au milieu d'une entité Markdown.
    full = header + "".join(blocks)
    if len(full) <= 4000:
        return _telegram(full)
    acceptes = [_telegram(header)]
    chunk = ""
    for part in blocks:
        if len(chunk) + len(part) > 3800:
            acceptes.append(_telegram(chunk))
            chunk = part
        else:
            chunk += part
    if chunk.strip():
        acceptes.append(_telegram(chunk))
    return all(acceptes)


def _segment_min_edge(dyn_thresholds: dict, dyn_segment_thresholds: dict,
                       sport: str, market_family: str) -> float:
    """
    Segment (sport, market family) MIN_EDGE if core/learning_layer.py has
    gathered enough samples for it yet, else the coarser sport-level
    threshold — see core/learning_layer.py:compute_and_save()'s segment
    layer. h2h/totals/spreads within the same sport can have very different
    reliability (e.g. push risk on totals), so they shouldn't necessarily
    share one bar once there's enough data to tell them apart.
    """
    sport_floor = dyn_thresholds.get(sport, MIN_EDGE)
    learned = dyn_segment_thresholds.get(f"{sport}:{market_family}", sport_floor)
    # Un seuil appris peut monter au-dessus du plancher, jamais descendre en
    # dessous — voir EV_EDGE_FLOOR dans core/constants.py.
    return max(learned, _EV_EDGE_FLOOR)


# ── main ─────────────────────────────────────────────────────────────

def run():
    budget = _arm_global_timeout()
    # Compteurs de non-capture de closing line : remis à zéro UNE fois par
    # run, pas par passe — `capture_from_scan` et `capture_from_exchange`
    # tournent tous deux dans ce run et leurs décomptes s'additionnent.
    _reset_causes_closing()
    _REFUS_DU_SCAN.clear()        # refus de justesse : ceux de CE scan seulement
    now     = datetime.now(timezone.utc)
    session = _market_session(now.hour)
    log.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    mode = "REPRICE 💹 Matchbook vs slate soft" if REPRICE else "STANDARD 24h"
    log.info("PAIM — %s | Multi-Sport + Portfolio Balancer | Session: %s | "
             "budget %ds", mode, session, budget)
    log.info("Scan start: %s | max_events=%d | quotas=%s",
             now.strftime("%Y-%m-%d %H:%M:%S UTC"), MAX_MATCHES,
             " ".join(f"{k}={v}" for k, v in SPORT_QUOTA.items()))

    # Credential failure must NOT block Telegram below — it's intentionally
    # decoupled from Supabase (see "toujours envoyé" further down) and stays
    # the user's only signal feed if the DB is misconfigured. So we log
    # CRITICAL and keep going with sb=None, but still fail the job (non-zero
    # exit) at the very end so GitHub Actions surfaces it loudly instead of
    # a silent multi-hour string of per-signal RLS errors.
    credentials_failed = False
    try:
        sb = get_db(write=True)
    except MissingCredentialsError as e:
        log.critical("%s", e)
        sb = None
        credentials_failed = True
    if sb:
        try:
            _purge_old_signals(sb)
        except Exception as e:
            log.error("Purge failed (continuing): %s", e)

    # Load sport-specific MIN_EDGE thresholds from learning layer
    dyn_thresholds: dict[str, float] = {}
    dyn_segment_thresholds: dict[str, float] = {}
    if sb:
        try:
            dyn_thresholds = _load_thresholds(sb)
            if any(v != MIN_EDGE for v in dyn_thresholds.values()):
                log.info("Dynamic thresholds: %s",
                         " | ".join(f"{k}={v:.2f}%" for k, v in dyn_thresholds.items()))
        except Exception as e:
            log.warning("load_thresholds: %s — using default %.1f%%", e, MIN_EDGE)
        try:
            dyn_segment_thresholds = _load_segment_thresholds(sb)
            if dyn_segment_thresholds:
                log.info("Segment thresholds: %s",
                         " | ".join(f"{k}={v:.2f}%" for k, v in dyn_segment_thresholds.items()))
        except Exception as e:
            log.warning("load_segment_thresholds: %s — sport-level thresholds only", e)
        try:
            _EDGE_CEILINGS.update(_load_edge_ceilings(sb))
            if _EDGE_CEILINGS:
                log.info("Plafonds d'edge appris : %s",
                         " | ".join(f"{k}<={v:.1f}%" for k, v in _EDGE_CEILINGS.items()))
            _ODDS_CEILINGS.update(_load_odds_ceilings(sb))
            if _ODDS_CEILINGS:
                log.info("Plafonds de cote appris : %s",
                         " | ".join(f"{k}<={v:.2f}" for k, v in _ODDS_CEILINGS.items()))
        except Exception as e:
            log.warning("load_edge_ceilings: %s — bornes globales seules", e)

    # ══ SOURCE PIPELINE — 2 NIVEAUX ══════════════════════════════════
    # Tier 1: The Odds API  → real 1XBet + Pinnacle, même event (idéal)
    # Tier 2: sources réelles gratuites → odds-api.io + titan007
    #         + odds-api.io + titan007, enrichis par l'exchange (Matchbook).
    # Les anciens Tier 2 « recherche web Pinnacle » et Tier 3 « estimateur
    # IA » ont été SUPPRIMÉS le 2026-09-02 avec Groq/Tavily : un prix sharp
    # généré par un LLM n'est pas une observation (cf. A6, oracle). Un match
    # sans prix sharp RÉEL est écarté.

    matches        = []
    xbet_matches   = []   # matchs du Tier 2 (odds-api.io, titan007)
    no_pin_count   = 0
    tier2_avec_sharp: list = []   # matchs du Tier 2 à prix sharp — plafonnés APRÈS le périmètre

    # ── Tier 1: The Odds API ──────────────────────────────────────────
    # Horizon unique de 24 h pour les deux modes (HOURS_AHEAD reste
    # surchargeable par le dispatch). Les horizons 2 h (golden) et 48 h
    # (guerrilla) sont partis avec leurs modes le 2026-09-03.
    hours_ahead = int(os.environ.get("HOURS_AHEAD", 24))
    if REPRICE:
        log.info("💹 REPRICE — slate soft en cache + Matchbook frais, zéro source payante")
    elif not ODDS_API_ENABLED:
        # Tier 1 éteint (ODDS_API absent) : sources gratuites uniquement.
        log.info("🚫 OddsAPI éteint — Tier 1 sauté, sources gratuites "
                 "uniquement (%dh window)", hours_ahead)
    else:
        # Fenêtre ramenée 72h/48h → 24h le 2026-08-04. Deux mesures, pas une
        # intuition :
        #
        # 1) COÛT — le tarif OddsAPI se paie par LIGUE peuplée, pas par match.
        #    Relevé sur les 19 sport-keys via /events (endpoint gratuit) :
        #    24h → 4 ligues = 9 crédits | 48h → 7 ligues = 18 | 72h → 7 = 18.
        #    72h et 48h coûtaient donc STRICTEMENT la même chose : seul le
        #    passage à 24h coupe la facture (moitié). Avec un plan 500/mois
        #    (voir core/odds_api.py), ça double la durée de vie d'une clé.
        #
        # 2) RENDEMENT — ai_learning_ledger, 201 signaux réglés depuis le
        #    2026-07-06, découpés par avance à l'émission :
        #      2-24h  : 90 réglés, 60,0% de réussite, ROI +8,6%  ← la zone utile
        #      24-48h : 24 réglés, 20,8% pour 51,2% requis, ROI -62,8% (p=0,0023)
        #      >48h   : 17 signaux, 17 'expired', ZÉRO jamais réglé
        #    Au-delà de 24h on payait donc soit des paris perdants, soit des
        #    signaux qui expiraient avant le coup d'envoi.
        #
        # Ce n'est PAS le gouverneur de quota supprimé le 2026-08-01 (décision
        # opérateur « ne pas rationner ») : aucun signal rentable n'est sacrifié
        # ici, on cesse d'acheter une tranche mesurée déficitaire. Élargir reste
        # possible sans toucher au code via HOURS_AHEAD — le filtre J+72h de
        # _emit() plus haut reste en place précisément pour ce cas.
        log.info("⚡ Tier 1 — The Odds API (%dh window)...", hours_ahead)

    # ODDS_API_ENABLED en tête : obsolète = aucun appel, et surtout AUCUNE
    # alerte de pool. Les alertes vivent dans ce bloc, donc les éteindre est
    # automatique — c'est voulu : un pool mort n'est plus une panne, c'est
    # l'état nominal. Sans ça, Telegram recevrait « rotation requise » à
    # chaque scan, pour toujours (même leçon que le mode REPRICE muet).
    spend_policy = None           # lu plus bas par l'achat différé du sharp
    if not REPRICE:
        # Hors du bloc OddsAPI : la question doit partir même un jour où
        # OddsAPI est éteint (pool mort). Jamais en reprice (tick horaire).
        _demander_reactivation(sb, now)
    if ODDS_API_ENABLED and not REPRICE:
        spend_policy = _build_spend_policy(sb, now)
        oddsapi_events = fetch_odds(hours_ahead=hours_ahead, spend_policy=spend_policy)
        if spend_policy is not None and spend_policy.skipped:
            log.info("DÉPENSE | %d ligue(s) peuplée(s) non payée(s) ce scan : %s",
                     len(spend_policy.skipped),
                     ", ".join(k for k, _ in spend_policy.skipped))
        if spend_policy is not None:
            _oddsapi_note_demand(sb, now, spend_policy.engaged,
                                 spend_policy.refuse_plafond)
        _alert_oddsapi_pool_levels(sb)
        if not oddsapi_events:
            _alert_oddsapi_pool_if_dead(sb)
        if oddsapi_events:
            matches      = oddsapi_events[:MAX_MATCHES]
            sports_found = set(e.get("sport","?") for e in matches)
            log.info("✅ Tier 1 OK — %d/%d events | sports: %s",
                     len(matches), len(oddsapi_events), " ".join(sorted(sports_found)))

            # ── Closing line — free ride on the payload we just paid for ──
            # Runs on the FULL event list, before MAX_MATCHES truncation and
            # before the portfolio balancer: pricing bets already placed is
            # unrelated to how many new ones this scan may emit. Unlike
            # run_closing_line.py's
            # oracle this prices totals/spreads too — the markets that were
            # structurally unmeasurable until now (see core/closing_line.py).
            if sb:
                try:
                    capture_from_scan(sb, oddsapi_events, now)
                except Exception as e:
                    log.warning("Closing-line capture: %s", e)


    # ── REPRICE : le slate soft vient du cache, pas d'une source payante ──
    # Sortie AVANT le fetch Matchbook et sans AUCUNE alerte : un cache
    # vide/expiré n'est pas une panne (le prochain scan complet le remplit),
    # et un tick muet ne doit ni spammer Telegram ni toucher harvest_empty_at.
    if REPRICE:
        matches = (_get_cached(sb, "cache_soft_slate", _TTL_SOFT_SLATE) or []) if sb else []
        if not matches:
            log.info("💹 REPRICE — cache_soft_slate vide/expiré → exit (rien à repricer)")
            if sb:
                _heartbeat(sb, now, None, None)
            _persister_causes_closing(sb, now)
            if credentials_failed:
                raise SystemExit(1)
            return
        log.info("💹 REPRICE — %d matchs soft relus du cache", len(matches))

    # ── Tier 1.5: exchanges (prix sharp pair-à-pair) ───────────────────
    # Remplace un prix Pinnacle ESTIMÉ — ou absent — par un vrai prix
    # d'exchange. Deux fournisseurs, sans clé ni compte :
    #
    #   Matchbook — 700 req/min, milieu back/lay (marge ≈ 0,1 %) : la
    #               référence sharp de premier ordre, et la seule qui
    #               survive à un pool OddsAPI mort.
    #   Smarkets  — en COMBLEMENT derrière Matchbook, scans standard seuls.
    #
    # Betfair (Tier 1.5 historique, prioritaire quand il répondait) a été
    # RETIRÉ le 2026-09-09 sur décision opérateur (règle 13) : 0 marché
    # chargé depuis le 2026-07-09, compte banni puis nouveau compte sans clé
    # d'application possible. Voir INCIDENTS.md « Betfair retiré ».
    exchange_prices: dict = {}
    if not _MATCHBOOK_OFF:
        mb_prices = fetch_matchbook_prices(
            # americanfootball (2026-09-29) : NFL (NCAAF retirée le 2026-10-06,
            # ses prix reviennent encore mais plus aucun soft ne les croise), sous le même sport
            # Matchbook — le prix sharp des matchs que seul odds-api.io rend
            # exécutables (voir core/odds_api_io, « FOOTBALL AMÉRICAIN »).
            sports=["soccer", "basketball", "baseball", "hockey", "tennis", "mma",
                    "americanfootball"],
            hours_ahead=hours_ahead,
        )
        exchange_prices.update(mb_prices)
        if mb_prices:
            log.info("💹 Matchbook OK — %d marchés sharp", len(mb_prices))

    # Smarkets (2026-09-08) : exchange de comblement derrière Matchbook
    # (setdefault) — un match qu'aucun autre exchange ne cote n'est plus un
    # « MARCHÉ MORT ». Le compte des « nouveaux » est LA mesure du critère de
    # retrait (core/smarkets.py). Scans standard seulement : REPRICE a 300 s
    # de budget et Matchbook y suffit ; Smarkets prend ~100 appels espacés
    # d'une seconde (débit 429).
    if not _SMARKETS_OFF and not REPRICE:
        sm_prices = fetch_smarkets_prices(
            sports=["soccer", "tennis", "hockey", "baseball", "mma", "basketball",
                    "americanfootball"],
            hours_ahead=hours_ahead,
        )
        # « Nouveau » au sens du rapprochement flou (Sheff Utd = Sheffield
        # United) : la mesure du critère de retrait, pas une clé brute — et
        # un match déjà coté n'est PAS ajouté une seconde fois (voir
        # core/exchange_match.combler).
        nouveaux = _combler_exchange(exchange_prices, sm_prices)
        if sm_prices:
            log.info("💹 Smarkets OK — %d marchés sharp (+%d nouveaux hors Matchbook, "
                     "total exchange %d)", len(sm_prices), nouveaux, len(exchange_prices))

    # odds-api.io paie d'abord les matchs qui ont un prix sharp ici (voir
    # core/odds_api_io, « CALENDRIER PAGINÉ ») — posé AVANT le Tier 2, et
    # vidé quand les exchanges n'ont rien rendu.
    _declarer_prix_exchange(exchange_prices)
    # … et ne paie AUCUN match d'une ligue exclue par l'opérateur (2026-12-01) :
    # les mêmes motifs que _filtrer_perimetre, posés avant l'achat.
    _declarer_ligues_exclues(_ligues_exclues(sb))
    if exchange_prices:
        _enrich_from_exchange(matches, exchange_prices, log)

        # ── Closing line — free ride on the sharp prices we just loaded ────
        # Depuis l'obsolescence d'OddsAPI (2026-08-26) la voie gratuite et
        # exacte de capture_from_scan est morte : il ne restait que l'oracle
        # web-search, h2h favori, sur le budget Groq des scans. Ces prix
        # d'exchange sont déjà là, à chaque scan et REPRICE compris — c'est le
        # tick horaire, celui qui compte.
        #
        # On passe le dict de prix BRUT, pas `matches` enrichis : voir la
        # docstring de capture_from_exchange. _enrich_from_exchange n'écrase
        # `odds_pinnacle` que sur les matchs SANS prix sharp : sur un match
        # qui a déjà son Pinnacle, lire le match enrichi stockerait le prix
        # d'ENTRÉE comme prix de clôture, avec un CLV nul, une exécution
        # verte et aucune trace.
        if sb:
            try:
                capture_from_exchange(sb, matches, exchange_prices, now)
            except Exception as e:
                log.warning("Closing-line exchange: %s", e)
    else:
        log.info("💹 Exchange: 0 marché sharp (Matchbook vide ou géobloqué, Smarkets muet)")

    # ── Un Tier 1 vide descend au Tier 2, toujours ──────────────────────
    # Jusqu'au 2026-09-01 un tick dont le Tier 1 rendait 0 event sortait ici
    # (« lignes stables »). Ce raisonnement datait d'un Tier 2 fait de
    # recherche web (lente, rate-limitée). Depuis, le Tier 2 c'est
    # odds-api.io, titan007 et Matchbook — les sources qui portent TOUT le
    # volume. Une sortie anticipée les rendrait muettes dès que le pool est
    # vide ou hors fenêtre (no-op constaté en prod, run 32965494280).
    # Gardien : tests/test_oddsapi_obsolete.py.

    # ── REPRICE : seuls les matchs repricés par l'exchange continuent ────
    # Un match que Matchbook ne couvre pas (et sans Pinnacle réel conservé
    # du scan complet) est simplement écarté.
    if REPRICE:
        before = len(matches)
        matches = [m for m in matches
                   if (m.get("odds_pinnacle") or {}).get("1", 0) > 1.01
                   and (m.get("odds_pinnacle") or {}).get("2", 0) > 1.01]
        if before - len(matches):
            log.info("💹 REPRICE — %d/%d matchs sans prix sharp écartés "
                     "(aucune recherche web en reprice)", before - len(matches), before)
        if not matches:
            log.info("💹 REPRICE — 0 match repricé par l'exchange → exit")
            if sb:
                _heartbeat(sb, now, None, None)
            _persister_causes_closing(sb, now)
            if credentials_failed:
                raise SystemExit(1)
            return

    # ── Tier 2 : sources réelles gratuites — TOUS les ticks sauf REPRICE ──
    # Ce bloc a été gardé successivement sur `matches` puis sur `tier1_ok`,
    # et les deux gardes ont produit LA MÊME classe de bug (une source qui
    # rend quelque chose masque toutes les autres) :
    #   · run 30768093911 : 1 combat UFC dans `matches` → 0 match foot
    #     scanné, 0 signal — d'où le passage de `matches` à `tier1_ok` ;
    #   · run 33551932260 (2026-09-01, mesuré à l'audit du 02/09) : Tier 1
    #     rend 50 events de tennis US Open sans edge → `tier1_ok=True` →
    #     titan007/odds-api.io jamais interrogés, 0 signal. Volume
    #     émis : 26/j avant le rallumage OddsAPI, 4/j après — le Tier 1
    #     affamait le Tier 2 qui portait tout le volume (foot hors-Europe).
    # Le Tier 2 tourne donc SANS regarder le Tier 1 : chaque source y a son
    # budget journalier propre, et la fusion en aval déduplique par nom de
    # match avant le balancer. Seul REPRICE saute TOUT le tier : slate en
    # cache, coupe-circuit ni lu ni écrit, aucune alerte « 0 matchs ».
    if not REPRICE:
        # Coupe-circuit : une tentative vide il y a < HARVEST_EMPTY_TTL_H ne
        # se rejoue pas — voir le bloc « Horodatages meta » plus haut. Depuis
        # le retrait du LineFeed (2026-09-03), le harvest COMPLET ne diffère
        # du chemin direct que par le line shopping et la mesure de
        # consensus : c'est ce que le coupe-circuit épargne.
        skipped_age = _harvest_recently_empty(sb)
        if skipped_age is not None:
            # odds-api.io et titan007 sont authentifiés par clé / tolérés,
            # gratuits, avec un quota PROPRE par sport : les sauter ne
            # protège rien et prive le scan de ses sources réelles. Constaté
            # en production le 2026-08-20 (run 18:30) — le coupe-circuit posé
            # le matin même court-circuitait api-sports (retiré depuis) par ricochet.
            log.warning("📡 Tier 2 — harvest complet SAUTÉ (line shopping, "
                        "consensus) : dernière tentative vide il y a %.1fh (< %.0fh) — "
                        "odds-api.io et titan007 restent interrogés en direct",
                        skipped_age, _HARVEST_EMPTY_TTL_H)
            # Titan007 fait partie du chemin économique pour la même raison
            # qu'odds-api.io : budget journalier propre. L'oublier
            # ici reproduit le bug corrigé par a0767c8 (source saine
            # court-circuitée par ricochet).
            xbet_matches = (_odds_api_io_all(hours_ahead=hours_ahead)
                            + _titan007_fetch(hours_ahead=hours_ahead))
        else:
            log.info("📡 Tier 2 — Harvest odds-api.io + titan007 (+ consensus Kalshi/Polymarket)...")
            xbet_matches = fetch_matches()
            _note_harvest_result(sb, xbet_matches)
        # Abandon seulement si RIEN n'a été trouvé nulle part : depuis que ce
        # tier n'est plus gardé par `matches`, il peut s'exécuter alors que la
        # recherche MMA/eSports/alternatifs a déjà rempli `matches`. Sortir ici
        # jetterait ces événements-là.
        if not xbet_matches and not matches:
            if ODDS_API_ENABLED:
                msg = "📡 PREDATOR: 0 matchs trouvés — Tier 1 vide et harvest (odds-api.io/titan007) sans résultat."
                # Cause OddsAPI : n'a de sens que si on l'interroge encore.
                # Obsolète, un pool mort n'explique plus rien — l'afficher
                # enverrait chercher une clé dont le pipeline n'a plus besoin.
                st = _odds_pool_status()
                if st["total"] and st["live"] == 0:
                    msg += (f"\n🔑 CAUSE : {st['dead']}/{st['total']} clé(s) OddsAPI épuisée(s) "
                            f"({st['reason']}) — rotation requise : "
                            f"`python scripts/rotate_odds_key.py --add <clé>`")
            else:
                msg = ("📡 PREDATOR: 0 matchs trouvés — sources gratuites "
                       "(odds-api.io, titan007, Matchbook, harvest soft) "
                       "sans résultat. OddsAPI est obsolète : ce n'est PAS une "
                       "histoire de clé.")
            log.warning(msg)
            # Dédupliqué : ce message partait à CHAQUE run (40/jour) sans
            # jamais nommer la cause ; une fois par _ALERT_TTL_H avec la cause
            # vaut mieux que 40 fois sans.
            _alert_once(sb, "alert_no_matches", msg)
            if sb:
                _heartbeat(sb, now, 0, 0)
            _persister_causes_closing(sb, now)
            # CONTRAT DE FIN (B5). Zéro match n'est un échec que si des sources
            # ont RÉPONDU : un créneau réellement creux reste vert. Matchbook
            # sert de témoin — gratuit, illimité, il rend 141 à 202 marchés
            # quand le réseau et le pipeline vont bien (INCIDENTS.md). Des marchés
            # chargés et zéro match, c'est nous qui avons perdu la donnée.
            _terminer_run(verdict_de_fin(
                sources_joignables=bool(exchange_prices),
                matches_vus=0), contexte="scan")
            _echouer_si_recolte_partielle()
            if credentials_failed:
                raise SystemExit(1)
            return

        # Prix sharp PAYÉS à OddsAPI sans book d'exécution (2026-09-29,
        # décision opérateur « continue à payer ») : la NFL n'y a pas de
        # 1xbet, mais son Pinnacle est la meilleure référence qui existe pour
        # les matchs NFL qu'odds-api.io rend exécutables. Posé AVANT les
        # exchanges : Pinnacle reste la référence, Matchbook/Smarkets passent
        # ensuite en contre-expertise (rôle 1 de _enrich_from_exchange).
        # Achat DIFFÉRÉ (2026-09-29) : les ligues où OddsAPI ne cote aucun
        # book d'exécution (NFL, NCAAF…) ne sont achetées que MAINTENANT, et
        # seulement pour leurs matchs que le Tier 2 vient de rendre
        # exécutables — 0 crédit s'il n'y en a aucun. Leur demande entre au
        # compteur du jour comme celle du Tier 1.
        if ODDS_API_ENABLED and not REPRICE and xbet_matches and spend_policy is not None:
            engage0, refuse0 = spend_policy.engaged, spend_policy.refuse_plafond
            _oddsapi_acheter_sharp_differe(xbet_matches, spend_policy)
            if spend_policy.engaged != engage0 or spend_policy.refuse_plafond != refuse0:
                _oddsapi_note_demand(sb, now, spend_policy.engaged - engage0,
                                     spend_policy.refuse_plafond - refuse0)
        sharp_payes = _oddsapi_sharp_sans_execution() if ODDS_API_ENABLED else {}
        if xbet_matches and sharp_payes:
            _enrich_from_exchange(xbet_matches, sharp_payes, log)

        # Second passage de l'exchange : les matchs du Tier 2 viennent
        # d'apparaître, ils n'existaient pas lors du premier. Fait AVANT la
        # recherche web pour que chaque match servi ici n'y soit pas envoyé.
        if xbet_matches and exchange_prices:
            _enrich_from_exchange(xbet_matches, exchange_prices, log)

        if xbet_matches:
            log.info("%d matchs Tier 2 chargés — tri sharp réel...", len(xbet_matches))
            # MESURE SEULE (core/mesure_books) — avant tout dé-doublonnage :
            # une grande ligue déjà servie par le Tier 1 n'en est pas exclue.
            _mesurer_books_candidats(sb, xbet_matches, now, log)
        # Melbet expose le MMA (sport_id=5) et OddsAPI (mma_mixed_martial_arts)
        # livre la même carte : les deux sources peuvent rendre le même
        # événement. Le doublon compterait deux fois dans le quota par sport
        # de _portfolio_balance().
        seen = {m.get("match", "").strip().lower() for m in matches}
        # Un match sans prix sharp RÉEL (OddsAPI/titan007 ou
        # enrichissement exchange) est écarté — les repêchages par recherche
        # web (fetch_pinnacle_prices) et par oracle LLM ont été SUPPRIMÉS le
        # 2026-09-02 avec Groq/Tavily : une cote générée n'est pas une
        # observation, et c'est précisément la fabrique à faux edge d'A6.
        # LE PRIX SHARP D'ABORD, LA COUPE ENSUITE (2026-09-29). La boucle
        # était `for m in xbet_matches[:MAX_MATCHES]` : les 50 PREMIERS matchs
        # du harvest, qui sert le foot en tête (107 odds-api.io + 30 titan007
        # au scan de 09:11). Tennis, basket, hockey, MMA et football
        # américain n'étaient JAMAIS examinés — 289 chargés, 50 regardés,
        # tous de foot. On garde désormais tout match qui a un prix sharp,
        # et le plafond se RÉPARTIT entre sports (`_repartir_par_sport`).
        # LE PÉRIMÈTRE D'ABORD, LA COUPE ENSUITE (2026-11-10) : tous les
        # matchs à prix sharp entrent ici, et `_plafonner_tier2` ne coupe
        # qu'APRÈS `_filtrer_perimetre` — voir sa docstring.
        # Un sport RETIRÉ par l'opérateur (baseball, 2026-09-17, « sport
        # entier ») reste servi par odds-api.io : seule la coupe à 50 l'avait
        # tenu loin de l'émission. Le périmètre se dit ici, explicitement —
        # `sports_au_perimetre` est dérivé de SPORT_KEYS (règle 6).
        perimetre = _sports_au_perimetre()
        hors_perimetre: dict[str, int] = {}
        avec_sharp: list = []
        sans_sharp: dict[str, int] = {}
        ecartes_sans_sharp: list = []
        for m in xbet_matches:
            if m.get("match", "").strip().lower() in seen:
                continue
            if (m.get("sport") or "") not in perimetre:
                sp = m.get("sport") or "?"
                hors_perimetre[sp] = hors_perimetre.get(sp, 0) + 1
                continue
            if m.get("odds_pinnacle"):
                avec_sharp.append(m)
            else:
                sp = m.get("sport") or "?"
                sans_sharp[sp] = sans_sharp.get(sp, 0) + 1
                ecartes_sans_sharp.append(m)
        no_pin_count += sum(sans_sharp.values())
        if hors_perimetre:
            log.info("TIER 2 | hors périmètre (sport retiré du scan, décision opérateur), "
                     "écartés : %s", ", ".join(f"{sp}={n}" for sp, n in sorted(hors_perimetre.items())))
        if sans_sharp:
            log.info("TIER 2 | écartés faute de prix sharp (Échec prix Sharp) : %s",
                     ", ".join(f"{sp}={n}" for sp, n in sorted(sans_sharp.items())))
            _diagnostic_sans_sharp(ecartes_sans_sharp, [exchange_prices, sharp_payes], log)
        tier2_avec_sharp = avec_sharp
        matches.extend(avec_sharp)

        if matches:
            log.info("✅ Tier 1+2 — %d matchs avec prix Sharp", len(matches))

    # L'ancien Tier 3 « estimateur IA » (cotes de mémoire d'entraînement,
    # marquées _estimated) a été SUPPRIMÉ le 2026-09-02 — même décision que
    # l'oracle : le moteur ne compare plus jamais un prix soft réel à un prix
    # sharp inventé.
    if not matches:
        # Ici le Tier 2 a rendu des matchs (sinon la sortie « 0 matchs »
        # plus haut) : aucun n'est au périmètre avec un prix sharp réel.
        # Une fois par _ALERT_TTL_H, comme les autres alertes de panne.
        _alert_once(sb, "alert_sources_epuisees",
                    f"⚠️ PREDATOR : 0 match exploitable — {len(xbet_matches)} match(s) "
                    f"récolté(s), aucun au périmètre avec un prix sharp réel.")
        if sb:
            _heartbeat(sb, now, 0, 0)
        _persister_causes_closing(sb, now)
        _echouer_si_recolte_partielle()
        if credentials_failed:
            raise SystemExit(1)
        return

    # ── Périmètre : marchés vivants, ligues réglables (2026-09-03) ────────
    # AVANT la photographie du slate : un match banni ne doit pas revenir
    # par le cache du tick reprice suivant.
    matches = _filtrer_perimetre(matches, log, _ligues_exclues(sb), sb=sb)
    matches = _plafonner_tier2(matches, tier2_avec_sharp, MAX_MATCHES, log)
    if not matches:
        log.warning("PÉRIMÈTRE | aucun match ne passe les gardes (marché vivant + réglable)")
        if sb:
            _heartbeat(sb, now, 0, 0)
        _persister_causes_closing(sb, now)
        _echouer_si_recolte_partielle()
        if credentials_failed:
            raise SystemExit(1)
        return

    # ── Photographie du slate soft pour le mode REPRICE ──────────────────
    # Chaque scan COMPLET (standard) écrit ici ; jamais reprice (ré-écrire
    # rafraîchirait updated_at à chaque tick horaire : le TTL ne serait
    # jamais atteint et des cotes soft mortes seraient repricées
    # indéfiniment).
    if sb and not REPRICE:
        try:
            _poser_identifiants_io(matches, log)
            slate = _trim_soft_slate(matches)
            _set_cached(sb, "cache_soft_slate", slate)
            log.info("💹 Slate soft photographié pour REPRICE — %d matchs", len(slate))
        except Exception as e:
            log.warning("cache_soft_slate: %s", e)

    candidates = []

    for m in matches:
        try:
            _evaluer_match(m, candidates, sb, now, log, dyn_thresholds, dyn_segment_thresholds)
        except Exception as e:
            log.error("Match error [%s]: %s", m.get("match", "?"), e)
            continue

    # ── Portfolio Balancer — apply quota + alpha priority ─────────────
    # Les refus du plafond d'edge restent HORS quota : triés par edge, ils
    # auraient pris la place d'un pari à envoyer (voir _RAISON_PLAFOND).
    candidates, au_plafond = _hors_plafond(candidates)
    signals = _portfolio_balance(candidates)
    discarded = len(candidates) - len(signals)
    if discarded:
        log.info("Portfolio Balancer: %d candidates → %d kept (%d quota-trimmed)",
                 len(candidates), len(signals), discarded)

    # ── Un match = un pari par famille, d'un scan à l'autre (2026-09-15) ──
    # AVANT le partage fantôme/recommandé : Telegram et la base partent de
    # `signals`.
    actifs = _actifs_des_matchs(sb, signals + au_plafond, log)
    signals = _arbitrer_familles(signals, au_plafond, actifs, log)

    # ── Relecture du prix soft avant envoi — ticks REPRICE (2026-12-01) ──
    # Un pari NOUVEAU né d'un prix en cache est rejoué sur le prix relu :
    # voir core.constants.RELECTURE_AVANT_ENVOI.
    if REPRICE and _RELECTURE_AVANT_ENVOI:
        signals, relectures = _relire_avant_envoi(
            signals, matches, actifs, log,
            lambda m, sortie: _evaluer_match(m, sortie, sb, now, _LOG_MUET,
                                             dyn_thresholds, dyn_segment_thresholds))
        _journaliser_relectures(sb, relectures, now, log)
    sport_counts = {}
    for s in signals:
        sport_counts[s.get("sport", "?")] = sport_counts.get(s.get("sport", "?"), 0) + 1
    if sport_counts:
        log.info("Allocation: %s", " | ".join(
            f"{SPORT_EMOJI.get(sp,'🎯')} {sp}={n}" for sp, n in sport_counts.items()))

    # ── Mode FANTÔME — AVANT la persistance (2026-09-03) ──────────────
    # Le drapeau doit partir en base avec la ligne : c'est lui que le
    # dashboard filtre. Tout est persisté, réglé et appris — seule la
    # recommandation sortante (Telegram, dashboard) s'arrête. Pas d'alerte
    # Telegram (un fantôme est un réglage permanent, pas un incident) : le
    # scan standard se contente de COMPTER ses écartés dans son bilan.
    recommandes, shadowed = _shadow_partition(signals)
    if shadowed:
        by_reason: dict[str, int] = {}
        for s in shadowed:
            k = f"{s.get('sport', '?')}/{s.get('shadow_reason')}"
            by_reason[k] = by_reason.get(k, 0) + 1
        log.info("FANTÔME | %d signaux mesurés mais non recommandés (%s)",
                 len(shadowed), " ".join(f"{k}={n}" for k, n in sorted(by_reason.items())))

    # ── B. Bulk-save balanced signals to Supabase ─────────────────────
    saved_count = 0
    if sb and signals:
        for s in signals:
            if _save(sb, s):
                saved_count += 1
        log.info("Supabase: %d/%d signals persisted", saved_count, len(signals))
        if saved_count == 0:
            log.error("All %d signals failed to persist to Supabase — Telegram will still send them", len(signals))

    # ── B bis. Refus de justesse — APRÈS les vrais paris, jamais avant ────
    # Notés à part par _emit (_REFUS_DU_SCAN), ils n'ont traversé ni quota ni
    # arbitrage ; ils ne sont ni annoncés ni comptés dans le bilan du scan.
    if sb and _REFUS_DU_SCAN:
        try:
            a_mesurer = _refus_a_persister(
                _REFUS_DU_SCAN, signals, _actifs_des_matchs(sb, _REFUS_DU_SCAN, log))
            ecrits = sum(1 for s in a_mesurer if _save(sb, s))
            log.info("JUSTESSE | %d refus notés, %d gardés (zone, famille, plafond de %d), "
                     "%d écrits en fantômes", len(_REFUS_DU_SCAN), len(a_mesurer),
                     _REFUS_MAX_PAR_SCAN, ecrits)
        except Exception as e:                                    # noqa: BLE001
            log.warning("JUSTESSE | mesure abandonnée ce scan : %s", str(e)[:120])

    # ── C. Telegram — chaque pari recommandé, en simple (2026-09-03) ──
    # Tous les signaux sont déjà persistés ci-dessus pour le règlement et
    # l'apprentissage, quoi qu'il parte ici.

    # Task 7 — circuit breaker: a rolling drawdown blowup pauses emission
    # entirely until a human clears it (core.risk_manager.resume_emission).
    # Checked here, not upstream, so scanning/persisting/learning keep
    # running as normal — only the outward Telegram recommendation stops.
    if sb and _risk_manager.check_circuit_breaker(sb):
        log.critical("Circuit breaker active — system emission paused, manual resume required")
        _alert_once(sb, "alert_disjoncteur",
            f"🔴 PREDATOR : PAUSE AUTOMATIQUE — drawdown roulant > "
            f"{_risk_manager.DRAWDOWN_LIMIT_PCT*100:.0f}% sur les "
            f"{_risk_manager.DRAWDOWN_WINDOW_N} derniers paris réglés. "
            f"Plus aucun pari annoncé — reprise manuelle uniquement.")
    else:
        # Per-sport circuit breaker: a sport in its own genuine bad streak
        # (core.risk_manager.check_circuit_breaker_by_sport) stops
        # recommending on its own, without pausing every other sport — the
        # global check above can dilute/hide that. Signals still persist to
        # Supabase for settlement/learning either way (see comment above);
        # only the outward Telegram recommendation is filtered.
        emit_signals = recommandes
        if sb:
            paused_sports = {s for s in {sig.get("sport") for sig in recommandes}
                             if s and _risk_manager.check_circuit_breaker_by_sport(sb, s)}
            if paused_sports:
                emit_signals = [s for s in recommandes if s.get("sport") not in paused_sports]
                log.warning("Sport circuit breaker active for %s — excluded from Telegram",
                           ", ".join(sorted(paused_sports)))
                # Clé PAR ensemble de sports : un sport qui s'ajoute à la
                # pause repart tout de suite, le même ensemble une fois par
                # _ALERT_TTL_H (collant jusqu'à reprise manuelle).
                _alert_once(sb, "alert_disjoncteur_sport_" + "_".join(sorted(paused_sports)),
                    f"🟠 PREDATOR : PAUSE de {', '.join(sorted(paused_sports))} — drawdown "
                    f"roulant > {_risk_manager.DRAWDOWN_LIMIT_PCT*100:.0f}%. Autres sports "
                    f"non affectés — reprise manuelle uniquement.")
        # (La partition fantôme a eu lieu AVANT la persistance, section B :
        # `emit_signals` ne contient déjà que des recommandés.) Chaque pari
        # part en SIMPLE, une fois (dédup 24 h) — plus de combiné.
        already_announced = len(emit_signals)
        a_annoncer = _dedup_signals_for_telegram(sb, emit_signals)
        already_announced -= len(a_annoncer)
        if REPRICE and not a_annoncer:
            # Un tick REPRICE sans rien de NEUF se tait — sinon le mode
            # horaire enverrait ~23 « Aucun pari recommandé »/jour, ou
            # ré-annoncerait les mêmes paris à chaque tick.
            log.info("💹 REPRICE — rien de neuf à annoncer (%d déjà signalé(s), %d fantôme(s))",
                     already_announced, len(shadowed))
        else:
            # Un scan STANDARD envoie ses nouveaux paris, sinon le NOMBRE
            # d'encore jouables ; sans l'un ni l'autre il se tait
            # (_telegram_signals, décisions opérateur du 2026-10-29).
            deja = {(s.get("match"), s.get("market_key"), s.get("selection_name"))
                    for s in a_annoncer}
            if _telegram_signals(a_annoncer, now, len(matches), no_pin_count, shadowed,
                                 encore=_lire_encore_jouables(sb, now, deja)):
                _marquer_annonces(sb, a_annoncer)
            elif a_annoncer:
                log.warning("Telegram : %d pari(s) NON annoncé(s) (envoi refusé) — pas de "
                            "tampon, ils repartiront au prochain scan", len(a_annoncer))

    # Le résumé quotidien de la couche d'apprentissage ne part plus sur
    # Telegram (décision opérateur du 2026-10-29) : il reste dans
    # meta.learning_summary, que plus aucun message ni aucune page ne lit.

    elite = [s for s in signals if s["edge_pct"] >= ELITE_EDGE]
    log.info("Done. %d candidates | %d balanced | %d elite.",
             len(candidates), len(signals), len(elite))
    log.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    if sb:
        # Compte des RECOMMANDÉS : c'est ce que le dashboard affiche ; annoncer
        # « 12 signaux » pour 0 visible ferait chercher une panne d'affichage.
        _heartbeat(sb, now, len(matches), len(recommandes))

    # Pourquoi une capture de closing line a manqué — APRÈS le heartbeat et
    # la recommandation : de la MESURE ne passe jamais devant un pari, et
    # n'entre PAS dans le contrat de fin (un compteur en panne ne doit pas
    # rendre un run rouge, ni un compteur qui écrit rendre vert un run
    # stérile). Le rapport hebdo lit ces clés journalières.
    # Vidée aussi à CHAQUE sortie anticipée (capture_from_scan /
    # capture_from_exchange ont pu compter avant) ; idempotente, et ne lève
    # jamais (core.closing_line.persister_causes).
    total = _persister_causes_closing(sb, now)
    if total:
        log.info("CLOSING CAUSES (cumul du jour) | %s",
                 " ".join(f"{c}={n}" for c, n in sorted(total.items())))

    # CONTRAT DE FIN (B5). `saved_count` ne vaut 0 avec `signals` non vide que
    # si CHAQUE écriture a échoué — c'est l'incident du 2026-07-07, ~17 h de
    # « 0/N signals persisted » en vert, chaque écriture refusée une par une
    # par une RLS 42501. Le message d'erreur existait déjà ; c'est le code de
    # sortie qui manquait.
    _terminer_run(verdict_de_fin(signaux_emis=len(signals),
                                 signaux_persistes=saved_count),
                  contexte="scan")

    _echouer_si_recolte_partielle()

    if credentials_failed:
        # Telegram already sent above — now fail the job so GitHub Actions
        # shows red instead of a silent green run that persisted nothing.
        raise SystemExit(1)


_CLES_SOFT = ("odds_1xbet", "h2h_par_book", "totals_1xbet", "spreads_1xbet")


def _poser_identifiants_io(matches: list, log) -> None:
    """Scan complet : pose `_io_id` / `_io_sport` sur chaque match qui n'en a
    pas (venu d'OddsAPI), en le retrouvant dans le calendrier odds-api.io
    listé par CE scan (`evenement_io`). Le slate soft les emporte, et un tick
    REPRICE pourra relire le prix de ce match sans relire le calendrier.
    Introuvable ou ambigu → rien : ce match partira sans relecture."""
    poses = manquants = 0
    for m in matches:
        if m.get("_io_id") or not m.get("odds_1xbet"):
            continue
        trouve = _evenement_io(m)
        if trouve:
            m["_io_id"], m["_io_sport"] = trouve
            poses += 1
        else:
            manquants += 1
    if poses or manquants:
        log.info("RELECTURE | identifiant odds-api.io posé sur %d match(s) d'une autre source, "
                 "%d introuvable(s) ou ambigu(s) (ceux-là partiront sans relecture)",
                 poses, manquants)


_RELECTURE_META_KEY = "relecture_journal"


def _journaliser_relectures(sb, relectures: list, now, log) -> None:
    """Ajoute les relectures de ce tick à `meta.relecture_journal` (liste
    JSON, les RELECTURE_JOURNAL_MAX plus récentes) — ce que `ops.py
    relecture` rapproche ensuite de l'issue des paris. Une écriture qui
    échoue est loggée, jamais levée : le journal ne coûte pas un scan."""
    if not sb or not relectures:
        return
    try:
        ancien = json.loads(_meta_get(sb, _RELECTURE_META_KEY) or "[]")
        if not isinstance(ancien, list):
            ancien = []
    except Exception:                                             # noqa: BLE001
        ancien = []
    try:
        horodate = now.isoformat()
        suite = ancien + [{**r, "t": horodate} for r in relectures]
        _meta_stamp(sb, _RELECTURE_META_KEY, json.dumps(suite[-_RELECTURE_JOURNAL_MAX:],
                                                        ensure_ascii=False))
    except Exception as e:                                        # noqa: BLE001
        log.warning("RELECTURE | journal non écrit : %s", str(e)[:100])


def _relire_avant_envoi(signals: list, matches: list, actifs: list, log,
                        evaluer) -> tuple[list, list]:
    """Tick REPRICE : chaque pari NOUVEAU à recommander est rejoué sur le prix
    soft RELU chez odds-api.io — core.constants.RELECTURE_AVANT_ENVOI.

    Rend (signaux, journal). En MODE OBSERVATION (RELECTURE_APPLIQUEE False,
    l'état en service) les signaux rendus sont CEUX REÇUS, intacts : seul le
    journal dit ce que la relecture aurait fait. Ce qui suit décrit le mode
    appliqué.

    NOUVEAU = à recommander (aucune raison de fantôme) et pas déjà tenu par
    une ligne active recommandée du même (match, marché) : un pari annoncé ne
    se relit pas, un fantôme qu'on promeut si.
      · confirmé au prix relu → remplacé par le signal recalculé (prix relu) ;
      · refusé au prix relu (prix baissé, ligne retirée) → retiré, loggé ;
      · pas d'identifiant, pas de réponse, aucun prix soft relu → GARDÉ tel
        quel : une panne de relecture ne coûte jamais un pari.
    `evaluer(match, sortie)` rejoue les portes du scan (_evaluer_match). Les
    autres signaux passent inchangés, dans leur ordre."""
    tenus = {(a.get("match_id"), a.get("market_key")) for a in actifs
             if not a.get("shadow_reason")}
    nouveaux = [s for s in signals if _shadow_reason(s) is None
                and (s.get("match_id"), s.get("market_key")) not in tenus]
    if not nouveaux:
        return signals, []
    journal: list = []

    def _noter(s, issue, relu_sig=None):
        journal.append({"match_id": s.get("match_id"), "market_key": s.get("market_key"),
                        "selection": s.get("selection_name"), "match": s.get("match"),
                        "sport": s.get("sport"), "issue": issue,
                        "ancien": float(s.get("executable_odd") or 0.0),
                        "ev_avant": float(s.get("edge_pct") or 0.0),
                        "relu": float(relu_sig.get("executable_odd") or 0.0) if relu_sig else None,
                        "ev_relu": float(relu_sig.get("edge_pct") or 0.0) if relu_sig else None})
    par_id = {m.get("id"): m for m in matches}
    demande: dict[str, list] = {}
    for s in nouveaux:
        m = par_id.get(s.get("match_id")) or {}
        if m.get("_io_id") and m.get("_io_sport"):
            demande.setdefault(m["_io_sport"], []).append(m["_io_id"])
    frais = _io_relire(demande) if demande else {}

    sortie, confirmes, retires, non_relus = [], 0, 0, 0
    for s in signals:
        if not any(s is n for n in nouveaux):
            sortie.append(s)
            continue
        m = par_id.get(s.get("match_id")) or {}
        relu = frais.get(str(m.get("_io_id"))) if m.get("_io_id") else None
        if not relu or not any(relu.get(k) for k in _CLES_SOFT):
            non_relus += 1
            sortie.append(s)
            _noter(s, "non_relu")
            continue
        # TOUT le prix soft vient de la relecture — un marché que le book ne
        # cote plus ne doit pas survivre par le cache. `odds_1xbet` reste
        # présent, même vide : _process_h2h l'indexe.
        m2 = {k: v for k, v in m.items() if k not in _CLES_SOFT}
        m2.update({k: relu[k] for k in _CLES_SOFT if k in relu})
        m2.setdefault("odds_1xbet", {})
        essai: list = []
        try:
            evaluer(m2, essai)
        except Exception as e:                                    # noqa: BLE001
            log.warning("RELECTURE | %s — évaluation du prix relu impossible (%s) : "
                        "pari gardé tel quel", s.get("match", "?"), str(e)[:80])
            non_relus += 1
            sortie.append(s)
            _noter(s, "non_relu")
            continue
        memes = [e for e in essai if e.get("market_key") == s.get("market_key")
                 and e.get("selection_name") == s.get("selection_name")]
        ancien = float(s.get("executable_odd") or 0.0)
        if memes:
            confirmes += 1
            sortie.append(memes[0])
            _noter(s, "confirme", memes[0])
            log.info("RELU    | %s | %s — prix %.2f → %.2f, EV %+.2f%% → %+.2f%% : confirmé",
                     s.get("match", "?"), s.get("market", "?"), ancien,
                     float(memes[0].get("executable_odd") or 0.0),
                     float(s.get("edge_pct") or 0.0), float(memes[0].get("edge_pct") or 0.0))
        else:
            retires += 1
            _noter(s, "retire")
            log.info("RELU    | %s | %s — prix en cache %.2f, plus de pari au prix relu : %s",
                     s.get("match", "?"), s.get("market", "?"), ancien,
                     "NON ENVOYÉ" if _RELECTURE_APPLIQUEE
                     else "aurait été retiré (observation : envoyé comme avant)")
    log.info("RELECTURE | %d pari(s) nouveau(x) : %d confirmé(s) au prix relu, %d retiré(s), "
             "%d parti(s) sans relecture%s", len(nouveaux), confirmes, retires, non_relus,
             "" if _RELECTURE_APPLIQUEE else " — MODE OBSERVATION, rien n'est changé à l'envoi")
    return (sortie if _RELECTURE_APPLIQUEE else signals), journal


def _evaluer_match(m: dict, candidates: list, sb, now, log,
                   dyn_thresholds: dict, dyn_segment_thresholds: dict) -> None:
    """Évalue les trois marchés d'UN match et ajoute ses candidats à
    `candidates`. Corps de la boucle de `run()`, sorti tel quel le 2026-12-01
    pour que la relecture du prix avant envoi (_relire_avant_envoi) rejoue
    EXACTEMENT les mêmes portes sur le prix relu — aucune n'est recopiée."""
    # Contre-expertise d'exchange (A5) : deux avis sharp indépendants
    # en désaccord ne peuvent pas être tous les deux à jour. Le refus
    # porte sur le MATCH ENTIER, pas sur un marché : c'est le prix de
    # référence qui est suspect, donc h2h, totals et spreads le sont
    # tous les trois. Filtrer ici plutôt que dans chaque _process_*
    # garantit qu'aucun marché futur ne puisse s'y soustraire.
    conflit = m.get("_sharp_conflict")
    if conflit:
        log.info("SKIP    | %s — conflit sharp %.2f pts > %.2f, aucun "
                 "marché évalué", m.get("match", "?"),
                 conflit["pts"], conflit["limite"])
        return

    name     = m["match"]
    sport    = m.get("sport", "soccer")
    league   = m.get("league", "")
    home     = m.get("home", "")
    away     = m.get("away", "")
    emoji    = SPORT_EMOJI.get(sport, "🎯")

    # ── H2H market ───────────────────────────────────────
    _process_h2h(m, name, sport, league, home, away, emoji,
                 candidates, sb, now, log,
                 min_edge=_segment_min_edge(dyn_thresholds, dyn_segment_thresholds, sport, "h2h"))

    # ── Totals market (Over/Under) ────────────────────────
    if "totals_1xbet" in m and "totals_pinnacle" in m:
        _process_totals(m, name, sport, league, emoji,
                        candidates, sb, now, log,
                        min_edge=_segment_min_edge(dyn_thresholds, dyn_segment_thresholds, sport, "totals"))

    # ── Spreads market (Handicap) ─────────────────────────
    if "spreads_1xbet" in m and "spreads_pinnacle" in m:
        _process_spreads(m, name, sport, league, home, away, emoji,
                         candidates, sb, now, log,
                         min_edge=_segment_min_edge(dyn_thresholds, dyn_segment_thresholds, sport, "spreads"))


def _echouer_si_recolte_partielle() -> None:
    """Récolte partielle : un sport a levé dans fetch_matches, les autres ont
    été traités. Le run sort en ÉCHEC — motif consigné par _consigner_plantage
    (meta.scan_crash) : isoler un sport ne doit jamais rendre sa panne muette.
    Appelée à CHAQUE sortie d'un scan standard, anticipées comprises (un sport
    en panne peut justement laisser zéro match)."""
    if not REPRICE and echecs_recolte():
        raise RuntimeError("récolte partielle — " + " | ".join(echecs_recolte()))


# ── Motif d'un run tombé, lisible HORS des logs (2026-10-10) ───────────
# Trois scans standard de suite (09/10 23:04, 10/10 06:10 et 09:10) sont
# sortis en code 1 : crédits payés, rien d'écrit, et pour toute trace
# « Process completed with exit code 1 ». Les logs Actions exigent un jeton
# que la session de diagnostic n'avait pas ; `meta`, elle, se lit toujours.
CRASH_META_KEY = "scan_crash"
_CRASH_MAX = 3000          # la FIN de la trace : c'est là qu'est la ligne fautive


# `meta` se lit avec la clé anon : une trace n'y entre que CAVIARDÉE. Un
# message `requests` cite l'URL complète — `apiKey=` d'OddsAPI, jeton du bot
# dans le chemin Telegram. Paramètres sensibles, jeton de bot, en-têtes
# d'autorisation, JWT, puis toute chaîne de requête restante.
_SECRETS_TRACE = (
    (re.compile(r"(?i)\b(api_?key|apikey|access_?token|token|key|secret|password|passwd|authorization)"
                r"(['\"]?\s*[=:]\s*['\"]?)(?:bearer\s+)?[^\s&'\",)}]+"), r"\1\2***"),
    (re.compile(r"(?i)/bot\d+:[\w-]+"), "/bot***"),
    (re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+"), "Bearer ***"),
    (re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+"), "***"),
    (re.compile(r"(https?://[^\s?'\"]+)\?[^\s'\"]*"), r"\1?***"),
)


def _caviarder(texte: str) -> str:
    """Retire d'une trace tout ce qui ressemble à un secret. Pur."""
    for motif, remplacement in _SECRETS_TRACE:
        texte = motif.sub(remplacement, texte)
    return texte


def _motif_de_sortie(exc: BaseException) -> str | None:
    """Ce qu'il faut consigner pour cette sortie, None si elle est normale
    (retour simple ou SystemExit(0)). Pur."""
    if isinstance(exc, SystemExit) and exc.code in (0, None):
        return None
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return (f"{datetime.now(timezone.utc).isoformat()} | {_mode_courant()} | "
            f"{_caviarder(trace)[-_CRASH_MAX:]}")


def _consigner_plantage(exc: BaseException) -> None:
    """Écrit le motif dans meta.scan_crash. Ne lève jamais : consigner une
    panne ne doit pas en masquer la cause, qui est relancée par l'appelant."""
    try:
        motif = _motif_de_sortie(exc)
        if motif:
            _meta_stamp(get_db(write=True), CRASH_META_KEY, motif)
    except BaseException as e:                                    # noqa: BLE001
        log.warning("scan_crash non consigné : %s", e)


if __name__ == "__main__":
    try:
        run()
    except BaseException as _exc:   # SystemExit du contrat de fin et EngineTimeout compris
        _consigner_plantage(_exc)
        raise
