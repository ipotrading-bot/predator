"""Audit du 2026-12-12, zone CI / Worker / outillage — gardiens des correctifs.

- Chien de garde Cloudflare : un run ANNULÉ (le verrou `concurrency` annule
  le run en attente quand un troisième arrive — audit du 2026-12-08) ne
  compte ni dans l'âge ni pour un créneau ; un `Scan standard` échoué
  n'honore pas son créneau.
- backfill_ledger.py retiré avec son option de tools.yml et son pool.
- Outillage : devcontainer avec pytest/pyflakes, CI réveillée par les
  fichiers gardés non-Python, smoke test du dashboard sur toutes les pages,
  documentation Claude alignée sur ce qui existe.

Le JS est lu comme texte (même méthode que tests/test_watchdog_worker.py) ;
quand `node` est présent, un test l'exécute en plus contre une API GitHub
simulée (aucun réseau).
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent
WORKER_JS = RACINE / "scripts" / "cloudflare_watchdog_worker.js"
WORKER = WORKER_JS.read_text(encoding="utf-8")
WORKFLOWS = RACINE / ".github" / "workflows"


def _module(nom):
    spec = importlib.util.spec_from_file_location(
        f"_{nom}_audit_1212", RACINE / "scripts" / f"{nom}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _corps(signature: str) -> str:
    return WORKER.split(signature, 1)[1].split("\n}\n", 1)[0]


# ── Chien de garde : runs annulés et échoués ───────────────────────────

class TestRunsQuiNeComptentPas:

    def test_un_run_annule_ne_compte_pas(self):
        assert re.search(r'const compte = \(run\) => run\.conclusion !== "cancelled";', WORKER)

    def test_la_fraicheur_saute_les_runs_annules(self):
        """Avant : `workflow_runs[0]` — un audit annulé à l'instant rendait
        audit.yml « frais » pour 190 min (2026-12-08 : 356 min sans audit)."""
        corps = WORKER.split("async function tick(", 1)[1]
        assert "(data.workflow_runs || [])[0]" not in corps
        assert "relue[0]" not in corps
        assert corps.count(".find(compte)") == 2, (
            "la lecture ET la relecture doivent prendre le dernier run qui compte")
        # Une page de plus d'un run, sinon il n'y a rien à sauter.
        assert "per_page=1&" not in corps

    def test_un_creneau_n_est_honore_que_par_un_run_en_cours_ou_reussi(self):
        corps = _corps("function sertLeCreneau(")
        assert 'run.status !== "completed" || run.conclusion === "success"' in corps
        assert "if (!compte(run)) return false;" in corps
        honore = WORKER.split("const honore = (runs) =>", 1)[1].split(";\n", 1)[0]
        assert "sertLeCreneau(run, now)" in honore

    def test_la_reserve_apres_echec_egale_la_reclamation_du_creneau(self):
        """Un rattrapage parti avant l'expiration de la réclamation
        (scripts/ci_scan_mode.py) se dégraderait en `reprice` et honorerait
        le créneau sans l'avoir servi : les deux durées sont la même."""
        m = re.search(r"const RECLAMATION_MIN = (\d+);", WORKER)
        src = (RACINE / "scripts" / "ci_scan_mode.py").read_text(encoding="utf-8")
        d = re.search(r'SLOT_CLAIM_TTL_MIN = int\(os\.environ\.get\("SCAN_SLOT_CLAIM_TTL_MIN", "(\d+)"\)\)', src)
        assert m and d, "constante introuvable — le parseur ou le code a changé"
        assert int(m.group(1)) == int(d.group(1))

    def test_les_essais_echoues_d_un_creneau_sont_bornes(self):
        m = re.search(r"const ECHECS_MAX = (\d+);", WORKER)
        assert m and 1 <= int(m.group(1)) <= 3
        corps = WORKER.split("async function creneau(", 1)[1].split("\nasync function tick", 1)[0]
        assert corps.index("echecs >= ECHECS_MAX") < corps.index("/dispatches`")


