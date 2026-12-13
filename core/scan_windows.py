"""
core/scan_windows.py — fenêtres favorables et politique de dépense OddsAPI.

POURQUOI
--------
Le plan OddsAPI fait 500 crédits/mois PAR CLÉ et le tarif se paie par LIGUE
peuplée (marchés × régions : 3 pour un `h2h,spreads,totals`, 2 pour le
baseball, 1 pour MMA/boxe). Dépenser uniformément sur 24h, c'est payer à
04:00 UTC un scan de la Bundesliga dont la ligne n'a pas bougé depuis
minuit. La valeur d'un scan est concentrée dans des FENÊTRES : l'heure où
les books soft traînent derrière le sharp pour CE marché (lag de fuseau,
veille de match, jour de carte). Hors fenêtre, un scan de fond suffit — il
garde la couverture 24h sans trou, mais espacé.

TROIS RÈGLES, toutes loggées (aucun scan utile supprimé en silence) :
1. pré-vol 0 crédit systématique avant tout appel payant (core/odds_api.py,
   existait déjà) ;
2. hors fenêtre favorable, jamais deux scans payants de la MÊME ligue à
   moins de BACKGROUND_MIN_INTERVAL_MIN (180 min) d'intervalle. 180 n'est
   PAS la cadence du mode `standard` : ses 8 créneaux sont espacés de 2 ou
   3 h (7 h la nuit, scripts/ci_scan_mode.py). Effet réel : un fond payé à
   un créneau est refusé au créneau suivant s'il tombe 2 h plus tard, et
   aussi 3 h plus tard dès que le premier a tourné avec quelques minutes de
   retard. Le tick horaire `reprice` ne paie rien, seul le standard atteint
   ce module ; dans une fenêtre favorable une ligue est repayée, et c'est
   voulu (c'est là que la ligne bouge) ;
3. garde de réserve : si le pool descend sous RESERVE_CREDITS, seuls les
   scans en fenêtre favorable et ceux qui servent la capture de closing
   line (sports avec un signal actif à < CLOSING_LINE_WINDOW_MIN du coup
   d'envoi) restent payés — les scans de fond s'espacent d'eux-mêmes.

La carte des fenêtres (UTC) vient de la mission « recentrage sports »
(2026-08-22) et du lag mesuré dans le ledger (voir predator-pipeline skill).
La capture de clôture (run_closing_line.py) n'est PAS touchée par ce module.
"""
import os
from datetime import datetime, time, timedelta, timezone

# ── Paramètres ────────────────────────────────────────────────────────
BACKGROUND_MIN_INTERVAL_MIN = int(os.environ.get("BACKGROUND_MIN_INTERVAL_MIN", "180"))
# Réserve journalière : ≈ 3 scans engine complets en fenêtre favorable
# (≈ 15-20 crédits chacun) — de quoi finir la journée sur les fenêtres qui
# comptent même si le fond a tout mangé. Surchargeable par l'env.
RESERVE_CREDITS = int(os.environ.get("ODDS_API_RESERVE_CREDITS", "60"))

