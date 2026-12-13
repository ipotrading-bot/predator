-- ============================================================================
-- migrate_v10_28_menage_orphelins.sql — LES OBJETS QUE PLUS AUCUN CODE NE LIT
-- (2026-12-13)
--
-- POURQUOI. Instruction opérateur du 2026-12-13 : « corrige les tables sans
-- lecteur de code et vérifie supabase », puis « fais aussi le nettoyage de
-- tout ce qui ne travaille pas réellement ». Inventaire fait le jour même, en
-- lecture seule (pg_class, pg_proc, pg_index, pg_policies, pg_depend), puis
-- un grep de chaque nom dans tous les .py, .html et .js du dépôt — arbre de
-- travail ET origin/main, tests exclus. Aucun des objets ci-dessous n'a de
-- lecteur ni d'écrivain.
--
-- CE QUI PART
--   Vues (aucune donnée propre, recalculées à la volée) :
--     · monthly_performance, performance_summary — sur `signals`
--       (sql/setup_signals.sql, sql/migrate_v7_2.sql) ;
--     · win_rate_monthly — sur `ai_learning_ledger` (sql/migrate_v8_9.sql).
--     migrate_v10_24 les avait déjà repassées en security_invoker parce
--     qu'elles n'étaient « lues par AUCUN code du dépôt ».
--   Fonctions sans appelant (le code n'appelle qu'une RPC : demander_scan,
--   qui RESTE) :
--     · refresh_dashboard_stats() — rafraîchit `dashboard_stats`, une vue
--       matérialisée qui N'EXISTE PLUS : appelée, elle lèverait ;
--     · update_signal_result(uuid, smallint, numeric, numeric) — écrit des
--       colonnes d'un ancien schéma de `signals` (id uuid, outcome entier).
--   Index en double sur ai_learning_ledger :
--     · ai_learning_ledger_signal_id_uniq — définition IDENTIQUE à
--       ledger_signal_id_uniq (sql/migrate_v10_8_ledger_unique_signal.sql),
--       créé hors du dépôt (aucun fichier sql/ ne le nomme). On garde celui
--       de v10_8, que core/db.py cite. L'unicité ne change pas. Le code
--       n'utilise jamais `on_conflict="signal_id"` sur le ledger : il insère
--       et reconnaît la violation 23505 (core/db.is_unique_violation), quel
--       que soit l'index qui la lève.
--   Tables :
--     · bankroll_snapshots — 0 ligne (bankroll retirée le 2026-09-09) ;
--     · scan_logs — 0 ligne ;
--     · scanner_state — 1 ligne morte (id 1, last_index 0, 2026-05-07) ;
--     · team_aliases — 170 lignes, TOUTES `source = 'odds500'` : la source et
--       le dictionnaire core/team_aliases.py sont retirés depuis le
--       2026-09-03 (INCIDENTS.md, « odds500 : un mur anti-bot… »).
--     Leurs index et politiques RLS partent avec elles. Aucune n'est une
--     table de RÉSULTATS : la règle n°9 (archiver, jamais supprimer) ne les
--     vise pas. Les 171 lignes sont tout de même sauvegardées hors base avant
--     l'application (voir RESTAURATION).
--   Clés `meta` mortes, par liste EXACTE (sources ou mécanismes retirés) :
--     alert_api_sports_suspended, alert_system_* (2 clés de septembre),
--     learning_bases (remplacée par learning_bases_v2, qui RESTE),
--     learning_digest_quotidien, quota_web_search_results_* (4 jours de
--     novembre, recherche web retirée le 2026-11-13), sevenm_past_gids,
--     sevenm_sitemap_cursor, source_scorecard_odds500.
--     ⚠️ source_scorecard_prediction_markets est VIVANTE : elle reste.
--
-- CE QUI NE BOUGE PAS : signals, ai_learning_ledger et leurs archives,
-- brier_scores (écrite par core/learning_layer.py), app_secrets,
-- scan_request_log (lue par la RPC demander_scan), wiz_avis, toutes les
-- autres clés meta, toutes les politiques des tables conservées.
--
-- SANS CASCADE, dans une seule transaction : si un objet inconnu dépendait
-- de ce qui part, la migration ÉCHOUE entière au lieu de l'emporter.
-- Idempotente (IF EXISTS partout).
--
-- APPLICATION : `python scripts/ops.py supabase migrate
-- sql/migrate_v10_28_menage_orphelins.sql` ou à la main dans le SQL Editor.
-- ============================================================================

