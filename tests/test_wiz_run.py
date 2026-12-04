"""
tests/test_wiz_run.py — Wiz ne perturbe RIEN (run_wiz.py, son job, sa table).

Le principe posé avec l'opérateur le 2026-12-04 — « sans perturber le
fonctionnement actuel » — tenu par des gardiens :
  - aucun module d'émission, de règlement, d'apprentissage ou d'envoi
    n'importe Wiz (liste DÉRIVÉE du dépôt, règle 6) ;
  - Wiz n'écrit que la table `wiz_avis` ; il LIT `signals`, par les colonnes
    du coupon ;
  - son job tourne hors du verrou d'écriture des paris, ne peut pas rougir
    le workflow, et ne reçoit que Supabase ;
  - une couleur posée est figée ; un run qui étudie sans rien écrire échoue.
Tests purs (aucune base : un faux client note ce qu'on lui demande).
"""
import ast
import pathlib
import re
from datetime import datetime, timedelta, timezone

import pytest

import run_wiz
from core import constants as C
from core import wiz_sources

RACINE = pathlib.Path(__file__).resolve().parent.parent
MAINTENANT = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
FICHIERS_WIZ = ("run_wiz.py", "core/wiz_engine.py", "core/wiz_sources.py")


def _sig(ident=1, sport="soccer", dans_h=6.0, match="Brentford vs Manchester City", **plus):
    return {"id": ident, "match": match, "sport": sport, "league": "Premier League",
            "market_key": "h2h", "selection_name": "Brentford", "xbet_odd": 2.1,
            "match_time": (MAINTENANT + timedelta(hours=dans_h)).isoformat(), **plus}


def _importe_wiz(chemin: pathlib.Path) -> bool:
    arbre = ast.parse(chemin.read_text(encoding="utf-8"))
    for n in ast.walk(arbre):
        if isinstance(n, ast.Import) and any("wiz" in a.name for a in n.names):
            return True
        if isinstance(n, ast.ImportFrom) and ("wiz" in (n.module or "")
                                              or any("wiz" in a.name for a in n.names)):
            return True
    return False


class TestPersonneNeDependDeWiz:
    def test_aucun_module_du_pipeline_nimporte_wiz(self):
        """Tout `core/`, tous les points d'entrée `run_*.py` et tous les
        scripts — sauf Wiz lui-même et l'outil de mesure `ops.py`. Le
        dashboard (api/) est le seul lecteur."""
        fichiers = [f for f in list((RACINE / "core").glob("*.py")) + list(RACINE.glob("run_*.py"))
                    + list((RACINE / "scripts").glob("*.py"))
                    if not f.name.startswith("wiz_") and f.name not in ("run_wiz.py", "ops.py")]
        assert len(fichiers) > 30, "le motif de ce gardien a changé ?"
        assert [str(f.relative_to(RACINE)) for f in fichiers if _importe_wiz(f)] == []

    def test_le_moteur_demission_ne_nomme_pas_la_table(self):
        for fichier in ("run_engine.py", "core/audit_engine.py", "core/settlement.py",
                        "core/learning_layer.py", "run_closing_line.py"):
            assert run_wiz.TABLE not in (RACINE / fichier).read_text(encoding="utf-8"), fichier


class TestCeQueWizLitEtEcrit:
    def test_il_ne_lit_du_pari_que_le_coupon(self):
        assert run_wiz.COLONNES_SIGNAL == ("id, match, sport, league, market_key, selection_name, "
                                           "xbet_odd, match_time")
        source = (RACINE / "run_wiz.py").read_text(encoding="utf-8")
        assert 'select("*")' not in source and "select('*')" not in source

    @pytest.mark.parametrize("fichier", FICHIERS_WIZ)
    def test_il_necrit_que_sa_table(self, fichier):
        source = (RACINE / fichier).read_text(encoding="utf-8")
        tables = set(re.findall(r"""\.table\(\s*["']?(\w+)""", source))
        assert tables <= {"signals", "TABLE"}, tables
        for ecriture in ("insert", "update", "upsert", "delete"):
            assert not re.search(rf"""table\(\s*["']signals["']\s*\)[^\n]*\.{ecriture}\(""", source)
        for interdite in ("ai_learning_ledger", "signals_archive", "app_secrets", "scanner_state"):
            assert interdite not in source, interdite
        assert ".delete(" not in source and ".rpc(" not in source

    def test_les_ecritures_passent_toutes_par_une_fonction(self):
        arbre = ast.parse((RACINE / "run_wiz.py").read_text(encoding="utf-8"))
        ecrivains = {f.name for f in ast.walk(arbre) if isinstance(f, ast.FunctionDef)
                     for n in ast.walk(f) if isinstance(n, ast.Attribute)
                     and n.attr in ("insert", "update", "upsert")}
        assert ecrivains == {"_ecrire"}