# ── Carte des fenêtres favorables (UTC) ───────────────────────────────
# (jours, heure_début, heure_fin) — heure_fin exclue ; une fenêtre qui passe
# minuit est écrite en deux morceaux. jours : 0=lundi … 6=dimanche, None=tous.
# Une fenêtre est l'heure d'un SCAN (T-2h30 à T-6h du coup d'envoi), pas
# l'heure du match — voir le bloc de la carte ci-dessous.
_ALL = None
# ── Carte recalée sur les 8 scans standard (2026-09-03) ───────────────
# Scans : 06:03 · 09:03 · 11:03 · 13:03 · 16:03 · 19:03 · 21:03 · 23:03 UTC
# (scripts/ci_scan_mode.py). Une fenêtre = les scans qui tombent entre
# T-2h30 et ~T-6h des coups d'envoi de la ligue : assez tôt pour que le
# signal sorte RECOMMANDÉ (T-2h = fantôme, core/learning_layer), assez tard
# pour que la ligne soit mûre. Un scan à moins de 2 h des coups d'envoi
# n'achetait que des fantômes — mesuré le 2026-09-03 : les scans de 16:04,
# 19:50 et 21:00 étaient 100 % fantômes sur le Big 5 (coups d'envoi
# 16:45–19:30 UTC en septembre). Le pré-vol de core/odds_api saute de toute
# façon une ligue dont plus aucun match n'est jouable : la fenêtre dit OÙ
# le crédit vaut le plus, le pré-vol empêche de le perdre.
# Jours : 0=lundi … 6=dimanche ; heure_fin exclue.
_WINDOWS: dict[str, list[tuple]] = {
    # KBO/NPB : coups d'envoi 09:00–10:30 UTC → scan de 06:03 seulement.
    # Ligues RETIRÉES du scan payant le 2026-09-17 (core.odds_api.
    # LIGUES_RETIREES) : ces fenêtres ne sont plus consultées, elles sont
    # gardées telles quelles pour une réouverture sans re-mesure.
    "baseball_kbo":                      [(_ALL, 5, 8)],
    "baseball_npb":                      [(_ALL, 5, 8)],
    # Big 5 + coupes d'Europe : soirée 16:45–19:30 UTC → 13:03 et 16:03 ;
    # week-end, coups d'envoi dès 11:30 → 09:03 et 11:03 en plus
    "soccer_epl":                        [((5, 6), 9, 13), (_ALL, 13, 17)],
    "soccer_spain_la_liga":              [((5, 6), 9, 13), (_ALL, 13, 17)],
    "soccer_germany_bundesliga":         [((5, 6), 9, 13), (_ALL, 13, 17)],
    "soccer_italy_serie_a":              [((5, 6), 9, 13), (_ALL, 13, 17)],
    "soccer_france_ligue_one":           [((5, 6), 9, 13), (_ALL, 13, 17)],
    "soccer_uefa_champs_league":         [(_ALL, 13, 17)],
    "soccer_uefa_europa_league":         [(_ALL, 13, 17)],
    # Euroleague : du MARDI au VENDREDI, 16:00–20:00 UTC → 13:03 et 16:03.
    # Relevé le 2026-10-01 sur le calendrier officiel 2026-27 (380 matchs,
    # api-live.euroleague.net) : mardi 89, mercredi 52, jeudi 128, vendredi
    # 111 ; coups d'envoi 16 h ×25, 17 h ×65, 18 h ×106, 19 h ×177, 20 h ×7.
    # La fenêtre ne couvrait que jeudi/vendredi : 141 matchs (37 %) tombaient
    # en scan de fond.
    "basketball_euroleague":             [((1, 2, 3, 4), 13, 17)],
    # Amérique du Sud : 21:30–02:30 UTC → 19:03, 21:03, 23:03
    # Série A brésilienne retirée du scan payant le 2026-12-01 (LIGUES_RETIREES,
    # décision opérateur) : fenêtre conservée pour une réouverture.
    "soccer_brazil_campeonato":          [(_ALL, 19, 24)],
    "soccer_conmebol_copa_libertadores": [(_ALL, 19, 24)],
    # Argentine retirée du scan payant le 2026-10-09 (LIGUES_RETIREES) :
    # fenêtre conservée pour une réouverture.
    "soccer_argentina_primera_division": [(_ALL, 19, 24)],
    "soccer_mexico_ligamx":              [(_ALL, 19, 24)],
    "soccer_usa_mls":                    [(_ALL, 19, 24)],
    # MLB : matinées 17:05–20:10 UTC → 13:03/16:03 ; soirées 23:05–02:40 →
    # 19:03+. Ligue RETIRÉE du scan payant le 2026-09-17 (idem KBO/NPB).
    "baseball_mlb":                      [(_ALL, 13, 17), (_ALL, 19, 24)],
    # NFL : jeudi soir US = vendredi 00:20 UTC (payé jeudi 21:03) ; dimanche
    # 17:00 / 20:25 / 00:20 (13:03 → 23:03) ; lundi soir = mardi 00:15 (21:03)
    "americanfootball_nfl":              [((3,), 21, 24), ((6,), 13, 24), ((0,), 21, 24)],
    # NBA/WNBA/NHL : tip-off 23:00–03:30 UTC → 19:03, 21:03, 23:03
    # NBA, créneau de 16:03 EN PLUS (2026-12-01, instruction opérateur « ouvre
    # NBA à 16h ») : la NBA de saison régulière se recommande depuis ce jour
    # au-delà de T-6h (run_engine.NBA_AVANT_EFFECTIFS_ROUVERTE), et 16:03 est
    # à T-7..11h — hors de la fenêtre du soir. Mesuré dans les logs des scans
    # standard du 17 au 30/11 : achetée à 16:03 3 jours sur 14, refusée
    # « scan de fond : rythme » 10 fois ; les 3 jours où l'après-midi a été
    # acheté donnent 0,81 pari vu à plus de 6 h par match (17 sur 21 matchs)
    # contre 0,42 les 11 autres (32 sur 76) — trois jours, dont un à 12
    # matchs : INDICATIF. BUDGET : ~24 achats de plus par mois × 3 crédits
    # ≈ 71 crédits/mois (1,6 % du pool de 4 500), pris sur les scans de fond.
    # 13:03 n'est PAS ouvert : un achat sur trois y était « payé sans retour »
    # (25/11 : 9 matchs reçus, 9 sans Pinnacle), aucun à 16:03.
    # REVUE le 2026-12-22 : si les jours achetés à 16:03 ne donnent pas plus
    # de paris vus à plus de 6 h par match que la quinzaine de référence
    # (0,42), retirer le créneau ; s'ils le font, chiffrer 13:03.
    # ⚠️ ÉTAT AU 2026-12-13 : la NBA est SUSPENDUE depuis le 2026-12-04
    # (core.odds_api.LIGUES_SUSPENDUES, décision opérateur) — zéro achat,
    # donc aucun jour acheté à 16:03 depuis cette date : la revue du 12-22 ne
    # pourra s'appuyer que sur les achats du 01 au 03/12, sauf réactivation.
    "basketball_nba":                    [(_ALL, 16, 17), (_ALL, 19, 24)],
    # WNBA retirée du scan payant le 2026-09-24 (LIGUES_RETIREES) : fenêtre
    # conservée pour une réouverture, plus consultée.
    "basketball_wnba":                   [(_ALL, 19, 24)],
    "icehockey_nhl":                     [(_ALL, 19, 24)],
    # Australie : AFL/NRL 03:00–10:00 UTC → 23:03 la veille et 06:03
    "aussierules_afl":                   [(_ALL, 23, 24), (_ALL, 5, 8)],
    "rugbyleague_nrl":                   [(_ALL, 23, 24), (_ALL, 5, 8)],
    # Combat : cartes du vendredi au dimanche, 22:00–04:00 UTC → 19:03+
    "mma_mixed_martial_arts":            [((4, 5, 6), 19, 24)],
    # Boxe RETIRÉE du scan payant le 2026-09-17 (aucune source de scores) :
    # fenêtre gardée telle quelle pour une réouverture.
    "boxing_boxing":                     [((4, 5, 6), 19, 24)],
    # NCAAF : jeudi/vendredi 23:00–03:00 UTC → 19:03+ ; samedi 16:00–04:00
    # → 13:03 jusqu'à 23:03. RETIRÉE du scan payant le 2026-10-06
    # (LIGUES_RETIREES, décision opérateur) : fenêtre conservée pour une
    # réouverture, plus consultée.
    "americanfootball_ncaaf":            [((3, 4), 19, 24), ((5,), 13, 24)],
    # ── Élargissement du foot (2026-09-22, décision opérateur) ────────
    # Fenêtres DÉRIVÉES des coups d'envoi réels des 10 jours suivants, relevés
    # le 2026-09-22 sur le flux `events` d'OddsAPI (0 crédit) — pas recopiées
    # d'une ligue voisine. Budget et critère de retrait : core.odds_api.
    # LIGUES_EN_ESSAI.
    # Ligue des Nations : coups d'envoi 13:00 (×2), 16:00 (×14), 18:00 (×29)
    # UTC → scans de 09:03, 11:03 et 13:03.
    "soccer_uefa_nations_league":        [(_ALL, 9, 14)],
    # D3/D4 anglaises : samedi 14:00 UTC (et 11:00 pour la League 2), plus les
    # soirées de semaine 18:45 comme le Big 5 — l'échantillon du 22/09 tombe
    # en trêve, la partie « semaine » vient du calendrier anglais habituel et
    # ne coûte rien les jours sans match (pré-vol gratuit).
    "soccer_england_league1":            [((5, 6), 9, 13), (_ALL, 13, 17)],
    "soccer_england_league2":            [((5, 6), 6, 13), (_ALL, 13, 17)],
    # Segunda : 12:00→19:00 UTC du vendredi au lundi → 09:03 à 16:03.
    "soccer_spain_segunda_division":     [((5, 6), 9, 13), (_ALL, 13, 17)],
    # Série B brésilienne : 19:00→00:00 UTC → 16:03, 19:03, 21:03, 23:03.
    # Retirée du scan payant le 2026-11-18 (LIGUES_RETIREES, décision
    # opérateur) : fenêtre conservée pour une réouverture.
    "soccer_brazil_serie_b":             [(_ALL, 16, 24)],
    # ── Second élargissement (2026-10-01, décision opérateur) ─────────
    # Fenêtres DÉRIVÉES des coups d'envoi réels de la journée du 9 au 12/10
    # (flux `events` d'OddsAPI, 0 crédit), au plus serré : un créneau n'entre
    # que s'il tombe entre T-2h30 et ~T-6h d'un coup d'envoi relevé. La partie
    # « soirs de semaine » (13:03, 16:03) vient des journées de milieu de
    # semaine habituelles et ne coûte rien sans match (pré-vol gratuit).
    # Budget et critère de retrait : core.odds_api.LIGUES_EN_ESSAI.
    # Championship : sam 11h30 ×3 et 14h ×7, dim 11h30 → 06:03 à 11:03.
    "soccer_efl_champ":                  [((5, 6), 6, 12), (_ALL, 13, 17)],
    # Eredivisie : sam 14h30→19h, dim 10h15→14h45 → 06:03 à 11:03, puis 13/16.
    "soccer_netherlands_eredivisie":     [((5, 6), 6, 13), (_ALL, 13, 17)],
    # Belgique : sam 14h→18h45, dim 11h30→17h15 → idem.
    "soccer_belgium_first_div":          [((5, 6), 6, 13), (_ALL, 13, 17)],
    # Turquie : 10h30, 13h, 16h le week-end → 06:03 à 13:03 ; 17h en semaine
    # → 11:03 et 13:03 (16:03 serait sous T-2h).
    "soccer_turkey_super_league":        [((5, 6), 6, 14), (_ALL, 11, 14)],
    # 2. Bundesliga : sam/dim 11h → 06:03 seul (09:03 est sous T-2h30) ;
    # sam 18h30 → 13:03 ; ven 16h30 → 11:03 et 13:03.
    "soccer_germany_bundesliga2":        [((5, 6), 6, 9), ((5,), 13, 14), ((4,), 11, 14)],
    # Ligue 2 : sam 12h → 06:03 et 09:03 ; ven 18h ×5, sam 18h, lun 18h45 →
    # 13:03 et 16:03.
    "soccer_france_ligue_two":           [((5,), 6, 10), (_ALL, 13, 17)],
    # Serie B : sam/dim 13h, 15h, 17h15 → 09:03 à 13:03 ; soirs 18h30.
    "soccer_italy_serie_b":              [((5, 6), 9, 14), (_ALL, 13, 17)],
}

