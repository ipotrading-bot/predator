---
name: predator-ci-env
description: Comment les secrets atteignent les workflows PREDATOR — pools de scripts/ci_env.py, blocs env: GÉNÉRÉS, modes de scan par cron. Use when touching .github/workflows/*, adding a source key to a job, or when a job seems to miss a credential.
---

# Secrets et environnements CI

## La règle mécanique

Les blocs `env:` des workflows sont **GÉNÉRÉS** par
`python scripts/ci_env.py --write`, jamais écrits à la main (règle dure
n°2), et posés **par STEP** — c'est ce qui garantit, lisiblement dans le
YAML, que le step REPRICE ne reçoit aucune clé payante. La SOURCE est la
table `POOLS` de `scripts/ci_env.py` (un pool = ce que voit un step). Le hook
`guard_workflows.sh` rappelle cette règle à tout Edit d'un bloc `env:`.

Aucun pool ne porte de clé IA (depuis le 2026-09-10 : plus aucun job ne
consomme de modèle). `AI_KEYS`, dérivé de `core.ai_router.REGISTRY`, ne sert
qu'au gardien `test_aucun_pool_ne_transmet_de_cle_ia` ; le registre reste
pour `ops.py ai`. Ajouter un fournisseur IA ne câble donc RIEN en CI.

OddsAPI est rallumé depuis le 2026-09-01 : ses clés se lisent en base
(`app_secrets.ODDS_API_KEYS`, `scripts/rotate_odds_key.py --add`) ; les
secrets `ODDS_API_KEY(S)` du pool `scan` ne sont qu'un repli, jamais requis.

⛔ Règle dure n°1 : JAMAIS l'expression `toJSON(secrets)` entre
dollar-accolades dans un workflow ni dans une action — GitHub refuse de le
faire tourner (conclusion `action_required`, ZÉRO job, motif visible
seulement sur la page HTML du run). Le hook le refuse ; le récit est dans
INCIDENTS.md, « Les blocs de secrets ».

## Procédure type (nouvelle clé pour un job)

1. Ajouter le nom de la clé au pool concerné dans `scripts/ci_env.py`
   (`POOLS`, ou la brique qu'il assemble : `RESULTS_SOURCES`, `RELAYS`…).
2. `python scripts/ci_env.py --write` — régénère les blocs de tous les
   workflows.
3. `python -m pytest tests/test_ci_env.py tests/test_workflow_secrets.py -q`
   — chaque bloc est comparé à son pool, tout secret nommé hors bloc généré
   échoue.
4. Poser la VALEUR du secret côté GitHub (Settings → Secrets → Actions ;
   le jeton d'un Codespace rend 403 sur cette API) — le câblage sans valeur
   est inoffensif mais inerte. Une clé qui peut vivre en base
   (`app_secrets`) n'a pas besoin de secret GitHub.

## Le mode d'un tick de scan

`scripts/ci_scan_mode.py::CRON_MODES` déduit le mode (`standard` ou
`reprice` — deux modes depuis le 2026-09-03) du cron qui a tiré ; `MODE_ENV`
pose `ODDS_API=1` pour standard et `REPRICE=1` pour reprice.
Un cron ajouté à `scan.yml` sans sa ligne fait échouer le run ET le test
(`test_la_table_cron_mode_est_exactement_les_crons_de_scan_yml`).

Qui reçoit quoi, en un coup d'œil :
`python scripts/ci_env.py --pool <pool> --render` imprime le bloc d'un pool
(pools : `scan`, `closing`, `settlement`, `reprice`, `readonly`, `wiz`).
