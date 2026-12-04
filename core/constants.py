"""
core/constants.py — PAIM v9.5 — Single Source of Truth
All thresholds, risk classification, and Kelly calculation used by engine,
rapport, dashboard, and audit must import from here — never redefined inline.
"""

# ELITE_EDGE / SOCCER_ELITE_EDGE / BASKETBALL_ELITE_EDGE are display-tier
# boundaries (risk_flag() below: LOW_VALUE/VALUE/HIGH_VALUE for the
# dashboard), not a send/no-send gate — left as fixed, sport-calibrated
# values.
ELITE_EDGE             = 2.5    # % — VALUE / HIGH_VALUE boundary (défaut)
SOCCER_ELITE_EDGE      = 1.5    # % — Soccer AH0 : marché serré, VALUE dès 1.5%
BASKETBALL_ELITE_EDGE  = 2.0    # % — NBA Finales : VALUE dès 2.0% (edges typiques 1.5–2.5%)
AH0_VALUE_THRESHOLD  = 1.5    # Soccer DNB : favori à 1.5+ = valeur intrinsèque
PURGE_EDGE_FLOOR     = 0.5    # % — floor purge : ne jamais supprimer au-dessus de ça
# `MIN_STAKE`, `BANKROLL_REF` et `kelly_stake()` ont ete RETIRES le
# 2026-09-09 (decision operateur : « ne plus proposer de mise »). Le
# dashboard n'affiche plus aucun montant ni pourcentage de mise. La
# fraction de Kelly reste CALCULEE (`core.tax_engine.optimal_stake_fraction`,
# colonne `signals.kelly_pct`) : elle refuse un signal qu'on ne miserait
# pas, et pondere le ROI du ledger (`roi_net_of_tax`). Elle n'est plus montree.
MAX_EDGE     = 15.0   # % — hard cap; above = data mapping error, reject

# Plancher d'EV en DUR sous lequel rien ne sort, quoi que disent les seuils
# appris (core/learning_layer.py) : filet contre un nouveau glissement vers le
# bruit. Justification (2026-08-22) : pente de recalibration 0,12 et CLV nul
# sur le ledger réglé — l'edge estimé porte une erreur de modèle de l'ordre du
# pourcent, un plancher sous 1,5 % revient à parier l'erreur de mesure.
EV_EDGE_FLOOR = 1.5   # % EV

# ── Refus de JUSTESSE, mesurés en fantômes (2026-12-01, instruction opérateur) ──
# Le moteur gagne plus qu'il n'annonce : 599 gagnés pour 564,5 annoncés sur
# 959 recommandés de la zone jouable (z +2,23, lecture `ops.py marche` du
# 2026-12-01). Est-il trop sévère ? Rien ne permettait de le dire : un pari
# refusé juste sous la barre partait en `DISCARD`, sans trace. Deux refus
# sont désormais GARDÉS, en fantômes jamais envoyés :
#   · `sous_seuil` — EV médian à moins de REFUS_MARGE_PTS sous le seuil
#     d'émission (plancher EV_EDGE_FLOOR compris) : football 0,5 à 1,5 % ;
#   · `pire_cas`   — EV médian AU-DESSUS du seuil, mais EV ≤ 0 sous le dévig
#     le plus défavorable (la porte « edge non robuste au choix de devig »).
# Le pari passe TOUTES les autres portes (plafonds, cote, Kelly, périmètre).
# Garanties, gardées par tests/test_refus_de_justesse.py :
#   · il ne traverse JAMAIS le circuit des vrais paris (liste à part) : ni
#     quota, ni choix du meilleur côté, ni ordre des books ne le voient ;
#   · il ne tient aucune famille contre un vrai pari, ne touche jamais une
#     ligne d'une autre nature, et devient recommandé si un scan le revoit
#     au-dessus de la barre (_RAISONS_PROMOUVABLES) ;
#   · la couche d'apprentissage l'ÉCARTE (learning_layer._dater_par_signal) :
#     il ne fait bouger aucun seuil, aucun plafond, aucun verdict ;
#   · il n'entre PAS au ledger (core.db.log_to_ledger) : ni disjoncteur, ni
#     rapport hebdo, ni /performance ne le voient ; il n'ouvre aucune
#     exemption de dépense (run_engine._sports_with_imminent_signals) ;
#   · scans standard seulement, zone jouable seulement, REFUS_MAX_PAR_SCAN
#     par scan (les plus proches de leur barre). 4 et non plus : une ligne de
#     mesure est une ligne ACTIVE de `signals` — elle se règle, et la capture
#     de clôture lit 100 lignes actives par fenêtre de 4 h (maximum observé
#     du 20 au 30/11 : 23). À 4 par scan, 32 par jour au plus.
# Lecture : `python scripts/ops.py justesse [jours]`. CRITÈRE fixé d'avance,
# par raison : à 150 réglés (ou au 2027-01-31), z ≥ 0 contre l'annoncé ET
# unités > 0 → proposer à l'opérateur d'abaisser la barre correspondante ;
# z < −1 → la barre est juste, retirer la mesure. Aucun changement de seuil
# n'est automatique (règle 10). Retrait : REFUS_DE_JUSTESSE = False.
REFUS_DE_JUSTESSE = True
REFUS_MARGE_PTS = 1.0          # points d'EV sous le seuil encore mesurés
REFUS_MAX_PAR_SCAN = 4
RAISON_SOUS_SEUIL = "sous_seuil"
RAISON_PIRE_CAS = "pire_cas"
RAISONS_REFUS_DE_JUSTESSE = (RAISON_SOUS_SEUIL, RAISON_PIRE_CAS)

SUSPECT_EDGE = 10.0   # % — safety trigger: major sport edge above this = SUSPECT_DATA (cap totals=15%)

