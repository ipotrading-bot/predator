# 🦅 PREDATOR PAIM — pipeline de paris sportifs à edge quantitatif

> Ingestion de cotes → moteur de signaux (devig / edge) → Supabase →
> settlement & CLV → couche d'apprentissage → dashboard Flask en lecture seule.
>
> Tout le calcul tourne dans des crons GitHub Actions. Le dashboard n'écrit
> rien (à une exception documentée : la demande de scan).

> **Numéro de version** : il n'y en a plus qu'un, `DASHBOARD_VERSION` dans
> [`api/index.py`](api/index.py), rendu par `/api/health` et par le pied de
> page de chaque gabarit. Cet en-tête a porté « v8.8 » longtemps après que le
> dashboard soit passé en 10.x — un numéro recopié à la main n'est mis à jour
> par personne, d'où l'absence de numéro ici.

---

## 🏗 Architecture

```
   SOURCES DE COTES
   ───────────────────
   OddsAPI      (Tier 1, pool de clés, scans standard seulement)
   Matchbook    (exchange, sans clé)
   Smarkets     (exchange, comblement, scans standard seulement)
   odds-api.io  (soft, books d'exécution)
   titan007     (football peu couvert, soft et sharp)
   Kalshi / Polymarket (consensus, mesure seule)
          │
          ▼
   ┌──────────────────────┐
   │  core/harvester.py   │
   │  collecte + appariement (par temps + ligue + STRUCTURE de cotes)
   └──────────┬───────────┘
              ▼
   ┌──────────────────────────────────────────────┐
   │  core/math_engine.py + core/paim_engine.py   │  devig, edge, consensus
   │  core/risk_manager.py + core/tax_engine.py   │  Kelly, disjoncteurs
   │  core/learning_layer.py                      │  seuils appris APPLIQUÉS
   └──────────┬───────────────────────────────────┘
              ▼
   ┌───────────────────────┐       ┌────────────────────────────────┐
   │  run_engine.py        │──────►│  Supabase  (signals, meta,     │
   │  scan, purge, émission│       │  ai_learning_ledger, archives, │
   │  modes standard/reprice│      │  brier_scores, wiz_avis,       │
   └──────────┬────────────┘       │  app_secrets)                  │
              │                    └───────────────┬────────────────┘
              ▼                                    │
     Telegram : paris à jouer,                     ▼
     résultats, bilan de la veille   ┌────────────────────────────────┐
                                     │  api/index.py — dashboard Flask│
   core/audit_engine.py ────────────►│  (Vercel, LECTURE SEULE)       │
   core/settlement.py                └────────────────────────────────┘
   core/score_sources.py (scores, 0 IA)
   core/relance_expires.py (relance des expirés)
   core/closing_line.py  (CLV)
   core/learning_layer.py (seuils, verdicts loggés)

   run_wiz.py → core/wiz_engine.py → table wiz_avis   (avis SANS IA, page /wiz)

   COUCHE IA (core/ai_router.py) — registre de 9 fournisseurs, lanes
   FILTER / ANALYZE, disjoncteur 3 échecs → 30 min. AUCUN consommateur dans
   le pipeline : aucun job ne reçoit de clé IA (scripts/ci_env.py). Elle ne
   sert plus que `python scripts/ops.py ai` (et un résumé de santé dans le
   rapport hebdo).
```

Détail des invariants inter-fichiers et des pièges connus :
[`CLAUDE.md`](CLAUDE.md) et [`AUDIT.md`](AUDIT.md).

---

## ✨ Ce que le système fait réellement

Cette section a été **réécrite le 2026-08-22 après vérification poste par
poste contre le code**, puis relue contre le code le 2026-12-13. Elle
annonçait auparavant une console de log « style Matrix », des courbes
Chart.js, une intégration QuantStats, un export PDF, un ticker de news, des
ratios Sortino/Calmar et un monitoring BetterStack : *aucun* de ces sept
éléments n'existe dans le dépôt, et certains n'ont jamais existé. Un README
qui décrit un autre produit fait chercher les bugs au mauvais endroit.

### 📊 Dashboard (6 pages, lecture seule)

| Page | Contenu réel |
|---|---|
| `/` | Signaux actifs **encore jouables**, groupés par sport, filtres et tri client |
| `/system` | Calculateur de paris système, pré-rempli avec les signaux actifs ; simples, combiné et système s'additionnent, panneau « Scénarios complets » (pire/meilleur cas EXACTS pour k bons sur N, point mort après impôt) — des retours conditionnels, jamais des probabilités |
| `/wiz` | Compteur permanent de Wiz (réussite par couleur, avec Wilson et point mort), puis les paris à venir étudiés, expliqués en phrases (`core/wiz_view.py`) |
| `/performance` | Carte « à la une » du mois, cumul depuis août, ventilations par ligue et par marché, historique — lu dans `ai_learning_ledger` |
| `/ledger` | Performance par sport, historique CLV (servie, hors menus) |
| `/audit` | Edge moyen par sport, seuils dynamiques, signaux actifs récents (servie, hors menus) |

