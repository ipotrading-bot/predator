"""
tests/test_ia_retiree.py — la couche IA est RETIRÉE (décision opérateur du
2026-12-13, « retire l'IA »). INCIDENTS.md, « Couche IA ».

Elle n'avait plus aucun consommateur : règlement déterministe depuis le
2026-09-02, aucune clé IA transmise aux jobs depuis le 2026-09-10, Wiz refait
sans IA le 2026-12-04. Ces gardiens échouent si quelqu'un la rebranche :
module, import, commande `ops.py ai`, nom de modèle, ou clé de fournisseur IA
dans un pool de `scripts/ci_env.py`, un workflow ou `.env.example`.

Tests purs : lecture de fichiers et d'AST, aucun réseau.
"""
import ast
import importlib.util
import re
import subprocess
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((RACINE / ".github" / "workflows").glob("*.yml")) \
    + sorted((RACINE / ".github" / "actions").glob("*/action.yml"))

# Fragments de noms de variables propres aux fournisseurs IA : ceux du
# registre retiré, ceux retirés avant lui, les grands noms du marché, et les
# réglages `AI_*` du routeur. Un nom de secret qui en contient un est une clé
# IA rebranchée. (CLOUDFLARE_* n'en est PAS : le chien de garde les lit.)
MOTIF_CLE_IA = re.compile(
    r"GEMINI|NEBIUS|OPENROUTER|NVIDIA|OVH_AI|OLLAMA|COHERE|MODELSCOPE|MISTRAL"
    r"|GROQ|TAVILY|CEREBRAS|CHUTES|SAMBANOVA|SCALEWAY|ZHIPU|SILICONFLOW"
    r"|UPSTAGE|OPENAI|ANTHROPIC|DEEPSEEK|TOGETHER|HUGGINGFACE|FIREWORKS"
    r"|PERPLEXITY|JINA|SERPER|SERPAPI|WORKERS_AI|(?:^|_)AI_|(?:^|_)LLM(?:_|$)")


def _module(nom):
    chemin = RACINE / "scripts" / f"{nom}.py"
    spec = importlib.util.spec_from_file_location(f"_{nom}_ia_retiree", chemin)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fichiers_python():
    """Les .py suivis par git (repli : tout le dépôt hors dossiers cachés)."""
    try:
        sortie = subprocess.run(["git", "ls-files", "*.py"], cwd=RACINE,
                                capture_output=True, text=True, check=True).stdout
        fichiers = [RACINE / f for f in sortie.split()]
    except (OSError, subprocess.CalledProcessError):
        fichiers = []
    if not fichiers:
        fichiers = [f for f in RACINE.rglob("*.py")
                    if not any(p.startswith(".") for p in f.relative_to(RACINE).parts)]
    return [f for f in fichiers if f.exists()]


def test_le_motif_reconnait_les_cles_retirees():
    """Le motif doit attraper les clés du registre retiré, et laisser passer
    les secrets réels du pipeline."""
    for cle in ("GEMINI_API_KEY", "NEBIUS_API_KEY", "OPENROUTER_API_KEY",
                "NVIDIA_NIM_API_KEY", "OVH_AI_API_KEY", "OLLAMA_API_KEY",
                "COHERE_API_KEY", "MODELSCOPE_API_KEY", "MISTRAL_API_KEY",
                "OLLAMA_SEARCH_KEY", "GROQ_API_KEY_3", "AI_CACHE_TTL_MIN"):
        assert MOTIF_CLE_IA.search(cle), cle
    for cle in ("SUPABASE_SERVICE_KEY", "ODDS_API_KEY", "TELEGRAM_BOT_TOKEN",
                "THESPORTSDB_API_KEY", "FREE_SOURCES_PROXY", "BSD_API_KEY",
                "CLOUDFLARE_ACCOUNT_ID", "VERCEL_TOKEN", "DASHBOARD_ADMIN_TOKEN"):
        assert not MOTIF_CLE_IA.search(cle), cle


def test_les_deux_modules_n_existent_plus():
    for nom in ("ai_router.py", "ai_search.py"):
        assert not (RACINE / "core" / nom).exists(), f"core/{nom} est revenu"