# ── Cadence de l'audit ────────────────────────────────────────────────
# Heures entre deux runs de `audit.yml` (cron `45 */3`). Ce nombre est
# MULTIPLICATEUR de tout ce qui se dépense « par audit » : le repli
# TheSportsDB d'un signal irrécupérable (fenêtre/cadence essais), le lot de
# relance des expirés (lot × 24/cadence relances par jour). Le 2026-09-05 la
# cadence est passée de 6 h à 3 h : `TSDB_RETRY_WINDOW_H` a suivi, le lot de
# relance non — 96 relances/jour pour un module dimensionné à 48, et
# TheSportsDB 150/150 à 14:41 le 06/09 (INCIDENTS.md). Ce qui dépend de la
# cadence se DÉRIVE d'ici ; le gardien tests/test_audit_cadence.py compare
# cette valeur au cron réel.
AUDIT_INTERVAL_H = 3

# ── Taxe ──────────────────────────────────────────────────────────────
# REMIS À 0.0 LE 2026-09-01 — décision opérateur, réitérée (première
# instruction le 2026-07-08 : « les 20 %, on s'en soucie plus »).
#
# Le 2026-08-27 une session avait remis 0.20 CONTRE cette instruction. Combiné
# au refus en dur de `_emit` (run_engine.py, 2026-08-22 : tout signal dont
# tax_engine.optimal_stake_fraction rend une mise Kelly nulle est écarté), la
# taxe dans le b de Kelly fermait l'émission : à proba 0,60 il fallait +10 %
# d'EV brut (= le plafond SUSPECT_EDGE), à 0,70 → +7,6 %, à 0,80 → +5 %,
# alors que les edges sharp-vs-soft réels font 1,5-4 %. Résultat : « Aucun
# pari de valeur · 17-50 matchs analysés » sur tous les scans du 2026-09-01.
# Vérifiable : optimal_stake_fraction(0.62, 1.68, tax_rate=0.20,
# kelly_multiplier=0.12) → 0.0 ; à tax_rate=0.0 → ~0.0073. La période à
# TAX_RATE = 0.0 (juillet-août) tournait à 61 % de réussite.
#
# TAX_RATE est une DÉCISION OPÉRATEUR : une session ne la change pas, même
# « pour le réel » (INCIDENTS.md, entrée du 2026-09-01). Le modèle reste
# intact : retenue sur le GAIN NET d'un pari GAGNANT uniquement (`net_b`
# ci-dessous, à taux passé explicitement). Un pari perdant n'est pas taxé,
# un remboursement non plus. Voir la docstring de core/tax_engine.py.
TAX_RATE = 0.0   # part retenue sur le gain net d'un pari gagnant — décision opérateur


def net_b(odds: float, tax_rate: float = TAX_RATE) -> float:
    """
    Gain net par unité misée sur un pari gagnant, après taxe — le « b » de
    Kelly, fiscalisé : `(cote − 1) · (1 − taux)`.

    POINT UNIQUE DU MODÈLE DE TAXE. Il vit ici, à côté du taux lui-même, et
    non dans `core/tax_engine.py`, pour deux raisons :
      · `core/constants.py` ne dépend de RIEN, donc `learning_layer`,
        `risk_manager` et le dashboard peuvent fiscaliser leurs calculs sans
        importer `tax_engine`, qui traîne tout l'appareil des combinés.
        (La raison d'origine — « sans tirer scipy dans le bundle Vercel » —
        a disparu avec la dépendance elle-même, retirée en D1 le
        2026-08-27 ; la séparation, elle, reste bonne) ;
      · un modèle de taxe recopié à trois endroits finit par diverger — c'est
        exactement ce qui s'était produit (ROI brut dans `learning_layer` et
        `calibration_report`, ROI net dans `weekly_report`).
    Si le bookmaker taxait le payout brut ou la mise à la pose, cette
    fonction est la SEULE à changer : tout le reste s'en compose.
    """
    return (odds - 1) * (1 - tax_rate)


def roi_net_of_tax(rows: list[dict], tax_rate: float = TAX_RATE) -> float | None:
    """
    ROI pondéré Kelly et NET DE TAXE sur des lignes d'`ai_learning_ledger`.

        ROI = Σ mise·net_b(cote)  si WIN, −mise sinon   /   Σ mise

    `kelly_pct` tient lieu de mise : c'est un pourcentage du MÊME bankroll de
    référence pour toutes les lignes, donc il se simplifie correctement dans
    le rapport sans qu'on ait besoin du montant en euros.

    Seules les lignes DÉCISIVES (WIN/LOSS) portant une mise ET une cote
    comptent. PUSH/expired/closed ne portent aucun résultat ; une ligne sans
    `kelly_pct` (avant migration) est écartée du ROI plutôt que de recevoir
    une mise inventée. Rend None quand rien n'est mesurable — jamais 0.0, qui
    se lirait comme « à l'équilibre ».

    Formule unique du dépôt : `learning_layer`, `weekly_report` et
    `calibration_report` en portaient chacun une copie, dont deux OUBLIAIENT
    la taxe. Gardé par `tests/test_taxe_reelle.py`.
    """
    staked = [r for r in rows
              if r.get("outcome") in ("WIN", "LOSS") and r.get("kelly_pct") and r.get("odds")]
    if not staked:
        return None
    numer = sum(r["kelly_pct"] * net_b(r["odds"], tax_rate) if r["outcome"] == "WIN"
                else -r["kelly_pct"] for r in staked)
    denom = sum(r["kelly_pct"] for r in staked)
    return numer / denom if denom else None

