-- ============================================================================
-- migrate_v10_29_meta_ligues_retirees.sql — LES HORODATAGES D'ACHAT DES
-- LIGUES RETIRÉES (2026-12-13)
--
-- POURQUOI. Suite du ménage du 2026-12-13 (instruction opérateur : « fais
-- aussi le nettoyage de tout ce qui ne travaille pas réellement »).
-- `meta.scan_paid_<ligue>` (dernier achat OddsAPI) et
-- `meta.oddsapi_exec_<ligue>` (part exécutable au dernier achat) ne sont lus
-- que par run_engine.py, POUR LA LIGUE QU'IL S'APPRÊTE À ACHETER. Une ligue de
-- `core.odds_api.LIGUES_RETIREES` n'est plus jamais achetée : ses deux clés ne
-- sont plus lues par rien.
--
-- CE QUI PART : les 13 clés des 9 ligues retirées (décisions opérateur
-- consignées dans LIGUES_RETIREES) — NCAAF, KBO, MLB, NPB, WNBA, boxe,
-- Primera División argentine, Série A et Série B brésiliennes.
--
-- CE QUI RESTE : la NBA (`basketball_nba`) est SUSPENDUE, pas retirée
-- (LIGUES_SUSPENDUES, réactivation à demander le 2027-01-02) : ses clés
-- restent. Aucune autre clé, aucune ligne de résultats.
--
-- Si une ligue retirée revenait un jour, l'absence de clé veut dire « jamais
-- achetée » : le premier scan l'achète, comme une ligue neuve.
--
-- Sauvegarde prise avant l'application, hors base et hors dépôt :
--   ~/predator_sauvegardes/2026-12-13_menage_orphelins/meta_ligues_retirees.json
-- RESTAURATION : réinsérer ces lignes (json_populate_recordset sur `meta`).
-- Idempotente.
-- ============================================================================

BEGIN;

DELETE FROM public.meta
 WHERE key IN ('scan_paid_americanfootball_ncaaf',
               'scan_paid_baseball_kbo',
               'scan_paid_baseball_mlb',
               'scan_paid_baseball_npb',
               'scan_paid_basketball_wnba',
               'scan_paid_boxing_boxing',
               'scan_paid_soccer_argentina_primera_division',
               'scan_paid_soccer_brazil_campeonato',
               'scan_paid_soccer_brazil_serie_b',
               'oddsapi_exec_americanfootball_ncaaf',
               'oddsapi_exec_soccer_argentina_primera_division',
               'oddsapi_exec_soccer_brazil_campeonato',
               'oddsapi_exec_soccer_brazil_serie_b');

COMMIT;

-- SELECT TÉMOIN : 0 ligne quand appliquée.
-- SELECT key FROM public.meta
--  WHERE key ~ '^(scan_paid|oddsapi_exec)_(americanfootball_ncaaf|baseball_(kbo|mlb|npb)|basketball_wnba|boxing_boxing|soccer_(argentina_primera_division|brazil_campeonato|brazil_serie_b))$';
-- Et la NBA garde les siennes :
-- SELECT key FROM public.meta WHERE key LIKE '%basketball_nba';