# Fenêtres par PRÉFIXE de clé — pour les ligues dont la clé exacte n'existe
# pas à l'avance. Le tennis en est le cas : `tennis_atp_us_open` n'apparaît
# au catalogue OddsAPI que quelques jours avant le tournoi (voir
# core.odds_api.discover_tennis_keys). Sans cette table, is_favorable() les
# traiterait comme « jamais favorable » et ne les paierait qu'en scan de
# fond — c'est-à-dire à peu près jamais pendant un Slam.
# Sessions : US Open 15:00→04:00 UTC, Slams européens 09:00→21:00, Australie
# 00:00→12:00 ; la fenêtre couvre l'union — c'est une fenêtre de dépense,
# pas une règle métier, être large ne coûte que des crédits sur des matchs
# qui existent vraiment.
_PREFIX_WINDOWS: dict[str, list[tuple]] = {
    "tennis_": [(_ALL, 9, 24), (_ALL, 0, 4)],
}


def is_favorable(sport_key: str, now: datetime | None = None) -> bool:
    """True si `now` (UTC) tombe dans une fenêtre favorable de cette ligue.
    Une ligue sans fenêtre déclarée est traitée comme JAMAIS favorable
    (scan de fond seulement) — ajouter une entrée plutôt que d'ouvrir tout."""
    now = now or datetime.now(timezone.utc)
    wd, hour = now.weekday(), now.hour
    windows = _WINDOWS.get(sport_key)
    if windows is None:
        # Clé inconnue : une fenêtre par préfixe s'applique-t-elle ?
        windows = next((w for pfx, w in _PREFIX_WINDOWS.items()
                        if sport_key.startswith(pfx)), [])
    for days, start, end in windows:
        if days is not None and wd not in days:
            continue
        if start <= hour < end:
            return True
    return False