# The tax gate lives exclusively in core.tax_engine.suggest_system() /
# is_combo_tax_viable() now, evaluated on the real assembled combo — NOT
# here, and not per-individual-signal in core/paim_engine.py's
# compute_alpha(). An earlier version of this file had a
# min_edge_for_k(k=1, ...) gate applied per-signal; confirmed live on
# 2026-07-08 that gating at k=1 (the single most demanding floor — see
# core.tax_engine.min_edge_required: per-leg requirement shrinks as
# system size k grows) discarded every real candidate before
# suggest_system() ever got the chance to combine them into a viable
# system (22/22 discarded in one scan, including an 11.35% edge).
# Removed rather than left as dead-but-harmless code — see git history
# around that date if this needs revisiting.

# ── Retry & Rate Limiting (Centralized) ──────────────────────────────
# (Supprimés le 2026-08-22, plus une seule référence dans le dépôt :
#  DELAY_XBET_MIN/MAX — le LineFeed 1XBet est injoignable depuis les runners
#  et core/harvester.py ne cadence plus rien ; DELAY_GEMINI_RATE — Gemini
#  n'est plus appelé en direct, il passe par core/ai_router.py qui porte son
#  propre rpm. Une constante morte se fait recopier de bonne foi.)
DELAY_DB_RETRY       = 1.0      # Seconds — Supabase transient error retry
MAX_DB_RETRIES       = 3        # Attempts — max retries before giving up

# ── Budget de temps du moteur, PAR MODE DE SCAN (D3, 2026-08-27) ──────
# Une valeur unique de 540 s servait les cinq modes. Elle était à la fois
# trop courte et trop longue, et les deux se mesurent :
#
#   mode        durée observée du job    verdict
#   golden      médiane 58 s, max 454 s  540 s = 9× la médiane
#   standard    médiane 389 s, max 591 s frôle le plafond
#   deep        2 runs, 569 s tous deux  1 échec sur 2
#   guerrilla   médiane 418 s, max 571 s 1 échec sur 7
#   reprice     12-15 s (étape)          sans commune mesure
#
# L'échec du run Guerrilla 32990495899 est nommé dans son log :
# « TIMEOUT: Engine exceeded 540 seconds ». Ce n'était pas un moteur pendu,
# c'était un moteur au travail, coupé net. Et il est coupé AVANT la
# persistance — celle-ci est la section B, en toute fin de `run()` — donc un
# dépassement ne perd pas la fin du scan : il perd TOUT le scan. Ce run-là a
# rendu zéro signal là où des clés MORTES en émettaient douze.
#
# À l'autre bout, un budget trop généreux n'est pas gratuit non plus : les
# scans et l'audit sont sérialisés sur le verrou `predator-signals-write`
# (cancel-in-progress: false), donc un tick golden pendu neuf minutes fait
# attendre tout ce qui suit. C'est ce qui interdit de simplement tout mettre
# à la valeur du mode le plus lent.
#
# ⚠️ Ces bornes sont des GARDE-FOUS, pas des durées attendues. La marge est
# large, bornée par le `timeout-minutes` du job (30 min) auquel il faut
# laisser de quoi faire la passe closing line.
#
# golden, deep et guerrilla ont été SUPPRIMÉS le 2026-09-03 (deux modes,
# décision opérateur — INCIDENTS.md « Cinq modes de scan, deux qui servent ») ;
# leurs lignes du tableau restent comme mesure historique. La table doit
# rester EXACTEMENT l'ensemble de scripts/ci_scan_mode.MODES
# (tests/test_timeout_par_mode.py).
SCAN_TIMEOUTS = {
    "reprice":    300,   # aucune source payante, 12-15 s mesurés
    "standard":   900,   # scan complet, médiane 389 s, max 591 s
}
# Repli pour un mode inconnu, et valeur historique. Volontairement le budget
# `standard` : un mode non répertorié n'a aucune raison d'être plus généreux
# que le cas ordinaire.
GLOBAL_TIMEOUT = SCAN_TIMEOUTS["standard"]
DEBUG_MODE           = False    # Will be set from env var PREDATOR_DEBUG

# ── Round-line push penalty (totals on integer lines e.g. 9.0, 8.0) ────
# P(push) on MLB integer totals historically ~8–12% (score lands exactly on line).
# Reduces effective sharp_prob: p_adj = p_win / (1 - p_push)
# Half-lines (.5) have P(push)=0 — no adjustment needed.
PUSH_PROB_ROUND_LINE = 0.10    # 10% — conservative MLB/baseball estimate

# ── MLB Totals lineup confirmation window ─────────────────────────────
# Starting pitchers are officially confirmed ~1h before first pitch.
# Signals generated more than MLB_LINEUP_WINDOW_H hours before game time
# are based on a total line that doesn't yet reflect the actual starter.
# ERA, recent form, and matchup are not priced in until lineup is locked.
MLB_LINEUP_WINDOW_H  = 6       # Hours — discard MLB totals signals beyond this