class _Requete:
    def __init__(self, base, table):
        self.base, self.table, self.ops = base, table, []

    def __getattr__(self, nom):
        def appel(*args, **_kw):
            self.ops.append((nom, args))
            return self
        return appel

    def execute(self):
        self.base.journal.append((self.table, self.ops))
        noms = [o[0] for o in self.ops]
        if self.base.casse and self.table == run_wiz.TABLE and ("insert" in noms or "update" in noms):
            raise RuntimeError('relation "wiz_avis" does not exist')
        if "select" in noms:
            return type("R", (), {"data": self.base.lectures.get(self.table, [])})()
        return type("R", (), {"data": []})()


class _Base:
    def __init__(self, lectures, casse=False):
        self.lectures, self.casse, self.journal = lectures, casse, []

    def table(self, nom):
        return _Requete(self, nom)

    def ecritures(self):
        return [(t, ops) for t, ops in self.journal if any(o[0] in ("insert", "update") for o in ops)]


@pytest.fixture
def monde(monkeypatch):
    """Un run complet sans réseau ni base : faits fixes, faux client."""
    def poser(signaux, avis=(), faits=None, etats=None, casse=False):
        base = _Base({"signals": list(signaux), run_wiz.TABLE: list(avis)}, casse)
        import core.db
        monkeypatch.setattr(core.db, "get_db", lambda write=False: base)
        etudies = []

        def faux_faits(sport, home, away, heure):
            etudies.append((home, away))
            return (faits if faits is not None else
                    {"absents": {"recoupe": True, "dom": [], "ext": []}}), (etats or {"365scores": "lu"})
        monkeypatch.setattr(wiz_sources, "faits_du_match", faux_faits)
        monkeypatch.setattr(run_wiz, "datetime", type("D", (datetime,), {
            "now": classmethod(lambda cls, tz=None: MAINTENANT)}))
        base.etudies = etudies
        return base
    return poser


class TestQuiEstEtudie:
    def test_les_paris_a_venir_dun_sport_couvert(self):
        signaux = [_sig(1), _sig(2, sport="tennis"), _sig(3, dans_h=-1), _sig(4, match_time="illisible")]
        signaux[3]["match_time"] = "illisible"
        assert [s["id"] for s in run_wiz.a_etudier(signaux, {}, MAINTENANT)] == [1]

    def test_une_couleur_posee_ne_se_reetudie_jamais(self):
        existants = {1: {"couleur": "rouge", "etudie_at": "2026-01-01T00:00:00+00:00", "essais": 1}}
        assert run_wiz.a_etudier([_sig(1)], existants, MAINTENANT) == []

    def test_un_pari_sans_couleur_attend_avant_detre_reetudie(self):
        recent = {1: {"couleur": None, "essais": 1,
                      "etudie_at": (MAINTENANT - timedelta(hours=C.WIZ_REESSAI_H - 1)).isoformat()}}
        ancien = {1: {"couleur": None, "essais": 1,
                      "etudie_at": (MAINTENANT - timedelta(hours=C.WIZ_REESSAI_H + 1)).isoformat()}}
        assert run_wiz.a_etudier([_sig(1)], recent, MAINTENANT) == []
        assert [s["id"] for s in run_wiz.a_etudier([_sig(1)], ancien, MAINTENANT)] == [1]

    def test_les_coups_denvoi_proches_dabord(self):
        signaux = [_sig(1, dans_h=20), _sig(2, dans_h=3), _sig(3, dans_h=9)]
        assert [s["id"] for s in run_wiz.a_etudier(signaux, {}, MAINTENANT)] == [2, 3, 1]

    def test_deux_paris_du_meme_match_partagent_leur_etude(self, monde):
        base = monde([_sig(1), _sig(2, market_key="totals_over", selection_name="Over 2.5"),
                      _sig(3, match="Arsenal vs Chelsea", selection_name="Arsenal")])
        assert run_wiz.run() == 0
        assert base.etudies == [("Brentford", "Manchester City"), ("Arsenal", "Chelsea")]
        assert len(base.ecritures()) == 3

    def test_pas_plus_de_matchs_que_le_plafond_par_run(self, monde):
        base = monde([_sig(i, match=f"Club A{i} vs Club B{i}", selection_name=f"Club A{i}")
                      for i in range(1, C.WIZ_MATCHS_PAR_RUN + 6)])
        assert run_wiz.run() == 0
        assert len(base.etudies) == C.WIZ_MATCHS_PAR_RUN