BEGIN;

-- 1. Vues
DROP VIEW IF EXISTS public.monthly_performance;
DROP VIEW IF EXISTS public.performance_summary;
DROP VIEW IF EXISTS public.win_rate_monthly;

-- 2. Fonctions sans appelant
DROP FUNCTION IF EXISTS public.refresh_dashboard_stats();
DROP FUNCTION IF EXISTS public.update_signal_result(uuid, smallint, numeric, numeric);

-- 3. Index en double (ledger_signal_id_uniq reste)
DROP INDEX IF EXISTS public.ai_learning_ledger_signal_id_uniq;

-- 4. Tables sans lecteur
DROP TABLE IF EXISTS public.bankroll_snapshots;
DROP TABLE IF EXISTS public.scan_logs;
DROP TABLE IF EXISTS public.scanner_state;
DROP TABLE IF EXISTS public.team_aliases;

-- 5. Clés meta mortes — liste exacte
DELETE FROM public.meta
 WHERE key IN ('alert_api_sports_suspended',
               'alert_system_ac8bd259d09f2781',
               'alert_system_cc16bbc244d9a2ea',
               'learning_bases',
               'learning_digest_quotidien',
               'quota_web_search_results_20261102',
               'quota_web_search_results_20261105',
               'quota_web_search_results_20261106',
               'quota_web_search_results_20261113',
               'sevenm_past_gids',
               'sevenm_sitemap_cursor',
               'source_scorecard_odds500');

COMMIT;

-- ── SELECT TÉMOIN : 0 ligne quand tout est appliqué ─────────────────────────
-- SELECT 'objet' AS genre, relname AS nom FROM pg_class c
--   JOIN pg_namespace n ON n.oid = c.relnamespace
--  WHERE n.nspname = 'public'
--    AND relname IN ('monthly_performance','performance_summary','win_rate_monthly',
--                    'bankroll_snapshots','scan_logs','scanner_state','team_aliases',
--                    'ai_learning_ledger_signal_id_uniq')
-- UNION ALL
-- SELECT 'fonction', proname FROM pg_proc p
--   JOIN pg_namespace n ON n.oid = p.pronamespace
--  WHERE n.nspname = 'public' AND proname IN ('refresh_dashboard_stats','update_signal_result')
-- UNION ALL
-- SELECT 'meta', key FROM public.meta
--  WHERE key ~ '^(alert_api_sports_suspended|alert_system_|learning_bases$|learning_digest_quotidien|quota_web_search_results_|sevenm_|source_scorecard_odds500)';
--
-- Et ce qui DOIT rester (1 ligne chacun) :
-- SELECT indexname FROM pg_indexes WHERE indexname = 'ledger_signal_id_uniq';
-- SELECT proname FROM pg_proc WHERE proname = 'demander_scan';
--
-- ── RESTAURATION ────────────────────────────────────────────────────────────
-- Sauvegarde prise AVANT l'application, hors base et hors dépôt :
--   ~/predator_sauvegardes/2026-12-13_menage_orphelins/
--   (team_aliases.json, scanner_state.json, meta.json, definitions.json —
--   définitions des vues et des fonctions telles que pg_get_viewdef /
--   pg_get_functiondef les rendaient).
--   · team_aliases : recréer par sql/migrate_v10_3_team_aliases.sql, puis
--     recharger le JSON (INSERT … SELECT * FROM json_populate_recordset).
--   · vues : sql/setup_signals.sql et sql/migrate_v7_2.sql (performance_*,
--     monthly_*), sql/migrate_v8_9.sql (win_rate_monthly), puis le bloc
--     security_invoker de sql/migrate_v10_24_durcissement_droits.sql.
--   · index : CREATE UNIQUE INDEX ai_learning_ledger_signal_id_uniq
--       ON public.ai_learning_ledger USING btree (signal_id)
--       WHERE (signal_id IS NOT NULL);  — inutile : ledger_signal_id_uniq
--       porte la même contrainte.
--   · fonctions, bankroll_snapshots, scan_logs, scanner_state : definitions.json.
-- ============================================================================