Menus : Accueil · Système · Wiz · Perf.

Jinja + CSS + JavaScript inline, sans bundler — À UNE EXCEPTION : `/system`
est du JSX (`assets/system.jsx`) compilé UNE fois par
[`scripts/build_system.py`](scripts/build_system.py) en `api/static/js/system.js`
+ `system.css`. Avant le 2026-09-09 la page embarquait Babel (2,9 Mo) et
Tailwind « play » (398 Ko) et se recompilait dans le navigateur à chaque
visite. Le dashboard n'écrit qu'une chose, une demande de scan dans `meta`
(`/api/scan`, cooldown de 120 s), ramassée par `scan.yml` au tick suivant
(32 crons/jour, donc ≤ ~1 h) et transformée en scan complet.

### 🔭 Deux modes de scan

`scan.yml` n'a que DEUX modes depuis le 2026-09-03, déduits du cron qui a
tiré ([`scripts/ci_scan_mode.py`](scripts/ci_scan_mode.py)) :

- **standard** — le vrai scan, 8 fois par jour : achète les cotes OddsAPI
  (`ODDS_API=1` n'est posé que pour ce mode), interroge Smarkets, émet et
  persiste les signaux ;
- **reprice** — tick horaire gratuit : re-tarife le slate photographié par
  le dernier standard contre les prix Matchbook du moment, aucune clé
  payante dans son environnement.

Heures, chien de garde Cloudflare et rattrapages :
[`docs/systeme_de_scan.md`](docs/systeme_de_scan.md).

### 🧠 Couche IA — sans consommateur

- **Routeur multi-fournisseurs** ([`core/ai_router.py`](core/ai_router.py)) —
  registre de 9 fournisseurs, dont 7 utilisables en production (les autres
  portent un `terms_flag` : usage non commercial, évaluation, ou palier
  gratuit fermé). Aucun nom de modèle n'est codé en dur ailleurs : chaque
  lane déclare une liste de préférences et le routeur retient le premier
  modèle qui existe vraiment dans le catalogue publié.
- **Plus rien dans le pipeline ne l'appelle.** Aucun pool de secrets ne
  transmet de clé IA aux workflows (`scripts/ci_env.py`, gardien
  `tests/test_ci_env.py::test_aucun_pool_ne_transmet_de_cle_ia`). Le
  registre ne sert qu'au diagnostic `python scripts/ops.py ai` et au résumé
  de santé du rapport hebdo.
- **Le settlement ne consomme pas un token d'IA** (2026-09-02) — le score
  vient d'API structurées ([`core/score_sources.py`](core/score_sources.py),
  `fetch_score`), dans cet ordre : MLB statsapi → ESPN → LiveScore → 365scores → TheSportsDB.
  ESPN porte aussi l'Euroleague, réglée par l'API officielle de la ligue.
  Groq et Tavily sont supprimés du pipeline depuis le 2026-09-02.
- **Wiz** (page `/wiz`, refait le 2026-12-04) est un avis **sans IA** :
  `run_wiz.py` étudie les paris envoyés et n'écrit que la table `wiz_avis`.
  Aucun module de l'émission ne l'importe.

### 📈 Mesure de la performance

- **CLV** (closing line value) — le juge de paix : battre la ligne de clôture
  ou ne pas parier. Jamais calculé sans un prix POSTÉRIEUR observé.
- **Score de Brier** — calibration des probabilités émises (table
  `brier_scores`, rapport hebdo).
- **Seuils d'edge par sport APPLIQUÉS au scan** : `run_engine.py` charge les
  seuils appris (`meta.threshold_<sport>`, défauts `SPORT_DEFAULTS` de
  [`core/learning_layer.py`](core/learning_layer.py)) et les plafonds appris :
  sous le seuil rien ne part, au-dessus du plafond d'edge le signal sort
  fantôme (`plafond_edge`). Les **verdicts** de promotion/retrait par sport
  (≥ 30 paris réglés, Wilson vs rentabilité), eux, sont **loggés, jamais
  appliqués automatiquement** : la décision reste humaine.
- **Kelly fractionné** (calculé, plus affiché) et disjoncteurs
  ([`core/risk_manager.py`](core/risk_manager.py)).

### 🔔 Notifications

**Telegram**, trois messages (décisions opérateur du 2026-10-29) :

1. les **paris à jouer**, au scan, suivis du nombre de paris encore jouables
   (`run_engine._telegram_signals`) ;
2. les **résultats** après chaque audit ;
3. le **bilan de la veille**, une fois par jour
   ([`core/telegram_bilan.py`](core/telegram_bilan.py)).

S'y ajoutent les alertes techniques — `run_rapport.py` (silence s'il n'y a
pas de problème), et au scan le pool OddsAPI sous 20 % puis sous 5 % — et le
rapport du lundi (`scripts/weekly_report.py`).

---

## 🚀 Installation

### 1. Cloner le repository

```bash
git clone https://github.com/ipotrading-bot/predator.git
cd predator
```

### 2. Installer les dépendances