# ── Rythme mensuel (2026-09-01) ───────────────────────────────────────
# Décision opérateur : « 1 mois seulement, maximum d'utilisation, suffisant
# pour tenir 30 jours ». Le pool (n comptes gratuits × 500 ; la taille se
# LIT dans app_secrets à chaque run, elle n'est écrite nulle part ici) doit
# être DÉPENSÉ EN
# ENTIER sur le cycle, jamais avant sa fin. Ce n'est pas le gouverneur retiré
# le 2026-08-01 (« ne pas rationner ») : celui-ci étalait un budget que
# l'opérateur voulait brûler ; celui-là vise 100 % du pool, à la bonne
# vitesse. Trois mécanismes, tous loggés :
#   1. allocation du jour = crédits restants du POOL ÷ jours restants du cycle
#      (jusqu'à la recharge du 1er du mois, `days_until_reset`, 2026-09-29)
#      — recalculée à chaque scan, donc l'inutilisé d'un jour creux est
#      reporté sur les suivants (« maximum d'utilisation ») ;
#   2. plafond intra-journée PAR CRÉNEAU (2026-09-11, décision opérateur) :
#      chaque créneau `standard` du cron (scripts/ci_scan_mode.py, 8 par
#      jour) reçoit une part ÉGALE de l'allocation, et le plafond à une heure
#      donnée est la somme des parts des créneaux déjà dus — l'inutilisé d'un
#      créneau roule vers les suivants, jamais l'inverse. Avant : une droite
#      (INTRADAY_LEAD_H) qui ouvrait 55 % de l'allocation à 11:10 ; mesuré
#      le samedi 2026-09-06 : 06/09/11 engagent 70 crédits (60 %), puis
#      16:03 achète 2 ligues du Big 5 sur 5 et 19:03 refuse Mexique, Brésil
#      et Argentine EN FENÊTRE (« fenêtre favorable mais rythme : 102 + 3 >
#      plafond 103 »). Avec des parts par créneau, 16:03 et 19:03 ont
#      chacun ≥ 1/8 de l'allocation (≈ 15 crédits = un Big 5 ou une soirée
#      sud-américaine complète) quoi qu'ait fait le matin ;
#   3. parts par priorité, TOUTES adossées au plafond horaire du (2) depuis
#      le 2026-09-05 : closing line imminente jusqu'à EXEMPT_SHARE, fenêtre
#      favorable jusqu'à 100 %, scan de fond jusqu'à BACKGROUND_SHARE — le
#      fond ne préempte jamais les fenêtres, et plus rien ne préempte le
#      soir. L'exemption closing line échappait au (2) : c'est par là que la
#      nuit mangeait la soirée (INCIDENTS.md, 2026-09-05).
# ODDS_API_PACING=0 remet l'ancien comportement (paie tout, réserve seule).
PACING_ENABLED = os.environ.get("ODDS_API_PACING", "1") == "1"
BACKGROUND_SHARE = float(os.environ.get("ODDS_API_BACKGROUND_SHARE", "0.5"))
EXEMPT_SHARE = float(os.environ.get("ODDS_API_EXEMPT_SHARE", "1.1"))