# ── Contre-expertise d'exchange (2026-08-27) ──────────────────────────
# Matchbook cessait d'être consulté dès qu'un prix Pinnacle existait
# (`run_engine._enrich_from_exchange` faisait `continue`). Or api-sports sert
# Pinnacle sur 100 % de ses matchs foot : l'exchange était donc écarté
# PRÉCISÉMENT sur les matchs qui portent les signaux. Câblé en bouche-trou, il
# ne pouvait pas jouer le rôle qui compte — détecter un Pinnacle PÉRIMÉ, qui
# est la fabrique à faux edge.
#
# Deux avis sharp INDÉPENDANTS qui divergent de plus de ce nombre de POINTS de
# probabilité ne peuvent pas être tous les deux à jour. On refuse alors le
# signal plutôt que de choisir : le désaccord est en soi l'information.
#
# LA VALEUR EST PROVISOIRE, et il faut le savoir avant de s'y fier. Mesurée le
# 2026-08-27 sur les seules paires Pinnacle × Matchbook appariables du jour :
#   n = 5 | médiane 0,23 pt | p90 0,87 pt | max 0,87 pt
# Cinq paires, TOUTES sur des marchés liquides (Barcelona, Celta Vigo,
# Estudiantes…). La divergence sur les marchés ILLIQUIDES — OBOS-ligaen,
# Argentine B, c'est-à-dire l'essentiel du slate réel — n'est PAS mesurée : le
# prix milieu d'un carnet creux s'écarte mécaniquement plus, sans qu'aucun des
# deux books ne soit périmé. 2,0 points laisse donc de la marge à cette
# illiquidité tout en restant à plus du double du bruit observé.
#
# C'est pourquoi `_enrich_from_exchange` logge CHAQUE comparaison, pas
# seulement les refus : c'est ce journal qui donnera à A6 la distribution
# réelle, celle qu'aucune mesure ponctuelle ne pouvait fournir.
#
# ⚠️ Ce garde recoupe `paim_engine._DIVERGENCE_CV_LIMIT` (1,2 % de CV), qui
# rejetterait les mêmes carnets sous l'étiquette VOLATILE — soit ~0,7 à 1,2
# point de probabilité selon le prix. Les deux mesurent la même chose dans
# deux unités. Celui-ci s'applique en AMONT et nomme la vraie cause ; A6
# devrait les unifier plutôt que de les laisser cohabiter.
EXCHANGE_DIVERGENCE_PTS = 2.0   # points de probabilité

# ── Closing-line capture ──────────────────────────────────────────────
# Shared by core/closing_line.py (free capture from the OddsAPI scan feed,
# every market) and core/audit_engine.py (web-search oracle fallback, h2h
# only). Lived in audit_engine until 2026-08-01; moved here when a second
# module started depending on the same window.
#
# WINDOW SIZING — measured, not guessed. The closing-line workflow asks for
# one run per hour; GitHub Actions actually delivers 0.48/h (100 runs over
# 206h, measured 2026-08-01), with a MEDIAN gap between executions of
# 116 min and a worst observed gap of 254. The original 5-minute window was
# anchored on the execution instant, so it covered ~4% of the timeline at
# effectively random minutes: across 203 ledger rows it captured a closing
# price exactly zero times, while the job still exited green every run.
#
# So the window can never be sized to a cadence this scheduler does not
# honour. Instead capture is REFRESHED: every run re-prices any signal still
# ahead of kickoff, so whichever run happens to be the last one before
# kickoff leaves behind the closest available price. Correctness no longer
# depends on the scheduler firing at a particular minute — only on it firing
# at all. CLOSING_LINE_REFRESH_MIN bounds the oracle cost of that refresh.
CLOSING_LINE_WINDOW_MIN  = 240  # capture starts this many minutes before kickoff
# Âge maximal d'une cote soft pour prétendre être jouable (heures). Le scan
# REPRICE s'en sert comme TTL de son slate (run_engine._TTL_SOFT_SLATE,
# surchargeable par CACHE_SOFT_SLATE_TTL_H) et le dashboard marque une ligne
# dont le prix est plus vieux que ça — même chiffre, une seule source.
SOFT_SLATE_TTL_H = 4.0
# ── Relecture du prix avant envoi (2026-12-01, instruction opérateur) ──────
# Deux paris envoyés sur trois NAISSENT dans un tick REPRICE : 397 sur 603
# (matchs du 24/10 au 30/11), sur un prix soft relu jusqu'à SOFT_SLATE_TTL_H
# plus tôt. Rien ne vérifiait que ce prix existait encore à l'envoi. Mesuré
# sur la même période : quand le prix 1xbet a baissé après la première vue
# (100 paris), le pari gagne 69 % contre 60,8 % à prix inchangé (485) ;
# hors football, les paris nés en REPRICE font 34-32 contre 24-13 pour ceux
# nés d'un scan complet. Désormais un pari NOUVEAU d'un tick REPRICE est
# rejoué sur le prix soft RELU chez odds-api.io (`odds/multi` par
# identifiant) : confirmé, il part au prix relu ; refusé au prix relu, il ne
# part pas. Sans identifiant odds-api.io, sans budget ou sur panne, il part
# comme avant (jamais de pari perdu sur une panne de relecture) — et le log
# RELECTURE compte les trois cas.
# BUDGET : 1 requête par 10 matchs relus, + 1 lecture des books du compte
# par tick ; plafond ODDS_API_IO_RELECTURE_BUDGET (16/j) pris sur les 400 du
# plan gratuit, et aucune relecture quand il en reste moins de 80 — les
# scans passent avant, jours de pointe compris.
# REVUE le 2026-12-22 : part des paris REPRICE relus, part retirée, requêtes
# dépensées ; sous 50 % de relus, revoir le dessin.
# Retrait : RELECTURE_AVANT_ENVOI = False.
RELECTURE_AVANT_ENVOI = True
# ⚠️ MODE OBSERVATION (décision opérateur du 2026-12-01 : « fais-le en mode
# observation », « je ne veux aucune perturbation de mon état actuel »).
# La relecture a d'abord été écrite comme un FILTRE ; or les paris qu'elle
# retirerait sont ceux dont le book a baissé le prix, et ce sont les
# meilleurs (69 % de réussite sur 100, ci-dessus). Tant que
# RELECTURE_APPLIQUEE est False, le moteur relit, NOTE ce qu'il aurait fait
# (`meta.relecture_journal`, lu par `ops.py relecture`) et envoie EXACTEMENT
# comme avant : ni pari retiré, ni prix remplacé. Passer à True est une
# modification d'émission : instruction opérateur, sur la lecture du
# journal — à 100 paris relus ou au 2026-12-22, comparer les « confirmés »
# aux « auraient été retirés » (réussite, unités au prix relu).
RELECTURE_APPLIQUEE = False
RELECTURE_JOURNAL_MAX = 600        # entrées gardées dans meta.relecture_journal
CLOSING_LINE_TIGHTEN_MIN = 90   # only inside this do we re-price; further out one price is enough
CLOSING_LINE_REFRESH_MIN = 20   # and even then, not more often than this
CLOSING_LINE_BUDGET      = 30   # Max oracle (web search) calls per closing-line run