```bash
pip install -r requirements.txt
pip install -r requirements-dev.txt   # pour la suite de tests et pyflakes
```

### 3. Configurer l'environnement

```bash
cp .env.example .env
# Éditer .env avec vos clés API
```

### 4. Lancer le serveur Flask (local)

```bash
python api/index.py
```

La production n'est pas un serveur : c'est une fonction Vercel
(`vercel.json`), déployée par le job `deploy` de `ci.yml`.

### 5. Accéder au Dashboard

```
http://localhost:5000
```

---

## 🔑 Configuration

### Variables d'environnement principales

La liste complète, commentée, vit dans [`.env.example`](.env.example). Les
secrets des sources se lisent d'abord dans la table `app_secrets`
(`core/secret_store.py`), puis dans l'environnement.

| Variable | Description | Requis |
|----------|-------------|--------|
| `SUPABASE_URL` / `SUPABASE_KEY` / `SUPABASE_SERVICE_KEY` | Supabase (anon pour lire, service_role pour écrire) — seul credential exigé au préflight | ✅ |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Notifications Telegram ; absentes, le moteur loggue et continue | ❌ |
| `ODDS_API_KEYS` / `ODDS_API_KEY` | Pool de clés The-Odds API, dans `app_secrets` d'abord (`scripts/rotate_odds_key.py --add`). Rallumé le 2026-09-01 ; `ODDS_API=1` est posé par `scripts/ci_scan_mode.py` pour le mode `standard` seulement — ne pas le poser à la main | ❌ |
| `ODDS_API_IO_KEY` (+ pool `ODDS_API_IO_KEYS`) | Books soft d'exécution (Tier 2) | ❌ |
| `THESPORTSDB_API_KEY` | Compte Patreon TheSportsDB (sinon clé publique gratuite) | ❌ |
| `BSD_API_KEY` | Pronostics tiers pour Wiz (`core/wiz_sources.py`), posée dans `app_secrets` ; aucun job CI ne la reçoit | ❌ |
| `FREE_SOURCES_PROXY` / `<SOURCE>_PROXY` | Proxy des sources filtrées par IP (`core/net.py`) ; vide = inerte | ❌ |
| `NFL_SEASON_START` | Vide par défaut : présaison NFL acceptée. Une date AAAA-MM-JJ referme la porte avant elle (`core/odds_api.SEASON_OPENS`) | ❌ |
| `ODDS_API_RESERVE_CREDITS` / `BACKGROUND_MIN_INTERVAL_MIN` | Politique de dépense OddsAPI (`core/scan_windows.py`) | ❌ |
| `DASHBOARD_ADMIN_TOKEN` / `GITHUB_PAT` | Dashboard : `/api/audit/run` (voir plus bas) | ❌ |
| `MISTRAL_API_KEY` et autres clés du registre IA | Diagnostic local `python scripts/ops.py ai` seulement | ❌ |