def test_aucun_fichier_n_importe_la_couche_ia():
    """Sur l'AST : un commentaire a le droit de raconter le retrait."""
    coupables = []
    for f in _fichiers_python():
        arbre = ast.parse(f.read_text(encoding="utf-8"), str(f))
        for n in ast.walk(arbre):
            noms = []
            if isinstance(n, ast.Import):
                noms = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                noms = [n.module or ""] + [a.name for a in n.names]
            if any(re.search(r"(?:^|\.)ai_(?:router|search)\b", x) for x in noms):
                coupables.append(str(f.relative_to(RACINE)))
    assert not coupables, f"import de la couche IA retirée : {sorted(set(coupables))}"


def test_aucun_nom_de_modele_dans_le_code():
    """Le motif est LU dans le hook guard_ai_models.sh (règle 6 : pas de
    seconde copie) et appliqué aux littéraux de tout .py hors tests ; les
    docstrings ont le droit de nommer un modèle mort pour raconter."""
    hook = (RACINE / ".claude" / "hooks" / "guard_ai_models.sh").read_text(encoding="utf-8")
    m = re.search(r"grep -qiE '([^']+)'", hook)
    assert m, "motif introuvable dans guard_ai_models.sh"
    motif = re.compile(m.group(1), re.I)
    coupables = {}
    for f in _fichiers_python():
        if "tests" in f.relative_to(RACINE).parts:
            continue
        arbre = ast.parse(f.read_text(encoding="utf-8"), str(f))
        # Une chaîne nue (docstring) raconte, elle n'appelle rien.
        recits = {id(e.value) for e in ast.walk(arbre) if isinstance(e, ast.Expr)}
        trouves = sorted({n.value for n in ast.walk(arbre)
                          if isinstance(n, ast.Constant) and isinstance(n.value, str)
                          and id(n) not in recits and motif.search(n.value)})
        if trouves:
            coupables[str(f.relative_to(RACINE))] = trouves
    assert not coupables, f"nom de modèle IA dans le code : {coupables}"


def test_ops_py_n_a_plus_de_commande_ia():
    ops = _module("ops")
    for nom in ("ai", "_ai_secrets", "_AI_SECRETS", "secrets_push"):
        assert not hasattr(ops, nom), f"scripts/ops.py porte encore {nom}"
    aide = ops.__doc__ or ""
    assert not re.search(r"ops\.py ai\b", aide)
    assert "secrets-push" not in aide


@pytest.mark.parametrize("pool", sorted(_module("ci_env").POOLS))
def test_aucun_pool_ne_transmet_de_cle_ia(pool):
    ci_env = _module("ci_env")
    noms = set(ci_env.env_for(pool, {})) | ci_env.secret_names_for(pool)
    fautifs = sorted(k for k in noms if MOTIF_CLE_IA.search(k))
    assert not fautifs, f"le pool {pool} transmet {fautifs}"
    assert not hasattr(ci_env, "AI_KEYS")


@pytest.mark.parametrize("wf", WORKFLOWS, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_aucun_workflow_ne_nomme_de_cle_ia(wf):
    texte = wf.read_text(encoding="utf-8")
    noms = set(re.findall(r"secrets\.([A-Za-z0-9_]+)", texte))
    noms |= set(re.findall(r"^\s+([A-Z][A-Z0-9_]+):", texte, re.M))
    fautifs = sorted(k for k in noms if MOTIF_CLE_IA.search(k))
    assert not fautifs, f"{wf.name} nomme {fautifs}"


def test_l_exemple_d_environnement_ne_propose_aucune_cle_ia():
    """Une ligne `NOM=` (même commentée) invite à configurer : aucune pour
    une clé IA. La mention en prose du retrait reste permise."""
    exemple = (RACINE / ".env.example").read_text(encoding="utf-8")
    proposes = re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", exemple, re.M)
    fautifs = sorted(k for k in proposes if MOTIF_CLE_IA.search(k))
    assert not fautifs, f".env.example propose encore {fautifs}"