# Columns both capture paths write. Passed as `optional_cols` on every write
# so a project that has not yet applied sql/migrate_v9_6_closing_line.sql,
# v9_11 (closing_captured_at) or v9_12 (closing_source) degrades to writing
# the columns it does have instead of losing the whole update.
CLOSING_LINE_COLS = frozenset({"closing_pinnacle_price", "clv_pct_real",
                               "closing_captured_at", "closing_source"})
# Values of signals.closing_source — which feed produced the stored price.
CLOSING_SRC_ODDSAPI  = "oddsapi"    # exact, per-market, from the scan feed
CLOSING_SRC_ORACLE   = "oracle"     # web-search estimate, h2h/DNB favourite only
# Ajouté le 2026-08-26. OddsAPI étant obsolète, la voie `oddsapi` est morte et
# seul l'oracle restait — h2h favori, sur le budget Groq des scans. Les prix
# sharp Matchbook sont déjà chargés à chaque scan (fetch_matchbook_prices) et
# n'étaient utilisés que pour l'edge : les lire aussi pour la clôture donne un
# prix EXACT, gratuit et horaire. `signals.closing_source` est un `text` sans
# contrainte (sql/migrate_v9_12_closing_source.sql) : aucune migration.
CLOSING_SRC_EXCHANGE = "exchange"   # prix d'exchange réel (Matchbook/Betfair), h2h

# Fractional Kelly par sport — uniquement les 6 sport-types actifs sélectionnés
# (à ne pas confondre avec les 19 SPORT_KEYS d'odds_api.py, plus fins : plusieurs
# ligues/compétitions collapsent vers le même sport-type ici)
# Principe : sharper market = fraction plus haute = mise plus agressive
# Sports exclus (cricket, darts, boxing, tennis, etc.) → retirés pour réduire bruit
#
# TEMPORARILY REDUCED to the 0.10-0.15 band (Task 10, PAIM v9.5) — was
# 0.20-0.30. Tasks 1 (real outcome-based learning), 3 (real closing-line
# CLV) and 4 (Wilson-CI-gated thresholds, _MIN_SAMPLES=30) only just
# started producing trustworthy signal on this run; until each segment
# has >=30 real settled signals validating a genuine post-tax edge
# (core/learning_layer.py's Wilson-CI gate is the actual check — see
# _sport_stats), staking at the old, more aggressive fractions would size
# real money on a still-unvalidated edge. Relative ordering (sharper
# market = higher fraction) is preserved, just compressed into the
# smaller band. Restore the original values once validated.
#
# CRITÈRE DE RESTAURATION (Phase 4 du recentrage, 2026-08-22) — chiffré et
# loggé dans meta `sport_verdict_<sport>` par core/learning_layer.sport_verdict :
# ≥ 30 signaux réglés (zone jouable) ET borne basse de Wilson > rentabilité
# post-taxe → « promotion_eligible » : la fraction peut être remontée
# PROGRESSIVEMENT (un cran par cycle hebdo) vers sa valeur d'origine
# (0.20-0.30 selon le sport). ≥ 30 réglés et edge non démontré → « retrait
# proposé » au rapport hebdo. Les deux sont des DÉCISIONS OPÉRATEUR : ce
# dict ne bouge jamais tout seul.
#
# DÉCISION OPÉRATEUR 2026-09-09 — « bankroll trop timide, mal calibrée à
# 0,3 % » : toutes les fractions sont DOUBLÉES (plafond 0.30, la valeur
# d'origine), l'ordre relatif entre sports est conservé. Base = quart de
# Kelly (0.24-0.25) pour les sports majeurs, contre un dixième avant : à
# edge +3 % sur cote 1.97, la mise passe de 0,3 % à 0,7 % de bankroll
# (300 F → 720 F sur 100 000 F). Mesuré le jour même sur /performance :
# aucun sport n'atteignait le critère de promotion (borne basse de Wilson
# sous le point mort partout) — la décision est celle de l'opérateur, pas
# celle du critère, et elle est consignée (INCIDENTS.md).
KELLY_FRACTION = {
    # NBA — 0.30 jusqu'au 2026-10-23 (« confiance max », une intuition) :
    # c'était la plus grosse mise du pipeline pour le sport qui perdait le
    # plus (zone 2-24h 12-22, −10,2 u, sharp_prob à z −2,35). Mise probatoire
    # au niveau des sports non validés ; restauration quand sport_verdict
    # rend `promotion_eligible` (≥ 30 réglés, Wilson bas > point mort).
    "basketball":  0.20,
    "hockey":      0.26,   # NHL — sharp, liquid, peu de bruit
    "soccer":      0.24,   # FIFA WC + Copa Lib + MLS + Brasileirão — relevé légèrement
    "baseball":    0.24,   # MLB + KBO + NPB — volume élevé + lag timezone documenté
    "rugbyleague": 0.20,   # NRL — Pinnacle très sharp, marché australien fiable
    "aussierules": 0.20,   # AFL — Pinnacle + Betfair très actifs
    # ── Sports de combat — flux OddsAPI réel depuis le 2026-08-22 ──────
    # Jusque-là le MMA était à 0.08 parce que son prix de référence venait
    # d'une recherche web (fetch_mma_events) et qu'une cote lue sur le web
    # vaut moins qu'une cote de book sharp. Il passe à 0.10 : le prix devient
    # un vrai Pinnacle (OddsAPI mma_mixed_martial_arts), mais reste SOUS les
    # sports majeurs tant que le ledger n'a pas validé l'edge par CLV réel —
    # le +37,5% de ROI historique tient sur 8 paris.
    "mma":         0.20,
    # Boxe : marché mince, jamais validé dans le ledger. À réévaluer après
    # 30 signaux réglés (critère de promotion de la Phase 4).
    "boxing":      0.16,
    # ── Phase 2 (2026-08-22) ───────────────────────────────────────────
    # NFL : sharpness niveau NBA (le marché le plus liquide des US) — un
    # cran sous la NBA le temps que le ledger confirme sur ce sport.
    "americanfootball":      0.28,
    # Euroleague : mécaniques basketball mais marché nettement moins sharp
    # que la NBA — ne PAS hériter de la NBA ; toujours SOUS elle. 0.24 →
    # 0.16 le 2026-10-23 avec la mise probatoire du basket (2-5 en zone).
    "euroleague_basketball": 0.16,
    # ── Phase 3 (2026-08-22) — NCAAF + tennis Grand Chelem ────────────
    # Deux sports choisis pour la même raison : le favori COURT y est la
    # norme, et c'est la seule tranche que le ledger valide (81 % sous 1,50).
    # Fraction basse identique pour les deux — « non validé au ledger » vaut
    # plus que toute intuition de sharpness ; à réévaluer après 30 réglés.
    "college_football": 0.20,   # NCAAF — lignes moins sharp que la NFL, ne PAS hériter de la NFL
    "tennis":           0.20,   # Slams + Masters 1000 seulement (clés dynamiques)
}