Le périmètre sportif ne se recopie pas ici : ligues retirées dans
`core/odds_api.LIGUES_RETIREES`, ligues suspendues (la NBA depuis le
2026-12-04) dans `core/odds_api.LIGUES_SUSPENDUES`, sports retirés dans
`core/constants.RETIRED_SPORTS`, motifs opérateur dans
`meta.perimetre_ligues_exclues`. Le rapport
[`reports/refonte_scope_2026-08.md`](reports/refonte_scope_2026-08.md) est un
document DATÉ du 2026-08-22 (périmètre, budget et crons d'alors), non tenu à
jour ; les crons actuels sont dans
[`docs/systeme_de_scan.md`](docs/systeme_de_scan.md).

### Obtenir les Clés API

1. **The-Odds API** — [the-odds-api.com](https://the-odds-api.com/) (500 crédits/mois/clé ; le moteur tient un pool de comptes, rythmé jusqu'à la recharge du 1er du mois)
2. **odds-api.io** — [odds-api.io](https://odds-api.io/) (api-sports retirée le 2026-09-03 : deux comptes gratuits suspendus)
3. **Supabase** — [supabase.com](https://supabase.com/) (Plan gratuit)
4. **Telegram** — bot créé par [@BotFather](https://t.me/BotFather), chat_id par [@userinfobot](https://t.me/userinfobot)
5. **TheSportsDB** (optionnel) — [thesportsdb.com](https://www.thesportsdb.com/) (compte Patreon)
6. **Bzzoiro Sports Data** (optionnel, Wiz) — clé `BSD_API_KEY` posée dans `app_secrets`
7. **Fournisseurs IA** (optionnel, diagnostic seulement) — voir `.env.example`

---

## 📡 API Endpoints

### Pages (Dashboard Flask)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Dashboard — signaux actifs |
| `/system` | GET | Calculateur de paris système (gabarit sans donnée, pré-rempli par `/api/signals`) |
| `/wiz` | GET | Compteur de Wiz et paris à venir expliqués |
| `/performance` | GET | Rapport de performance (`ai_learning_ledger`) |
| `/ledger` | GET | Performance par sport, historique CLV (servie, hors menus — décision opérateur) |
| `/audit` | GET | Edge par sport, seuils dynamiques, signaux récents (servie, hors menus) |

### API et fichiers

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/signals` | GET | Signaux actifs **encore jouables** — coup d'envoi non passé (`?all=1` pour la liste brute, diagnostic) |
| `/api/scan` | POST | Demander un scan PAIM — pose le flag `meta.scan_request`, ramassé par `scan.yml` à chaque tick (≤ ~1 h). **Limitée à 3 demandes / 5 min par IP** ; un jeton d'admin en dispense |
| `/api/audit/run` | POST | Déclencher `audit.yml` — **jeton d'admin requis** (`X-Predator-Token`), voir ci-dessous |
| `/api/health` | GET | Santé du **dashboard** (aucun appel à Supabase — reste utilisable base injoignable) |
| `/manifest.json` | GET | Manifeste PWA |
| `/favicon.ico` | GET | Icône |

Toutes les routes sont définies dans [`api/index.py`](api/index.py) — c'est
la seule source de vérité ; `tests/test_documentation.py` compare ces deux
tables aux `@app.route` du fichier.

#### Route d'administration — `DASHBOARD_ADMIN_TOKEN`

`/api/audit/run` était **ouverte à tout Internet** jusqu'au 2026-08-22 : un
POST anonyme déclenchait `audit.yml`, soit 45 minutes de runner et le
settlement — sans authentification, sans cooldown, sans limite de débit, sur
une URL Vercel publique. Aucune interface du dépôt ne l'appelait ; elle
n'était connue que de cette table.

Elle exige désormais un jeton, et elle **échoue fermé** : sans
`DASHBOARD_ADMIN_TOKEN` configuré sur le déploiement, elle refuse tout.

```bash
# Générer un jeton, puis le poser sur Vercel (Settings → Environment Variables)
python -c "import secrets; print(secrets.token_urlsafe(32))"

curl -X POST https://<déploiement>/api/audit/run \
     -H "X-Predator-Token: $DASHBOARD_ADMIN_TOKEN"
```

**Le jeton passe UNIQUEMENT par l'en-tête.** La forme `?token=…`, admise
jusqu'au 2026-08-27 « pour un curl d'opérateur », est désormais **refusée
même avec le bon jeton** : une URL est écrite en clair dans les logs d'accès
Vercel, ceux du proxy, l'historique du shell, l'en-tête `Referer` envoyé à
tout tiers et l'historique du navigateur — et ces journaux survivent au
jeton, une rotation ne les efface pas. Un `curl` qui l'utilisait encore
recevra un 401 ; le log du déploiement en donne la raison.

Les chemins normaux restent le cron de `audit.yml` (toutes les 3 h) et le
`workflow_dispatch` depuis l'interface GitHub ; cette route n'est qu'un
raccourci d'opérateur.

#### Le dashboard n'a plus de clé d'écriture — `SUPABASE_SERVICE_KEY` RETIRÉE

Depuis le 2026-08-27, `api/index.py` n'écrit plus rien. `/api/scan`, sa seule
écriture, passe par `demander_scan()` — une fonction Postgres `security
definer` appelable avec la clé de LECTURE, qui porte elle-même le cooldown et
la limite de débit (`sql/migrate_v10_9_scan_request_rpc.sql`).

Tant que `SUPABASE_SERVICE_KEY` restait posée sur Vercel, une faille de la
fonction publique donnait les pleins pouvoirs sur `signals`,
`ai_learning_ledger`, `meta` et `app_secrets`. Elle n'y a plus aucun usage.

**FAIT le 2026-08-27.** Le déploiement ne porte plus que ces QUATRE
credentials — les seuls secrets que le code du dashboard lit :

| Variable | Rôle |
|---|---|
| `SUPABASE_URL` | lecture |
| `SUPABASE_KEY` | clé anon, LECTURE SEULE — l'écriture passe par `demander_scan()` |
| `DASHBOARD_ADMIN_TOKEN` | `/api/audit/run` |
| `GITHUB_PAT` | `/api/audit/run` déclenche `audit.yml` |

Le code lit aussi des réglages sans secret, à défaut sûr :
`PERF_MONTHS_SHOWN` et `PERF_START_MONTH` (`core/perf_view.py`),
`CALIBRATION_EPOCH` (`core/learning_layer.py`), `PORT` (lancement local).

Onze variables ont été retirées le même jour, dont `SUPABASE_SERVICE_KEY`.
Les autres n'avaient JAMAIS servi au dashboard : `GROQ_API_KEY`,
`GEMINI_API_KEY`, `ODDS_API_KEY`, `NEWS_API_KEY`, `TELEGRAM_BOT_TOKEN`,
`TELEGRAM_CHAT_ID`, `POSTGRES_URL`, `POSTGRES_PRISMA_URL`,
`POSTGRES_URL_NON_POOLING`, `POSTGRES_PASSWORD`. Le dashboard ne parle qu'à
Supabase (et à l'API GitHub pour `/api/audit/run`) : ni IA, ni source de
cotes, ni Telegram, ni Postgres en direct. Un secret posé là où il ne sert
pas n'est pas une commodité, c'est de l'exposition.

Ces clés restent intactes là où elles servent (secrets GitHub Actions pour le
pipeline, `app_secrets` pour les sources) : seule la copie Vercel a disparu.
`POSTGRES_*` était injecté par l'intégration Vercel↔Supabase et peut y être
réintroduit par une resynchronisation — à revérifier après toute manipulation
de l'intégration.

**Si l'opération est à refaire, l'ORDRE compte** : appliquer la migration,
DÉPLOYER le nouveau code, vérifier `/api/scan`, et seulement ensuite retirer
la clé. L'inverse casse la route entre les deux étapes. Un changement de
variable n'agit qu'au déploiement suivant —
`python scripts/ops.py vercel redeploy`.

Vérifié en production après retrait, le 2026-08-27 : `/api/health` à
`db_configured: true`, toutes les pages d'alors en 200, `POST /api/scan` →
`queued` (donc la fonction Postgres suffit, sans aucune clé d'écriture),
`POST /api/audit/run` sans jeton → 401.

---

## 📁 Structure du Projet

```
predator/
├── api/
│   ├── index.py             # Flask — les 6 pages + l'API. DASHBOARD_VERSION y vit.
│   └── static/              # CSS écrit à la main, icônes PWA, manifest.json, favicon.ico,
│                            # system.js + system.css compilés, vendor/ (React vendorisé)
├── assets/system.jsx        # Source de /system — compilée par scripts/build_system.py
├── core/
│   │  ── Sources de cotes ────────────────────────────────────────────
│   ├── odds_api.py          # Tier 1 — The Odds API, POOL de clés, LIGUES_RETIREES / LIGUES_SUSPENDUES
│   ├── odds_api_io.py       # Tier 2 — odds-api.io (books soft d'exécution)
│   ├── matchbook.py         # Exchange sharp, sans clé
│   ├── smarkets.py          # Exchange en comblement, scans standard seulement
│   ├── titan007.py          # Cotes soft ET sharp, ligues de football peu couvertes ailleurs
│   ├── harvester.py         # Orchestration de la collecte + appariement
│   ├── free_sources.py      # Consensus Kalshi/Polymarket — mesure seule, appelé EN DERNIER par harvester
│   ├── prediction_markets.py# Kalshi / Polymarket — rôle consensus
│   ├── source_adapter.py    # Cadre commun : appariement temps+ligue+STRUCTURE, divergence en POINTS
│   ├── exchange_match.py    # Appariement des marchés d'exchange
│   ├── execution_books.py   # Books d'exécution : line shopping à ligne égale, book d'origine par prix
│   ├── net.py               # Proxy par source (FREE_SOURCES_PROXY / <SOURCE>_PROXY)
│   │  ── Moteur de signaux ───────────────────────────────────────────
│   ├── math_engine.py       # Devig (multiplicative, power, Shin : médiane), calc_dnb, to_binary
│   ├── paim_engine.py       # compute_alpha, consensus, strict_team_match
│   ├── match_reel.py        # « Le même match réel » : une définition, moteur + dashboard
│   ├── constants.py         # Source unique : seuils, KELLY_FRACTION, TAX_RATE, EXECUTION_BOOKS, RETIRED_SPORTS
│   ├── scan_windows.py      # Fenêtres favorables (UTC) + politique de dépense OddsAPI
│   ├── risk_manager.py      # Exposition (mesure), drawdown, disjoncteurs (global et par sport)
│   ├── tax_engine.py        # Fiscalité sur le gain net, fraction de Kelly
│   ├── monte_carlo.py       # Simulation de trajectoires
│   │  ── Règlement & apprentissage ───────────────────────────────────
│   ├── settlement.py        # Résultat réel du match → WIN/LOSS/PUSH
│   ├── score_sources.py     # Scores structurés (MLB, ESPN, Euroleague, LiveScore, 365scores, TheSportsDB) — 0 IA
│   ├── audit_engine.py      # Pipeline settlement + CLV (run_audit.py)
│   ├── relance_expires.py   # Relance des expirés à chaque audit
│   ├── closing_line.py      # Capture de la ligne de clôture → CLV
│   ├── learning_layer.py    # Seuils d'edge par sport (appliqués) + verdicts (loggés)
│   ├── points_cloture.py    # Points pris sur la clôture (ops.py nba), lecture seule
│   ├── marche_ligues.py     # Lecture du marché par ligue (ops.py marche), consultative
│   ├── mesure_books.py      # Mesure des books candidats (ops.py candidats)
│   ├── revues.py            # Dates de contrôle dérivées du code (ops.py revues)
│   ├── stats_utils.py       # Brier, Wilson, point mort, bucketisation
│   ├── perf_view.py         # Filtrage des lignes de /performance
│   │  ── Wiz (avis sans IA) ──────────────────────────────────────────
│   ├── wiz_engine.py        # Couleur d'un pari envoyé
│   ├── wiz_sources.py       # Lectures de Wiz (budgets wiz_*)
│   ├── wiz_view.py          # Phrases de la page /wiz
│   │  ── Couche IA (sans consommateur dans le pipeline) ──────────────
│   ├── ai_router.py         # Registre, lanes, disjoncteur, budgets — sert `ops.py ai`
│   ├── ai_search.py         # Façade de complétion IA (délègue au routeur)
│   │  ── Infrastructure ──────────────────────────────────────────────
│   ├── daily_quota.py       # Comptage des budgets journaliers
│   ├── run_contract.py      # Un run qui n'a pas fait son travail sort en ÉCHEC
│   ├── telegram_bilan.py    # Résultats d'audit et bilan de la veille
│   ├── meta_retention.py    # Purge des clés datées de `meta`
│   ├── db.py                # Source unique des clients Supabase (lecture vs écriture)
│   └── secret_store.py      # Table `app_secrets` — BAT os.environ
├── templates/               # index / ledger / audit / performance / system / wiz
├── sql/                     # Migrations Supabase — `ops.py supabase migrate <f>` ou à la main, rien ne les rejoue
├── tests/                   # pytest — voir AUDIT.md pour la carte des invariants testés
├── docs/                    # systeme_de_scan.md, actions_operateur.md, vercel_environnement_production.md
├── reports/                 # Rapports datés (non tenus à jour)
├── .github/workflows/       # 6 workflows — tout le calcul tourne ici
├── .claude/                 # Règles, hooks, skills et agents de Claude Code
├── run_engine.py            # Scan complet : collecte, purge, émission
├── run_audit.py             # Settlement + CLV
├── run_closing_line.py      # Capture des lignes de clôture
├── run_wiz.py               # Wiz : job `wiz` de closing_line.yml (toutes les 20 min)
├── run_rapport.py           # Alertes techniques (toutes les 2 h, silence sinon)
├── run_monte_carlo.py       # Simulation
├── scripts/
│   ├── ops.py               # Piloter Supabase/Vercel/secrets (doctor, status, revues, watchdog, ai…)
│   ├── ci_env.py            # Quels secrets atteignent quel job (blocs env: générés)
│   ├── ci_scan_mode.py      # Quel cron donne quel mode de scan
│   ├── build_system.py      # Compile assets/system.jsx
│   ├── weekly_report.py     # Rapport hebdo de vérité (lundi 07:00 UTC)
│   ├── rotate_odds_key.py   # Gestion du pool de clés OddsAPI
│   ├── odds_api_io_books.py # Books posés sur le compte odds-api.io
│   ├── deploy_watchdog_worker.py     # Déploie le chien de garde Cloudflare
│   ├── cloudflare_watchdog_worker.js # Le Worker chien de garde (toutes les 10 min)
│   ├── replay_ledger_executable.py   # Rejeu du ledger au prix exécutable (lecture seule)
│   ├── etude_biais_cloture.py        # Étude des biais de clôture, hors pipeline
│   ├── backfill_expired_results.py   # Rattrapage des `expired` dont le score a été retrouvé à la main
│   ├── mcp_supabase.sh      # Lance le serveur MCP Supabase épinglé, en lecture seule
│   └── …                    # calibration_report, rank_sports, etude_forme
├── requirements.txt         # Dépendances verrouillées au ==
├── requirements-dev.txt     # Outils de test, verrouillés au ==
├── CLAUDE.md                # Consignes et règles dures
├── INCIDENTS.md             # Ce qui a déjà cassé, et pourquoi
├── AUDIT.md                 # Invariants → tests gardiens
├── .python-version          # 3.12 — APPARTIENT À VERCEL, ne PAS aligner sur les workflows
└── vercel.json              # Déploiement Vercel (importe api.index:app)
```

Les automatisations (scans, audit, rapport, Wiz) sont pilotées par les workflows GitHub Actions dans [`.github/workflows/`](.github/workflows/), pas par les fichiers `main.py`/`config.py` d'une ancienne version de ce README.

---

## 🎯 Résultats réels

> ⚠️ Cette section annonçait un « Système 7/9 » : *9 signaux par cycle de 8 h,
> 7 wins minimum, 90,2 % de réussite historique, +100 % de ROI mensuel*.
> **Aucun de ces quatre chiffres n'était vrai, et le mécanisme lui-même
> n'existe nulle part dans le code** — `7/9`, `MIN_WINS`, « 9 signaux » : zéro
> occurrence. Il n'y a ni cycle de 8 h, ni quota de 9 signaux, ni seuil de
> 7 wins. Le portefeuille est équilibré par quota de sport (`SPORT_QUOTA` et
> `_portfolio_balance` dans [`run_engine.py`](run_engine.py)), pas par un
> compte de paris gagnants.

Les résultats à jour ne se recopient pas ici : ils se lisent sur
`/performance` (avec l'intervalle de Wilson et le point mort de chaque
taux) et dans le rapport hebdo du lundi (`scripts/weekly_report.py`).

### Mesure du 2026-09-09 (datée, non tenue à jour)

Mesuré en base le **2026-09-09** sur `ai_learning_ledger`, paris
RECOMMANDÉS seulement (les fantômes — signaux à moins de 2 h du coup
d'envoi, mesurés mais jamais envoyés — n'y sont pas : les compter jugerait
le système sur des paris que personne n'a joués) :

| | annoncé à l'époque | mesuré le 2026-09-09 |
|---|---|---|
| Taux de réussite | 90,2 % | **63,2 %** (103 W / 60 L sur 200 réglés) |
| ROI | +100 % / mois | **+7,3 unités** à mise plate, pondéré Kelly |

Et le taux nu ne suffisait pas à conclure, dans un sens comme dans l'autre :

- intervalle de Wilson à 95 % : la borne basse restait **sous le point mort**
  de 59 % (cote moyenne du portefeuille) ;
- **le système n'était pas prouvé rentable** — il n'était pas prouvé perdant
  non plus. 200 paris ne tranchent pas.
- CLV réel moyen **+3,77 %** sur 68 lignes capturées : le marché confirmait
  la direction, ce qu'un taux de réussite seul ne dit pas.

⚠️ Le ledger mélange DEUX moteurs. Les phases A1 et A6 (2026-08-27) ont
corrigé le prix retenu (exécutable, non dévigorisé) et la ligne comparée
(même handicap des deux côtés). Ne pas recalculer un seuil sur les lignes
antérieures : elles décrivent une distribution que le moteur ne produit plus
(`core/learning_layer.post_correction_rows` applique cette coupe).

Rejouer le ledger au prix exécutable : `python scripts/replay_ledger_executable.py`
(lecture seule).

### 💰 Dimensionnement des mises

Kelly **fractionnaire, et la fraction dépend du sport** — elle vit dans
`KELLY_FRACTION` ([`core/constants.py`](core/constants.py)), seule source de
vérité ; ce README ne la recopie pas (le défaut d'un sport absent de la
table est dans `run_engine.py`). Depuis le 2026-09-09 (décision opérateur :
« ne plus proposer de mise »), la fraction reste CALCULÉE — colonne
`signals.kelly_pct`, elle refuse un signal qu'on ne miserait pas et pondère
le ROI du ledger — mais aucun montant ni pourcentage de mise n'est affiché.

> ⚠️ Ce README a annoncé **« Kelly 25% »** jusqu'au 2026-08-22, avec la
> formule `Mise = Bankroll × (Edge / Odds) × 0.25`, puis une table de
> fractions recopiée qui a divergé de la constante sur chaque ligne. Sur un
> système de mise, un chiffre de documentation faux ne fait pas perdre du
> temps, il fait perdre de l'argent.

---

## 🛡 Gestion des risques

Ce qui existe réellement dans [`core/risk_manager.py`](core/risk_manager.py) :

- **Exposition** — `get_current_exposure()` reste comme MESURE ; depuis le
  retrait des mises proposées (2026-09-09), plus rien ne dimensionne un
  signal avec, et aucun plafond d'exposition n'est appliqué.
- **Disjoncteur sur drawdown glissant** — `DRAWDOWN_LIMIT_PCT` sur les
  `DRAWDOWN_WINDOW_N` derniers paris RECOMMANDÉS tranchés (WIN/LOSS,
  fantômes exclus). Au-delà, l'annonce Telegram s'arrête
  (`check_circuit_breaker`, appelé au scan) ; le scan, le règlement et
  l'apprentissage continuent.
- **Disjoncteur par sport** — le même mécanisme, isolé sport par sport : un
  sport qui dérape ne coupe pas les autres.
- **Reprise MANUELLE uniquement** — `resume_emission()` est le seul chemin de
  redémarrage. Un disjoncteur qui se réarme tout seul n'est pas un
  disjoncteur.
- **Verdicts de promotion/retrait par sport** — calculés par
  [`core/learning_layer.py`](core/learning_layer.py) (≥ 30 paris réglés,
  Wilson vs rentabilité), **loggés et jamais appliqués automatiquement**.

> Les rubriques « Max Drawdown 15 % (hard stop) » et « Stop Loss dynamique
> selon volatilité » ont été retirées le 2026-08-22 : aucune constante ni
> aucun code ne les implémentait.

### Mesure de la performance

Il n'y a pas de tableau de « valeurs cibles » dans ce dépôt, et celui qui
figurait ici (Win Rate > 65 %, Sharpe > 2.0, Sortino > 2.5, Profit Factor
> 2.0) n'était calculé nulle part — ni Sortino ni Profit Factor n'existent
dans le code, et `sharpe` n'apparaît que dans un commentaire. Ce qui est
réellement mesuré, et où :

| Mesure | Où | Rôle |
|---|---|---|
| **CLV** | `core/closing_line.py`, `/ledger`, `/audit` | le juge de paix : battre la ligne de clôture |
| **Score de Brier** | `core/stats_utils.py`, table `brier_scores`, rapport hebdo | calibration des probabilités émises |
| **Drawdown glissant** | `core/risk_manager.py` | déclenche le disjoncteur |
| **WIN/LOSS/PUSH, ROI** | `ai_learning_ledger`, `/performance` | résultat réalisé |
| **Seuils d'edge appris** | `core/learning_layer.py`, `meta.threshold_<sport>`, défauts `SPORT_DEFAULTS` | appliqués au scan, par sport |

---

## 📊 Technologies

### Backend
- **Deux interpréteurs, subis et non choisis.** `.python-version` et
  `vercel.json` disent **3.12** ; les 6 workflows, l'action
  `.github/actions/setup` et le dev local disent **3.11**. Ce n'est pas une
  dérive à corriger : l'image de build Vercel n'embarque pas 3.11, et
  « aligner » `.python-version` sur 3.11 casse le déploiement et laisse la
  production sur le commit précédent — vécu le 2026-08-22. Le code doit
  rester compatible avec les deux. Gardé par
  `tests/test_workflow_secrets.py`. Aucun build.
- **Flask + Jinja** — dashboard, servi en serverless sur Vercel
- **Supabase** (PostgreSQL) — seul état persistant
- **Routeur IA maison** ([`core/ai_router.py`](core/ai_router.py)) — 9
  fournisseurs enregistrés, 7 utilisables en production ; aucun modèle codé
  en dur. Sans consommateur dans le pipeline : il ne sert que
  `python scripts/ops.py ai`.

### Frontend
- **Aucun framework, aucun bundler** — Jinja, CSS écrit à la main
  ([`api/static/css/predator.css`](api/static/css/predator.css)), JavaScript
  inline. Pas de `node_modules` dans le dépôt.
- **`/system` est compilée une fois, ici** — la page est du JSX
  (`assets/system.jsx`) compilé par `python scripts/build_system.py` en
  `api/static/js/system.js` + `api/static/css/system.css` (Babel 8.0.4 en
  local, Tailwind CLI 3.4.17 ; empreinte de la source en tête de chaque
  sortie, gardien `tests/test_system_build.py`). React et React-DOM sont
  vendorisés (`api/static/js/vendor/`, SRI vérifié au téléchargement) :
  plus aucun script distant, plus de transpilation dans le téléphone
  (jusqu'au 2026-09-09 : Babel 2,9 Mo + Tailwind « play » 398 Ko à
  chaque visite). Les autres pages n'en dépendent pas.

> « Chart.js — Graphiques financiers » figurait ici : le dépôt ne contient
> aucune bibliothèque de graphiques. « BetterStack — Log monitoring » aussi :
> les variables `BETTERSTACK_*` ne sont lues par aucun fichier (elles sont
> conservées dans `.env.example` avec une mention *UNUSED* explicite).

### DevOps
- **GitHub Actions** — 6 workflows (`scan`, `audit`, `closing_line`,
  `reports`, `tools`, `ci`) ; tout le calcul y tourne. `scan.yml` n'a que
  DEUX modes depuis le 2026-09-03 — `standard` (8 scans complets/jour) et
  `reprice` (tick horaire gratuit) — déduits du cron qui a tiré
  ([`scripts/ci_scan_mode.py`](scripts/ci_scan_mode.py)). L'audit
  (`audit.yml`) tourne toutes les 3 h (`core.constants.AUDIT_INTERVAL_H`),
  la ligne de clôture et le job `wiz` (`closing_line.yml`) toutes les 20 min.
  Les heures planifiées ne sont pas celles que GitHub livre : c'est le chien
  de garde Cloudflare (`scripts/cloudflare_watchdog_worker.js`, toutes les
  10 min) qui tient l'horloge réelle. Explication pour l'opérateur :
  [`docs/systeme_de_scan.md`](docs/systeme_de_scan.md).
- **Vercel** — le dashboard N'EST PAS déployé par le push lui-même : le
  déploiement Git est désactivé dans `vercel.json`
  (`git.deploymentEnabled.main: false`) et c'est le job `deploy` de `ci.yml`
  qui pousse, en CLI, APRÈS une suite verte. Sans cette désactivation le
  `needs: test` ne protégerait rien : chaque commit partait deux fois, par
  la voie Git et par la CLI, en course.
- **pytest** — la suite doit rester à 0 échec ; **pyflakes** propre

---

## 🤝 Contribution

1. Fork le repository
2. Créer une branche feature (`git checkout -b feature/amazing`)
3. Commit les changes (`git commit -m 'Add amazing feature'`)
4. Push la branche (`git push origin feature/amazing`)
5. Ouvrir un Pull Request

---

## ⚠️ Disclaimer

> **Le trading sportif comporte des risques.** Les performances passées ne garantissent pas les résultats futurs. N'investissez que ce que vous pouvez vous permettre de perdre. Ce logiciel est fourni à titre éducatif uniquement.

---

## 📞 Contact

- **GitHub** : [ipotrading-bot/predator](https://github.com/ipotrading-bot/predator)

---

*Built with 🧠 by the PREDATOR Team — Dakar Hub*