class TestLEcriture:
    def test_la_ligne_porte_le_coupon_lavis_et_les_sources(self):
        avis = {"couleur": "jaune", "score": 0, "arguments": [{"famille": "absents"}], "version": "wiz-1"}
        ligne = run_wiz.ligne_avis(_sig(7), avis, {"espn": "lu"}, 2, MAINTENANT)
        assert ligne == {"signal_id": 7, "match": "Brentford vs Manchester City",
                         "selection_name": "Brentford", "market_key": "h2h", "sport": "soccer",
                         "league": "Premier League", "match_time": _sig(7)["match_time"], "cote_vue": 2.1,
                         "couleur": "jaune", "score": 0, "arguments": [{"famille": "absents"}],
                         "sources": {"espn": "lu"}, "version": "wiz-1", "essais": 2,
                         "etudie_at": MAINTENANT.isoformat()}

    def test_un_premier_avis_est_insere(self, monde):
        base = monde([_sig(1)])
        assert run_wiz.run() == 0
        (table, ops), = base.ecritures()
        assert table == run_wiz.TABLE and ops[0][0] == "insert"
        assert ops[0][1][0]["couleur"] == "jaune" and ops[0][1][0]["essais"] == 1

    def test_une_ligne_sans_couleur_est_recrite_et_seulement_elle(self, monde):
        """Le filtre « couleur nulle » est EN BASE : deux runs qui se croisent
        ne peuvent pas écraser une couleur posée entre-temps."""
        ancien = (MAINTENANT - timedelta(hours=C.WIZ_REESSAI_H + 1)).isoformat()
        base = monde([_sig(1)], avis=[{"signal_id": 1, "couleur": None, "etudie_at": ancien, "essais": 2}])
        assert run_wiz.run() == 0
        (_table, ops), = base.ecritures()
        assert [o[0] for o in ops] == ["update", "eq", "is_"]
        assert ops[1][1] == ("signal_id", 1) and ops[2][1] == ("couleur", "null")
        assert ops[0][1][0]["essais"] == 3

    def test_a_blanc_rien_nest_ecrit(self, monde):
        base = monde([_sig(1)])
        assert run_wiz.run(a_blanc=True) == 0
        assert base.ecritures() == [] and base.etudies

    def test_rien_a_etudier_ne_coute_rien(self, monde):
        base = monde([_sig(1, sport="tennis")])
        assert run_wiz.run() == 0 and base.etudies == [] and base.ecritures() == []

    def test_inactif_il_ne_touche_a_rien(self, monde, monkeypatch):
        base = monde([_sig(1)])
        monkeypatch.setattr(C, "WIZ_ACTIF", False)
        assert run_wiz.run() == 0 and base.journal == []


class TestFinDeRun:
    def test_etudier_sans_rien_ecrire_est_un_echec(self, monde):
        """Table absente (migration non appliquée), droits retirés : le run
        ne sort pas en vert."""
        monde([_sig(1)], casse=True)
        assert run_wiz.run() == 1

    def test_des_sources_toutes_muettes_ne_sont_pas_une_contradiction(self):
        assert run_wiz.verdict(etudies=3, sources_lues=0, ecrits=0, a_blanc=False) is None
        assert run_wiz.verdict(etudies=0, sources_lues=0, ecrits=0, a_blanc=False) is None
        assert run_wiz.verdict(etudies=3, sources_lues=4, ecrits=3, a_blanc=False) is None
        assert run_wiz.verdict(etudies=3, sources_lues=4, ecrits=0, a_blanc=True) is None
        assert "0 avis écrit" in run_wiz.verdict(etudies=3, sources_lues=4, ecrits=0, a_blanc=False)

    def test_sans_base_le_run_echoue(self, monkeypatch):
        import core.db
        monkeypatch.setattr(core.db, "get_db", lambda write=False: None)
        assert run_wiz.run() == 1