# Sports RETIRÉS le 2026-08-22 (mission « recentrage sports ») : prix de
# référence issu d'une recherche web IA, jamais d'un book sharp — du bruit.
# run_engine._emit refuse tout signal pour ces sports ; les lignes
# historiques de `signals`/`ai_learning_ledger` sont CONSERVÉES (zéro perte
# de données) et leur settlement continue normalement.
RETIRED_SPORTS = frozenset({"esports", "tabletennis", "volleyball", "handball"})


def risk_flag(edge_pct: float, elite: float = ELITE_EDGE) -> str:
    """Consistent risk label stored in DB and used by all consumers.
    `elite` lets callers pass a sport-specific boundary (SOCCER_ELITE_EDGE,
    BASKETBALL_ELITE_EDGE) — defaults to the generic ELITE_EDGE."""
    if edge_pct >= elite * 2:
        return "HIGH_VALUE"
    if edge_pct >= elite:
        return "VALUE"
    return "LOW_VALUE"


# ── Books d'EXÉCUTION (décision opérateur 2026-09-07, élargie le 2026-09-08) ──
# Le prix soft d'un signal est celui d'un book où l'opérateur POSE le pari,
# et de lui seul. Le 2026-09-07, « Al-Adalah +0.5 @ 1.85 » sortait d'un
# line shopping Bet365 + 1xbet (odds-api.io) : la ligne +0.5 n'existait
# pas chez 1xbet (que des quarts, +0.25 / +0.75), et la fiche affichait
# « 1XBET » en dur. Un prix qu'on ne peut pas prendre n'est pas un edge.
# Le 2026-09-08 l'opérateur a rouvert le second book (« Bet365 plus
# d'autres disponibles, plusieurs à la fois ») à la condition posée par
# l'incident : le book d'ORIGINE est STOCKÉ par ligne (`signals.soft_book`)
# et affiché sur la fiche, Telegram compris. Le line shopping entre ces
# books se fait À LIGNE ÉGALE (core/execution_books.py), et sur le 1X2 le
# bloc retenu appartient à UN seul book (les deux jambes du DNB).
#
# Ordre = priorité à prix égal. Ajouter un book = une entrée ici, et il faut
# qu'une source le serve (odds-api.io : 2 slots sur le plan gratuit ;
# titan007 : `SOFT_BOOKS` ; OddsAPI : `core.odds_api.ODDS_API_BOOK_KEYS`).
# Changer cette liste = instruction explicite dans la session (règle 11) ;
# `core.execution_books.est_book_execution` fait la comparaison de noms.
EXECUTION_BOOKS = ("1xbet", "bet365")
# Book de référence (premier de la liste) — pour les libellés qui n'ont pas
# de ligne sous la main. Un signal, lui, porte TOUJOURS son propre book.
EXECUTION_BOOK = EXECUTION_BOOKS[0]


# ── Correction domicile par sport (décision opérateur, 2026-11-02) ─────
#
# Décalage, en LOGIT, ajouté à la probabilité sharp de l'équipe à DOMICILE
# (retranché à l'extérieur) sur les marchés de CÔTÉ : handicap et vainqueur
# hors football. Les totaux n'ont pas de domicile : jamais corrigés.
#
# Euroleague 0.12 = +3,0 pts à 50 %. Mesuré sur 1 750 matchs 2021-26 (cote
# moyenne de clôture, jeu Kaggle archangel0x01 recoupé à 100 % avec l'API
# officielle) : le domicile gagne 63,1 % pour 59,7 % annoncés (z +3,15),
# 5 saisons pleines sur 5 ; proxy handicap 53,9 % de couverture (+0,9 pt
# d'écart). Ramené à +3 pts (sous les +3,4 / +3,9 mesurés) : un a priori
# « marché juste » doit tirer l'estimation vers zéro, et l'opérateur a choisi
# « environ +3 points ». 8 de nos 9 paris de côté Euroleague en octobre
# étaient côté extérieur (2-6). Détail : INCIDENTS.md « Le marché Euroleague
# sous-estime le domicile ».
#
# Ajouter un sport = une mesure multi-saisons publiée dans INCIDENTS.md ET
# une instruction opérateur. Revue : après 30 paris de côté Euroleague
# réglés sous correction, ou au 2027-02-01.
CORRECTION_DOMICILE_LOGIT = {
    "euroleague_basketball": 0.12,
}
# Émission à partir de laquelle `signals.sharp_prob` porte la correction. La
# dérive sharp (core.learning_layer._derive_valeurs) la RETIRE sur ces lignes :
# elle compare deux prix de MARCHÉ, pas notre modèle au marché.
CORRECTION_DOMICILE_DEPUIS = "2026-11-02T14:50:00+00:00"


