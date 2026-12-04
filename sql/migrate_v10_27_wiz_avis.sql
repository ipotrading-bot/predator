-- ============================================================================
-- migrate_v10_27_wiz_avis.sql — LA TABLE DES AVIS DE WIZ (2026-12-04)
--
-- POURQUOI. Décision opérateur du 2026-12-04 : « refais la page wiz
-- améliorée » — un avis INDÉPENDANT (vert / jaune / rouge) sur chaque pari
-- envoyé, sans IA, à partir de faits lus chez des sources gratuites
-- (core/wiz_sources.py, core/wiz_engine.py, run_wiz.py). Wiz n'écrit JAMAIS
-- dans `signals` ni dans le ledger : il lui faut sa table.
--
-- CE QUE PORTE UNE LIGNE : un pari (`signal_id`), ce que Wiz en a vu au
-- moment de l'étude (match, sélection, marché, heure, cote — recopiés, pour
-- que l'avis reste lisible une fois le pari archivé ou purgé), la couleur,
-- le score, les arguments (famille, sens, poids, libellé chiffré), l'état de
-- chaque source, la version de la règle — et `faits`, les faits BRUTS de
-- chaque famille (noms des absents, décompte des votes), gardés pour rejouer
-- une autre règle.
--   - `couleur` NULL = étudié sans qu'aucune famille décisive ait pu être
--     lue : pas d'avis, le pari sera réétudié (`essais` compte les passages).
--   - une couleur posée est FIGÉE : run_wiz ne récrit que les lignes NULL.
--
-- PAS DE CLÉ ÉTRANGÈRE vers `signals`, sciemment : la purge et l'archivage
-- des paris ne doivent ni buter sur un avis ni l'emporter (règle 9 — l'avis
-- est une mesure, il survit au pari).
--
-- DROITS, sur le modèle v10_24 / v10_26 : RLS activée, lecture publique (le
-- dashboard lit avec la clé anon), écriture réservée au service_role,
-- `anon` et `authenticated` ramenés à SELECT seul — et à SELECT PAR COLONNE :
-- tout sauf `faits`. Les faits bruts viennent de sites tiers lus pour un
-- avis interne ; ils ne sont pas republiés par la clé publique (le dépôt et
-- cette clé sont publics). Conséquence voulue : `select=*` avec la clé anon
-- est REFUSÉ sur cette table — le dashboard nomme ses colonnes
-- (core/wiz_view.py::COLONNES_AVIS, gardé par tests/test_wiz_dashboard.py).
--
-- Aucune donnée existante touchée. Idempotente. RESTAURATION :
-- `DROP TABLE public.wiz_avis;` (les avis sont perdus : exporter d'abord).
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.wiz_avis (
    signal_id       bigint PRIMARY KEY,
    match           text        NOT NULL,
    selection_name  text,
    market_key      text,
    sport           text,
    league          text,
    match_time      timestamptz,
    cote_vue        numeric,
    couleur         text CHECK (couleur IS NULL OR couleur IN ('vert', 'jaune', 'rouge')),
    score           integer     NOT NULL DEFAULT 0,
    arguments       jsonb       NOT NULL DEFAULT '[]'::jsonb,
    faits           jsonb       NOT NULL DEFAULT '{}'::jsonb,
    sources         jsonb       NOT NULL DEFAULT '{}'::jsonb,
    version         text        NOT NULL,
    essais          integer     NOT NULL DEFAULT 1,
    etudie_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS wiz_avis_match_time_idx ON public.wiz_avis (match_time);
CREATE INDEX IF NOT EXISTS wiz_avis_etudie_at_idx ON public.wiz_avis (etudie_at);

ALTER TABLE public.wiz_avis ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'wiz_avis'
                      AND policyname = 'lecture_publique') THEN
        CREATE POLICY "lecture_publique" ON public.wiz_avis
            FOR SELECT USING (true);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'wiz_avis'
                      AND policyname = 'service_role_insert') THEN
        CREATE POLICY "service_role_insert" ON public.wiz_avis
            FOR INSERT TO service_role WITH CHECK (true);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                    WHERE schemaname = 'public' AND tablename = 'wiz_avis'
                      AND policyname = 'service_role_update') THEN
        CREATE POLICY "service_role_update" ON public.wiz_avis
            FOR UPDATE TO service_role USING (true) WITH CHECK (true);
    END IF;
END $$;

REVOKE ALL ON TABLE public.wiz_avis FROM anon, authenticated;
GRANT SELECT (signal_id, match, selection_name, market_key, sport, league, match_time,
              cote_vue, couleur, score, arguments, sources, version, essais, etudie_at)
    ON TABLE public.wiz_avis TO anon, authenticated;

-- Vérification
-- SELECT relrowsecurity FROM pg_class WHERE oid = 'public.wiz_avis'::regclass;      → t
-- SELECT policyname, roles, cmd FROM pg_policies WHERE tablename = 'wiz_avis';      → 3 lignes
-- SELECT a.grantee::regrole, a.privilege_type
--   FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
--  WHERE c.oid = 'public.wiz_avis'::regclass
--    AND a.grantee IN ('anon'::regrole, 'authenticated'::regrole);                  → aucune ligne
--      (plus de droit de TABLE : les droits sont par colonne)
-- SELECT column_name FROM information_schema.column_privileges
--  WHERE table_name = 'wiz_avis' AND grantee = 'anon' ORDER BY 1;                   → 15 colonnes, sans `faits`