# ── Fin du cycle = RECHARGE d'OddsAPI, le 1er du mois (2026-09-29) ─────
# « Usage credits are automatically reset on the first of every month »
# (the-odds-api.com/manage/faqs.html, relevé le 2026-09-29). Tous les comptes
# du pool rechargent donc ENSEMBLE, au changement de mois — pas 30 jours
# après la première lecture du moteur.
# Le cycle glissant de 30 j (meta.oddsapi_cycle_start, ouvert le
# 2026-09-01T14:26 et relancé tout seul tous les 30 j) dérivait du calendrier
# d'un jour par mois de 31 jours, cinq jours par an :
#   - 1er octobre 00:00 → 14:26 : les comptes rechargés (4 500 crédits) mais
#     le moteur encore en « dernier jour du cycle » → allocation = le pool
#     ENTIER, rythme éteint pour les créneaux du matin ;
#   - le cycle suivant finissait le samedi 31 octobre à 14:26 : relancé avec
#     le reliquat ÷ 30 jours, il affamait la soirée du samedi (Big 5, NFL,
#     Amérique du Sud) jusqu'à la recharge de minuit ;
#   - la dérive s'aggrave : fin de cycle le 26 septembre 2027, cinq jours de
#     famine avant la recharge du 1er octobre.
# Le calendrier ne se trompe pas : jours restants = temps jusqu'au prochain
# 1er du mois, 00:00 UTC. Rien à stocker, rien à relancer.
def days_until_reset(now: datetime | None = None) -> float:
    """Jours (fractionnaires) jusqu'à la recharge mensuelle d'OddsAPI : le
    prochain 1er du mois à 00:00 UTC. Toujours > 0."""
    now = now or datetime.now(timezone.utc)
    if now.month == 12:
        recharge = datetime(now.year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        recharge = datetime(now.year, now.month + 1, 1, tzinfo=timezone.utc)
    return (recharge - now).total_seconds() / 86400.0


def standard_slot_hours() -> list[int]:
    """Heures UTC des créneaux `standard`, DÉRIVÉES du cron de scan.yml via
    scripts/ci_scan_mode.py (règle n°6 : jamais recopiées ici)."""
    from scripts.ci_scan_mode import standard_slots   # stdlib seul à l'import
    return standard_slots()[1]


# ── Poids de demande par JOUR de la semaine (2026-09-22) ──────────────
# `pool ÷ jours restants` traite un lundi comme un samedi. Mesuré sur le
# cycle de septembre (lignes « RYTHME | allocation … » et « DÉPENSE | …
# sauté » des runs `Scan standard`, pool relevé à 06:11 chaque jour) :
#   mercredi 16 : 65 crédits brûlés ; jeudi 17 : 92 ; vendredi 18 : 138 ;
#   samedi 19 : 139 ; dimanche 20 : 111 ; lundi 21 : 46 — pour une allocation
#   PLATE de 127 à 139 tous les jours.
# Le samedi 2026-09-19, le plafond est atteint dès 11:03 (« encore
# engageables à cette heure : 0 » à 11, 13, 16, 21 et 23) et les scans du
# soir refusent 24 ligues, dont 13 de rang HAUT : Argentine, Mexique, MLS en
# « closing line imminente mais rythme », Brésil, WNBA, NCAAF, NRL, MMA en
# « fenêtre favorable mais rythme ». Le lundi suivant, ZÉRO refus et ~85
# crédits d'allocation non engagés — que le report `pool ÷ jours` étale
# ensuite sur 9 jours (+9/j) au lieu de les rendre au samedi suivant.
# Le poids d'un jour est le nombre de couples (ligue × créneau standard) en
# fenêtre favorable ce jour-là : DÉRIVÉ de `_WINDOWS` et du cron (règle n°6),
# jamais une table écrite à la main, et les ligues retirées ou suspendues
# du scan payant (core.odds_api.ligues_hors_achat) n'y comptent pas — il
# bouge donc tout seul quand une ligue entre ou sort. Relevé le 2026-12-13 :
# 88 le samedi, 90 le dimanche, 58 le vendredi, 55 le jeudi, 53 du lundi au
# mercredi — soit ×1.37 le samedi contre ×0.82 le lundi (le facteur lu dans
# le log RYTHME). C'est une pondération STRUCTURELLE (quelles ligues ont
# une fenêtre ce jour-là), pas un comptage de matchs : elle ne rend qu'une
# partie de l'écart mesuré (×3.9 entre samedi et lundi), et c'est pourquoi
# `oddsapi_demande_<jour>` enregistre désormais la demande RÉELLE (engagée +
# refusée au plafond) — de quoi remplacer ces poids par la mesure après deux
# semaines, sans re-fouiller les logs.
_POIDS_CACHE: dict = {}
_LUNDI_DE_REFERENCE = datetime(2026, 1, 5, tzinfo=timezone.utc)   # un lundi


def weekday_weight(weekday: int) -> float:
    """Poids de demande du jour `weekday` (0=lundi … 6=dimanche) : couples
    (ligue × créneau standard) en fenêtre favorable. Dérivé, jamais écrit."""
    try:
        from core.odds_api import ligues_hors_achat    # import tardif : cycle
        hors_achat = ligues_hors_achat()               # retirées + suspendues
    except Exception:                                   # pragma: no cover
        hors_achat = frozenset()
    hours = tuple(standard_slot_hours())
    cle = (weekday % 7, hours, hors_achat)
    if cle not in _POIDS_CACHE:
        jour = _LUNDI_DE_REFERENCE + timedelta(days=weekday % 7)
        _POIDS_CACHE[cle] = float(sum(
            1 for k in _WINDOWS if k not in hors_achat
            for h in hours if is_favorable(k, jour.replace(hour=h))))
    return _POIDS_CACHE[cle]


def weekday_relative(now: datetime | None = None) -> float:
    """Poids du jour rapporté à la moyenne de la semaine — le « ×1.37 »
    du samedi lisible dans le log RYTHME. 1.0 si les poids sont indisponibles."""
    now = now or datetime.now(timezone.utc)
    semaine = [weekday_weight(d) for d in range(7)]
    moyenne = sum(semaine) / 7.0
    return weekday_weight(now.weekday()) / moyenne if moyenne > 0 else 1.0


def _fractions_de_jours(now: datetime, days_left: float) -> list[tuple[int, float]]:
    """(jour de la semaine, fraction de journée couverte par le cycle) pour
    chaque date restante. La somme des fractions vaut `days_left` : c'est ce
    qui fait dégénérer la pondération vers `pool ÷ jours` quand tous les
    poids sont égaux."""
    fin = now + timedelta(days=max(0.0, days_left))
    out: list[tuple[int, float]] = []
    curseur = now
    for _ in range(400):                       # garde-fou : 30 j au plus
        minuit = datetime.combine((curseur + timedelta(days=1)).date(),
                                  time(0), tzinfo=timezone.utc)
        borne = min(minuit, fin)
        out.append((curseur.weekday(),
                    max(0.0, (borne - curseur).total_seconds() / 86400.0)))
        if borne >= fin:
            break
        curseur = borne
    return out


def daily_allowance(pool_remaining: int | float | None, days_left: float | None,
                    now: datetime | None = None) -> float | None:
    """Crédits à engager aujourd'hui pour finir le pool à la fin du cycle,
    PONDÉRÉS par le jour de la semaine (2026-09-22, décision opérateur) :
    `pool × poids(aujourd'hui) ÷ Σ poids(jour) × fraction(jour)`.

    La valeur rendue est celle d'une JOURNÉE ENTIÈRE — `intraday_cap` la
    découpe ensuite par créneau. À poids égaux la formule rend exactement
    `pool ÷ jours restants`, l'ancien comportement. None si l'un des deux
    est inconnu : pas de rythme, on paie comme avant."""
    if pool_remaining is None or days_left is None:
        return None
    pool = max(0.0, float(pool_remaining))
    jours = max(1.0, float(days_left))
    if float(days_left) <= 1.0:
        return pool          # dernier jour du cycle : tout, poids ou pas
    now = now or datetime.now(timezone.utc)
    denominateur = sum(weekday_weight(wd) * frac
                       for wd, frac in _fractions_de_jours(now, jours))
    poids_du_jour = weekday_weight(now.weekday())
    if denominateur <= 0 or poids_du_jour <= 0:      # carte vide : rythme plat
        return pool / jours
    return pool * poids_du_jour / denominateur


def intraday_cap(allowance: float, now: datetime,
                 slot_hours: list[int] | None = None) -> float:
    """Part de l'allocation engageable à cette heure UTC : k/n, où n est le
    nombre de créneaux `standard` du jour et k le nombre de créneaux déjà
    DUS (heure de créneau ≤ heure courante), jamais moins de 1/n.

    Chaque créneau a donc sa part réservée : ce que le matin n'a pas engagé
    reste disponible au soir, mais le matin ne peut pas engager la part du
    soir. Le plancher 1/n couvre un scan manuel dans le trou de nuit
    (bouton « Scanner » à 01:20 le 2026-09-11) : il consomme la part du
    premier créneau, pas un crédit de plus. Un scan en retard sert le créneau
    qu'il rattrape : à 10:47 pour le 09:03, k compte 06 et 09, comme prévu.
    """
    hours = sorted(slot_hours if slot_hours is not None else standard_slot_hours())
    n = len(hours)
    if n == 0:
        return allowance
    k = sum(1 for h in hours if h <= now.hour)
    return allowance * max(1, k) / n


# ── Couverture d'exécution mesurée par ligue (2026-09-29) ─────────────
# meta `oddsapi_exec_<ligue>` = « k/N|horodatage ISO » : au dernier achat, k
# des N matchs rendus portaient un book d'exécution. Une ligue à k = 0 est
# achetée en DIFFÉRÉ (core/odds_api.acheter_sharp_differe). La mesure vaut
# une semaine : passé ce délai la ligue est rachetée normalement UNE fois et
# se re-mesure — si OddsAPI se met à coter 1xbet sur la NFL, elle revient
# d'elle-même, sans liste à tenir (règle n°6).
EXEC_MESURE_TTL_H = 168.0


def valeur_execution(k: int, n: int, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"{int(k)}/{int(n)}|{now.isoformat()}"


def motif_sans_execution(valeur: str | None, now: datetime | None = None) -> str | None:
    """Motif lisible (« 0/16 il y a 5 h ») si la mesure dit « aucun book
    d'exécution » et date de moins de EXEC_MESURE_TTL_H ; None sinon, y
    compris sur une valeur illisible — dans le doute, on achète."""
    if not valeur or "|" not in valeur:
        return None
    ratio, _, quand = str(valeur).strip('"').partition("|")
    try:
        k, n = (int(x) for x in ratio.split("/", 1))
        ts = datetime.fromisoformat(quand.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        return None
    age_h = ((now or datetime.now(timezone.utc)) - ts).total_seconds() / 3600.0
    if k != 0 or n <= 0 or not (0 <= age_h < EXEC_MESURE_TTL_H):
        return None
    return f"{k}/{n} il y a {age_h:.0f} h"


class SpendPolicy:
    """Décide, ligue par ligue, si un scan payant est autorisé maintenant.

    `last_paid_age_min(sport_key)` / `note_paid(sport_key)` sont fournis par
    l'appelant (run_engine : horodatages dans meta) — ce module ne connaît
    pas Supabase. `exempt_sports` : sport-types ayant un signal actif proche
    du coup d'envoi (capture de closing line) — jamais espacés.

    Rythme mensuel (optionnel) : `allowance` (crédits du jour), `spent_today`
    (déjà engagés aujourd'hui, toutes exécutions confondues) et `note_spent`
    (persiste les crédits payés). (Le rang « golden T-2h », qui traitait toute
    ligue peuplée au rang fenêtre en mode golden, est parti avec ce mode le
    2026-09-03.) Sans politique (None), core/odds_api.fetch_odds paie comme
    avant.
    """

    def __init__(self, last_paid_age_min, note_paid, exempt_sports=frozenset(),
                 min_interval_min: int = BACKGROUND_MIN_INTERVAL_MIN,
                 reserve_credits: int = RESERVE_CREDITS, log=None,
                 allowance: float | None = None, spent_today: float = 0.0,
                 note_spent=None, reglables=None,
                 sans_execution=None, noter_execution=None):
        self._age = last_paid_age_min
        self._note = note_paid
        self._note_spent = note_spent
        # Couverture d'exécution MESURÉE par ligue (2026-09-29) : combien des
        # matchs rendus par OddsAPI portaient un book d'exécution au dernier
        # achat. `sans_execution(ligue)` rend le motif lisible si la ligue a
        # été mesurée à 0 récemment (son achat est alors DIFFÉRÉ après le
        # Tier 2, voir core/odds_api.acheter_sharp_differe), None sinon ;
        # `noter_execution(ligue, k, n)` enregistre la mesure. Fournis par
        # l'appelant (meta), comme `last_paid_age_min` / `note_paid`.
        self._sans_exe = sans_execution
        self._noter_exe = noter_execution
        self.exempt_sports = set(exempt_sports)
        # Sports RÉGLABLES (core/score_sources.sports_reglables) : liste
        # d'autorisation, `None` = pas de contrôle. Un sport hors liste (la
        # boxe aujourd'hui — y compris les clés dynamiques que SPORT_KEYS ne
        # connaît pas) n'est pas payé : le périmètre refuserait ses matchs à
        # l'émission, et un crédit sur un pari qu'on ne saura jamais régler
        # est perdu deux fois (2026-09-03 : tennis US Open payé à 16:01 pour
        # rien, quand le tennis n'était pas encore réglable — il l'est
        # depuis, et passe donc ce contrôle).
        self.reglables = None if reglables is None else set(reglables)
        self.min_interval = min_interval_min
        self.reserve = reserve_credits
        self.log = log
        self.allowance = allowance if PACING_ENABLED else None
        self.spent_today = float(spent_today)
        self.engaged = 0.0            # crédits accordés par allow() dans CE scan
        # Crédits qu'une ligue peuplée a DEMANDÉS et que le plafond du jour a
        # refusés (rythme seul — ni « sport non réglable », ni « fond déjà
        # payé », ni la réserve). engaged + refuse_plafond = la demande RÉELLE
        # du scan, la seule mesure qui dise si l'allocation du jour est trop
        # petite ou trop grande (2026-09-22).
        self.refuse_plafond = 0.0
        self.skipped: list[tuple[str, str]] = []   # (sport_key, raison) — pour le rapport

    # ── Rythme ──
    def _cap(self, share: float, now: datetime, intraday: bool) -> float | None:
        if self.allowance is None:
            return None
        base = intraday_cap(self.allowance, now) if intraday else self.allowance
        return base * share

    def _within(self, cost: float, share: float, now: datetime, intraday: bool):
        cap = self._cap(share, now, intraday)
        if cap is None:
            return True, ""
        projected = self.spent_today + self.engaged + cost
        if projected <= cap + 1e-9:
            return True, ""
        return False, (f"rythme : {self.spent_today + self.engaged:.0f} engagés aujourd'hui "
                       f"+ {cost:.0f} > plafond {cap:.0f} (allocation {self.allowance:.0f}/j)")

    def budget_left(self, now: datetime) -> float | None:
        """Crédits encore engageables à cette heure (rang fenêtre) — pour le log."""
        cap = self._cap(1.0, now, True)
        return None if cap is None else max(0.0, cap - self.spent_today - self.engaged)

    def allow(self, sport_key: str, sport_type: str, now: datetime,
              pool_remaining: int | None, cost: float = 3.0) -> tuple[bool, str]:
        if self.reglables is not None and sport_type not in self.reglables:
            reason = "sport non réglable (aucune source de scores) — pas payé"
            self._skip(sport_key, reason)
            return False, reason
        if sport_type in self.exempt_sports:
            # SOUMISE au plafond horaire depuis le 2026-09-05 (décision
            # opérateur). Elle l'ignorait — `intraday=False` — et c'est par là
            # que la journée se vidait : mesuré le 2026-09-05, le tick de
            # 00:40 a engagé 37 crédits quand le plafond horaire en valait 13,
            # puis les créneaux de 16:03 et 19:03 ont trouvé le plafond
            # atteint et n'ont acheté AUCUNE cote du Big 5 du soir — une
            # soirée entière sans un signal recommandé. La closing line garde
            # la part la plus haute (EXEMPT_SHARE, au-dessus de la fenêtre
            # favorable et du fond) : elle reste prioritaire, elle n'est plus
            # hors du temps.
            ok, why = self._within(cost, EXEMPT_SHARE, now, intraday=True)
            if ok:
                self.engaged += cost
                return True, "closing line imminente"
            self.refuse_plafond += cost
            self._skip(sport_key, "closing line imminente mais " + why)
            return False, why
        if is_favorable(sport_key, now):
            rank = "fenêtre favorable"
            ok, why = self._within(cost, 1.0, now, intraday=True)
            if ok:
                self.engaged += cost
                return True, rank
            self.refuse_plafond += cost
            self._skip(sport_key, f"{rank} mais {why}")
            return False, why
        age = self._age(sport_key)
        if age is not None and age < self.min_interval:
            reason = (f"scan de fond : déjà payé il y a {age:.0f} min "
                      f"(< {self.min_interval})")
            self._skip(sport_key, reason)
            return False, reason
        if pool_remaining is not None and pool_remaining < self.reserve:
            reason = (f"réserve : pool à {pool_remaining} crédits "
                      f"(< {self.reserve}) — fond espacé, fenêtres favorables "
                      f"et closing line prioritaires")
            self._skip(sport_key, reason)
            return False, reason
        ok, why = self._within(cost, BACKGROUND_SHARE, now, intraday=True)
        if not ok:
            self.refuse_plafond += cost
            self._skip(sport_key, "scan de fond : " + why)
            return False, why
        self.engaged += cost
        return True, "scan de fond"

    def note_paid(self, sport_key: str, cost: float | None = None) -> None:
        try:
            self._note(sport_key)
        except Exception:
            pass
        if cost and self._note_spent is not None:
            try:
                self._note_spent(float(cost))
            except Exception:
                pass

    def sharp_seul(self, sport_key: str) -> str | None:
        """Motif si la ligue est mesurée SANS book d'exécution chez OddsAPI
        (achat différé), None sinon — et None sur toute panne : dans le
        doute, la ligue s'achète comme avant."""
        if self._sans_exe is None:
            return None
        try:
            return self._sans_exe(sport_key) or None
        except Exception:
            return None

    def noter_execution(self, sport_key: str, k: int, n: int) -> None:
        if self._noter_exe is None:
            return
        try:
            self._noter_exe(sport_key, int(k), int(n))
        except Exception:
            pass

    def _skip(self, sport_key: str, reason: str) -> None:
        self.skipped.append((sport_key, reason))
        if self.log:
            self.log.info("DÉPENSE | %s sauté — %s", sport_key, reason)