# ── Correction favori par LIGUE de football (décision opérateur, 2026-12-01) ──
#
# Décalage, en LOGIT, ajouté à la probabilité sharp du FAVORI (retranché à
# l'outsider) sur le marché « nul remboursé » (1X2 dévigué en DNB, handicap
# 0). Clé = `core.source_adapter.league_key` du libellé, exact par contrat :
# une deuxième division ou une coupe du même pays n'est pas corrigée.
#
# Süper Lig turque 0.20 ≈ +4 points sur un favori à 69 %. Mesuré sur la
# clôture (football-data.co.uk), dévig d'ensemble du moteur, matchs décidés :
#   · Pinnacle 2021-22 → mi-2025-26 : le favori gagne 74,4 % pour 68,7 %
#     annoncés, δ = +0,30 ± 0,07 (z +4,35, n=1 162), 5 saisons sur 5
#     (+0,17, +0,23, +0,29, +0,56, +0,34) ;
#   · Betfair Exchange 2024-25 → 2026-27 : 77,8 % pour 71,0 %, δ = +0,39 ±
#     0,105 (z +3,73, n=564) ;
#   · sans Galatasaray ni Fenerbahçe : δ = +0,26 ± 0,07 (z +3,73, n=1 074) ;
#     favori à domicile +0,24, à l'extérieur +0,29 ; hors des quatre grands
#     +0,28. Ce n'est pas l'effet de deux clubs.
# Seul écart qui tient au nombre de tests de l'étude (368 tests, 32 ligues).
# Rejouable : `python scripts/etude_biais_cloture.py favori <dossier> T1
# Galatasaray,Fenerbahce` (après `telecharger <dossier>`).
# Ramené à 0,20, soit les deux tiers du mesuré et sous le plus faible des
# sous-groupes : un biais TROUVÉ parmi 368 tests est surestimé par
# construction, et la saison en cours ne dit encore rien (2026-27 hors
# Galatasaray/Fenerbahçe : δ +0,01 ± 0,25, n=78).
#
# PAS corrigé, et pourquoi : les handicaps à ligne non nulle (demi-lignes,
# δ = +0,09 ± 0,105 chez Pinnacle, 0,00 ± 0,145 chez Betfair — non démontré)
# et les totaux (Plus 2,5 : z −0,16). Premier League et Liga servent de
# témoins : +0,10 ± 0,065 et +0,19 ± 0,067 chez Pinnacle, −0,02 et +0,06 chez
# Betfair — rien qui tienne sur les deux références.
#
# La correction monte de 0 à δ entre 50 % et CORRECTION_FAVORI_PLEIN : un
# match à 50,1 / 49,9 n'a pas de favori, et une marche à 50 % ferait d'un
# bruit de dévig un pari.
#
# Ajouter une ligue = une mesure multi-saisons sur DEUX références, publiée
# dans INCIDENTS.md, ET une instruction opérateur. Revue : après 40 paris
# « nul remboursé » de Süper Lig réglés sous correction, ou au 2027-03-31 —
# z < −1 contre l'annoncé corrigé → proposer de la retirer.
CORRECTION_FAVORI_LOGIT = {
    "turkish_super": 0.20,
}
CORRECTION_FAVORI_PLEIN = 0.55
# Émission à partir de laquelle `signals.sharp_prob` porte cette correction ;
# la dérive sharp la RETIRE sur ces lignes (même raison que le domicile).
CORRECTION_FAVORI_DEPUIS = "2026-12-01T16:00:00+00:00"