_HARNAIS = r"""
import w from "./worker.mjs";
const NOW = Date.UTC(2026, 11, 12, 9, 30, 0);   // créneau dû : 09:03
Date.now = () => NOW;
const iso = (m) => new Date(NOW - m * 60000).toISOString();
const ok = (m, o = {}) => ({ name: "x", display_title: "Scan reprice", head_branch: "main",
  created_at: iso(m), updated_at: iso(m - 3), status: "completed", conclusion: "success", ...o });
const std = (cree, fini, status, conclusion) => ({ name: "Predator Scan",
  display_title: "Scan standard", head_branch: "main", created_at: iso(cree),
  updated_at: iso(fini), status, conclusion });
const cas = {
  standard_reussi: { "scan.yml": [std(25, 20, "completed", "success")] },
  standard_en_cours: { "scan.yml": [std(25, 20, "in_progress", null)] },
  standard_echoue_reserve: { "scan.yml": [std(25, 10, "completed", "failure")] },
  standard_echoue: { "scan.yml": [std(26, 25, "completed", "failure"), ok(30)] },
  standard_annule: { "scan.yml": [std(26, 25, "completed", "cancelled"), ok(30)] },
  deux_echecs: { "scan.yml": [std(24, 22, "completed", "failure"),
                              std(27, 26, "completed", "failure"), ok(20)] },
  audit_annule: { "audit.yml": [ok(2, { conclusion: "cancelled" }), ok(200)] },
  audit_echoue: { "audit.yml": [ok(30, { conclusion: "failure" })] },
};
const out = {};
for (const [nom, runs] of Object.entries(cas)) {
  const parFichier = { "scan.yml": [std(25, 20, "completed", "success")],
                       "audit.yml": [ok(5)], "closing_line.yml": [ok(5)],
                       "reports.yml": [ok(5)], ...runs };
  const dispatch = [];
  globalThis.fetch = async (url, init = {}) => {
    const m = url.match(/workflows\/([^/]+)\/(runs|dispatches)/);
    if (m[2] === "dispatches") { dispatch.push(m[1] + " " + JSON.parse(init.body).inputs.mode); return { status: 204, ok: true }; }
    return { ok: true, json: async () => ({ workflow_runs: parFichier[m[1]] || [] }) };
  };
  const log = console.log; console.log = () => {};
  let p; await w.scheduled({}, { WATCHDOG_PAT: "x" }, { waitUntil: (x) => { p = x; } }); await p;
  console.log = log;
  out[nom] = dispatch;
}
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node absent")
def test_le_worker_execute_contre_une_api_simulee(tmp_path):
    """Le Worker exécuté pour de vrai, fetch simulé, aucun réseau."""
    shutil.copy(WORKER_JS, tmp_path / "worker.mjs")
    (tmp_path / "harnais.mjs").write_text(_HARNAIS, encoding="utf-8")
    proc = subprocess.run(["node", "harnais.mjs"], cwd=tmp_path, capture_output=True,
                          text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    r = json.loads(proc.stdout.strip().splitlines()[-1])
    std = ["scan.yml standard"]  # inputs.mode du rattrapage de CRENEAUX
    assert r["standard_reussi"] == []
    assert r["standard_en_cours"] == []
    assert r["standard_echoue_reserve"] == [], "rattrapage parti pendant la réclamation"
    assert r["standard_echoue"] == std, "un standard échoué doit être rattrapé"
    assert r["standard_annule"] == std, "un standard annulé doit être rattrapé"
    assert r["deux_echecs"] == [], "les essais échoués d'un créneau doivent être bornés"
    assert r["audit_annule"] == ["audit.yml undefined"], (
        "un audit annulé ne doit pas rendre audit.yml frais")
    assert r["audit_echoue"] == [], "un audit échoué (run stérile) reste un run qui compte"


# ── backfill_ledger.py retiré ──────────────────────────────────────────

class TestBackfillLedgerRetire:
    """Vestige qui contournait is_shadow, créait des jumeaux dans le ledger
    et ne paginait pas, encore offert par tools.yml (audit du 2026-12-12).
    scripts/backfill_expired_results.py, lui, reste."""

    def test_le_script_n_existe_plus(self):
        assert not (RACINE / "backfill_ledger.py").exists()
        assert (RACINE / "scripts" / "backfill_expired_results.py").exists()

    def test_aucun_workflow_ne_le_propose(self):
        for wf in sorted(WORKFLOWS.glob("*.yml")):
            assert "backfill_ledger" not in wf.read_text(encoding="utf-8"), wf.name

    def test_son_pool_est_retire(self):
        assert "backfill" not in _module("ci_env").POOLS

    def test_l_action_de_preparation_liste_les_pools_existants(self):
        """Liste recopiée dans la description de l'action : comparée à sa
        source (règle 6)."""
        texte = (RACINE / ".github" / "actions" / "setup" / "action.yml").read_text(encoding="utf-8")
        m = re.search(r"Pool de secrets à vérifier — ([a-z |\n]+?)\s*\(voir", texte)
        assert m, "liste des pools introuvable dans action.yml"
        cites = {p.strip() for p in m.group(1).split("|")}
        assert cites == set(_module("ci_env").POOLS)

    def test_ci_env_n_a_plus_de_code_ia_mort(self):
        ci_env = _module("ci_env")
        for mort in ("AI_FULL", "PRODUCTION_KEYS", "_companions_of"):
            assert not hasattr(ci_env, mort), mort


# ── Outillage ──────────────────────────────────────────────────────────

def test_le_devcontainer_installe_l_outillage_de_test():
    """Sans pytest, verify_before_stop.sh lit « No module named pytest »
    comme une suite rouge ; sans pyflakes, lint_on_edit.sh se tait."""
    conf = json.loads((RACINE / ".devcontainer.json").read_text(encoding="utf-8"))
    assert "-r requirements-dev.txt" in conf["postCreateCommand"]
    dev = (RACINE / "requirements-dev.txt").read_text(encoding="utf-8")
    assert re.search(r"^-r requirements\.txt$", dev, re.M)


def test_la_ci_se_reveille_sur_les_fichiers_gardes_non_python():
    import yaml
    doc = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
    on = doc.get("on") or doc.get(True)
    for evenement in ("push", "pull_request"):
        chemins = set((on.get(evenement) or {}).get("paths") or [])
        for attendu in (".python-version", "scripts/cloudflare_watchdog_worker.js",
                        ".claude/**", ".mcp.json"):
            assert attendu in chemins, f"ci.yml ({evenement}) n'écoute pas {attendu}"


def test_le_smoke_test_couvre_les_pages_de_la_skill():
    """La skill predator-dashboard-check est la référence des routes ; le
    hook en teste les pages HTML (pas les API ni les fichiers)."""
    hook = (RACINE / ".claude/hooks/dashboard_smoketest.sh").read_text(encoding="utf-8")
    skill = (RACINE / ".claude/skills/predator-dashboard-check/SKILL.md").read_text(encoding="utf-8")
    routes = lambda t: re.search(r"for p in ([^;]*);", t).group(1).split()  # noqa: E731
    pages = {p for p in routes(skill) if not p.startswith("/api") and "." not in p}
    assert pages - set(routes(hook)) == set()
    assert "/system" in pages


# ── Documentation Claude ───────────────────────────────────────────────

def test_la_skill_ci_env_cite_les_pools_existants():
    texte = (RACINE / ".claude/skills/predator-ci-env/SKILL.md").read_text(encoding="utf-8")
    m = re.search(r"\(pools : ([^)]*)\)", texte)
    assert m, "liste des pools introuvable dans la skill"
    assert set(re.findall(r"`([a-z]+)`", m.group(1))) == set(_module("ci_env").POOLS)
    for perime in ("dérivés du registre IA", "secrets-push", "ajouter un fournisseur au registre"):
        assert perime not in texte, perime


def test_la_cadence_d_audit_citee_par_la_carte_du_pipeline():
    from core.constants import AUDIT_INTERVAL_H
    texte = (RACINE / ".claude/skills/predator-pipeline/SKILL.md").read_text(encoding="utf-8")
    m = re.search(r"\*\*Audit\*\* \((\d+) h", texte)
    assert m and int(m.group(1)) == AUDIT_INTERVAL_H


def test_les_tests_cites_par_la_configuration_claude_existent():
    """incidents_resumes.md citait tests/test_api_football.py, disparu."""
    textes = [p.read_text(encoding="utf-8")
              for p in (RACINE / ".claude").rglob("*.md")]
    manquants = sorted({c for t in textes
                        for c in re.findall(r"tests/test_[a-z0-9_]+\.py", t)
                        if not re.fullmatch(r"tests/test_x+\.py", c)  # gabarits
                        and not (RACINE / c).exists()})
    assert not manquants, manquants


def test_aucun_identifiant_retire_dans_la_carte_du_pipeline():
    dossier = RACINE / ".claude/skills/predator-pipeline"
    texte = "\n".join(p.read_text(encoding="utf-8") for p in dossier.glob("*.md"))
    assert "REPORT_WINDOW_H" not in texte