class TestLeJob:
    WORKFLOW = (RACINE / ".github/workflows/closing_line.yml").read_text(encoding="utf-8")

    def _job(self) -> str:
        return self.WORKFLOW[self.WORKFLOW.index("\n  wiz:\n"):]

    def test_il_vit_hors_du_verrou_decriture_des_paris(self):
        """Le verrou `predator-signals-write` est posé au niveau du WORKFLOW
        dans scan.yml : un job Wiz y aurait retenu les scans."""
        assert "group: predator-signals-write" not in self.WORKFLOW
        for autre in (RACINE / ".github/workflows").glob("*.yml"):
            if autre.name != "closing_line.yml":
                assert "run_wiz" not in autre.read_text(encoding="utf-8"), autre.name

    def test_il_ne_peut_ni_rougir_ni_retenir_le_workflow(self):
        job = self._job()
        assert "continue-on-error: true" in job and "needs:" not in job
        assert int(re.search(r"timeout-minutes: (\d+)", job).group(1)) <= 10
        assert "run: python run_wiz.py" in job

    def test_il_ne_recoit_que_supabase(self):
        from scripts import ci_env
        assert set(ci_env.POOLS["wiz"]["passthrough"]) == set(ci_env.SUPABASE_RW)
        assert "pool: wiz" in self._job()
        assert set(re.findall(r"secrets\.(\w+)", self._job())) == set(ci_env.SUPABASE_RW)

    def test_la_capture_de_cloture_nest_pas_touchee(self):
        avant = self.WORKFLOW[:self.WORKFLOW.index("\n  wiz:\n")]
        code = "\n".join(l for l in avant.split("jobs:")[1].splitlines() if not l.lstrip().startswith("#"))
        assert "run: python run_closing_line.py" in code and "wiz" not in code.lower()


class TestLaMigration:
    SQL = (RACINE / "sql/migrate_v10_27_wiz_avis.sql").read_text(encoding="utf-8")
    CODE = "\n".join(l for l in SQL.splitlines() if not l.lstrip().startswith("--"))

    def test_le_run_nomme_la_bonne_migration(self):
        assert (RACINE / run_wiz.MIGRATION).is_file()

    def test_la_table_est_fermee_en_ecriture(self):
        assert "ALTER TABLE public.wiz_avis ENABLE ROW LEVEL SECURITY" in self.CODE
        assert "REVOKE ALL ON TABLE public.wiz_avis FROM anon, authenticated" in self.CODE
        assert "GRANT SELECT ON TABLE public.wiz_avis TO anon, authenticated" in self.CODE
        ecritures = re.findall(r"FOR (INSERT|UPDATE|DELETE|ALL)\s+TO (\w+)", self.CODE)
        assert ecritures and all(role == "service_role" for _, role in ecritures)
        assert "FOR DELETE" not in self.CODE                      # un avis ne se supprime pas (règle 9)

    def test_lavis_survit_au_pari(self):
        """Pas de clé étrangère : la purge et l'archivage des paris ne butent
        pas sur un avis et ne l'emportent pas."""
        assert "REFERENCES" not in self.CODE.upper() and "CASCADE" not in self.CODE.upper()
        assert "signal_id       bigint PRIMARY KEY" in self.CODE

    def test_elle_ne_touche_aucune_table_existante(self):
        assert "DROP" not in self.CODE.upper() and "DELETE FROM" not in self.CODE.upper()
        tables = set(re.findall(r"(?:TABLE(?: IF NOT EXISTS)?|ON) public\.(\w+)", self.CODE))
        assert tables == {"wiz_avis"}

    def test_les_colonnes_sont_celles_que_le_run_ecrit(self):
        """Règle 6 : la liste des colonnes vit dans `ligne_avis`, la
        migration la suit."""
        avis = {"couleur": None, "score": 0, "arguments": [], "version": "wiz-1"}
        colonnes = set(run_wiz.ligne_avis(_sig(1), avis, {}, 1, MAINTENANT))
        declarees = set(re.findall(r"^\s{4}(\w+)\s+(?:bigint|text|timestamptz|numeric|integer|jsonb)",
                                   self.CODE, re.MULTILINE))
        assert colonnes == declarees

    def test_seules_les_trois_couleurs_sont_admises(self):
        from core import wiz_engine
        admises = set(re.findall(r"'(\w+)'", self.CODE[self.CODE.index("CHECK"):self.CODE.index("score")]))
        assert admises == set(wiz_engine.COULEURS)