# ── Wiz : un avis INDÉPENDANT sur chaque pari envoyé (2026-12-04) ─────────
# DÉCISION OPÉRATEUR du 2026-12-04 : « refais la page wiz améliorée » (la
# règle dure n°8 d'alors est levée par cette instruction), « gratuit », « il
# me donne seulement la couleur, mais il doit avoir lui-même les arguments »,
# couleur sur le dashboard seul (Telegram inchangé), des API qui rendent des
# données prêtes plutôt que des pages lues par une IA.
#
# CE QUE WIZ FAIT : pour chaque pari ENVOYÉ d'un sport de WIZ_SPORTS, il lit
# des faits sur le match (core/wiz_sources.py), en tire des arguments
# (core/wiz_engine.py) et écrit UNE couleur dans la table `wiz_avis`
# (run_wiz.py). Il n'écrit JAMAIS dans `signals` ni dans le ledger, aucun
# module d'émission, de règlement ou d'apprentissage ne l'importe, et il ne
# reçoit ni l'edge ni la probabilité de référence du pipeline : l'avis est
# indépendant, et un rouge n'empêche RIEN. Aucune IA (l'ancien Wiz est mort
# le 2026-08-26 de 79 études sur 79 « indisponible »).
#
# CE QUI PÈSE, ET POURQUOI SI PEU — deux mesures du 2026-12-04 sur six
# saisons de football (scripts/etude_forme.py, ~57 000 matchs) :
#   - la FORME est déjà dans le prix : parier sur une équipe en mauvaise
#     série gagne autant que la clôture l'annonce (Pinnacle 30,7 % contre
#     30,1 %). DÉCISION OPÉRATEUR : « continuer, forme neutre » — la forme,
#     le bilan et les votes du public sont ENREGISTRÉS, poids 0 ;
#   - un MODÈLE de buts qui s'écarte du prix a tort : là où il doute de
#     10 points de plus que la clôture, le camp gagne PLUS que prévu
#     (δ +0,079, z +3,6, 14 saisons sur 15). Donc aucun modèle maison, et le
#     pronostic d'un modèle tiers (BSD) ne décide JAMAIS seul d'une couleur :
#     il pèse 1, il en faut 2.
# Restent les ABSENTS (non mesurables sur l'historique) : un titulaire
# habituel absent, vu par DEUX sources. Un total n'a pas de camp : les
# absents n'y pèsent pas, il reste donc jaune — c'est voulu, pas un défaut.
#
# La règle est une HYPOTHÈSE posée avant toute lecture de résultat. Les faits
# bruts sont gardés avec chaque avis (`arguments.valeur`) : la revue peut
# rejouer n'importe quelle autre règle sur les mêmes paris.
# REVUE le 2027-03-01 (`python scripts/ops.py wiz`) — Wiz RESTE si au moins
# 70 % des paris de football envoyés ont reçu une couleur ET si, à 100 paris
# réglés par couleur, le rouge gagne moins que le vert CONTRE L'ANNONCÉ (un
# rouge qui gagne moins parce que sa cote est plus haute ne prouve rien).
# Sinon il sort : WIZ_ACTIF = False, puis retrait de la page et du job.
WIZ_ACTIF = True
WIZ_VERSION = "wiz-1"              # écrite avec chaque avis ; changer la règle = changer la version
WIZ_SPORTS = ("soccer",)           # rien de mesuré ailleurs ; tennis : aucune source gratuite
WIZ_SEUIL_COULEUR = 2              # score ≥ +2 → vert, ≤ −2 → rouge, sinon jaune
WIZ_MODELE_ECART = 0.05            # modèle tiers à 5 points du prix → pèse 1 (jamais plus)
WIZ_ABSENTS_NET = 2                # 2 titulaires absents de plus que l'adversaire → pèse 1
WIZ_ABSENTS_NET_FORT = 4           # 4 de plus → pèse 2 (seul cas qui colore sans modèle)
WIZ_TITULAIRE_PART = 0.5           # « titulaire habituel » : a joué la moitié des matchs
WIZ_VOTES_MIN = 500                # sous 500 votes, le vote du public n'est pas noté
WIZ_REESSAI_H = 3                  # un pari resté sans couleur est réétudié après 3 h
# DERNIÈRE HEURE : une grille de 3 h ne vise pas un coup d'envoi. Mesuré le
# 2026-12-04, Galatasaray étudié à 13:51:16, run de 16:50 à 30 s des 3 h, run
# suivant après le coup d'envoi → jamais réétudié. Un pari sans couleur a
# donc UN dernier essai dans la dernière heure, et un à chaque run (toutes
# les 20 min) si une source qui pèse était muette. Pas plus : les absents de
# LiveScore ne viennent PAS avec la composition (34 fiches lues le même jour,
# voir core/wiz_sources.absents_livescore) — les relire trois fois ne
# coûtait que des requêtes.
WIZ_FINAL_MIN = 60                 # fenêtre de la dernière heure, en minutes
WIZ_FINAL_PAS_MIN = 15             # source muette : jamais deux essais à moins de 15 min
WIZ_MATCHS_PAR_RUN = 12            # et un run n'étudie pas plus de 12 matchs
WIZ_BUDGET_S = 180                 # ni plus de 3 minutes : passé ce délai, plus une requête ne part
# BUDGETS (requêtes par jour, compteurs `daily_quota` PROPRES à Wiz — jamais
# ceux du règlement, qui lit les mêmes sites). Par match : 1 fiche 365scores
# + 1 composition LiveScore ; par run et par jour de match : 1 liste par
# source. Une source qui refuse une fois est coupée pour le reste du run.
WIZ_BUDGETS = {
    "wiz_espn": 80,                # 1 liste « soccer/all » par jour de match et par run
    # Relecture du 2026-12-04 : les compteurs sont séparés, mais le SITE voit
    # la somme (mêmes runners, même signature que le règlement). Un budget de
    # Wiz ne dépasse donc jamais celui du règlement sur le même site
    # (365scores 200, LiveScore 300 — gardé par tests/test_wiz_sources.py) :
    # Wiz n'y est jamais le premier client. Attendu : ~10 matchs/jour
    # réétudiés toutes les 3 h au pire = 80 fiches + les listes.
    "wiz_s365": 150,               # 1 liste + 1 fiche par match
    "wiz_livescore": 120,          # 1 liste + 1 composition par match
    # Bzzoiro Sports Data (BSD), NOUVELLE SOURCE (règle 13, AUDIT.md §3bis) :
    # pronostics football d'un modèle tiers, gratuit sur inscription, clé
    # `BSD_API_KEY` dans app_secrets (jamais dans la CI). Sans clé, Wiz
    # tourne sans elle. 1 page par jour de match et par run (2 un samedi
    # chargé : 200 pronostics par page, 177 mesurés le 2026-12-05), plafond
    # 100/j — BSD en autorise 7 500 (en-tête `ratelimit-policy`, 2026-12-04).
    # CRITÈRE DE RETRAIT, REVUE le 2027-03-01 avec Wiz : BSD sort si, sur les
    # paris réglés où son argument a pesé, il n'a pas raison plus souvent
    # que l'annoncé (z ≤ 0), s'il couvre moins de 30 % des paris de football
    # étudiés, ou si les runners ne le joignent pas. Gardien :
    # tests/test_wiz_sources.py::TestBSD.
    "wiz_bsd": 100,
}
