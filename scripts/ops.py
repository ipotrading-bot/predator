#!/usr/bin/env python3
"""
scripts/ops.py — pilotage Supabase + Vercel depuis le terminal, sans CLI.

    python scripts/ops.py doctor                      # quelles credentials sont présentes, que peut-on faire
    python scripts/ops.py status                      # santé en un écran : clés OddsAPI, dernier signal, seuils, dernier déploiement
    python scripts/ops.py sources                     # sonde CHAQUE source de cotes : vivante ? quota ? joignable depuis cette IP ?
    python scripts/ops.py ligues [prefixe] [jours]     # catalogue d'un sport : matchs a venir, jouables, credits/semaine (0 credit)
    python scripts/ops.py books <cle> [slug-io]       # quels books cotent une ligue : 1 CREDIT OddsAPI (+2 req odds-api.io si slug)
    python scripts/ops.py candidats [jours]           # books candidats : DNB foot qui passeraient la porte, par book (mesure seule, 0 crédit)
    python scripts/ops.py chaine <sport> [heures]     # chemin Tier 2 de bout en bout, sans écrire (~4 req odds-api.io)
    python scripts/ops.py noms                        # les signaux ACTIFS se régleront-ils par leur NOM ? (ESPN + LiveScore, hors budget, lecture seule)
    python scripts/ops.py justesse [jours]            # paris refusés JUSTE sous la barre (fantômes sous_seuil / pire_cas) : gagnent-ils ? lecture seule
    python scripts/ops.py revues                      # les dates de contrôle écrites dans le code : dépassées, à venir (dérivé, lecture seule)
    python scripts/ops.py baisse [jours]              # « le book a baissé son prix après le signal » : ces paris gagnent-ils plus ? lecture seule
    python scripts/ops.py relecture                   # relecture du prix avant envoi (mode observation) : confirmés contre « auraient été retirés », lecture seule
    python scripts/ops.py marche [jours]              # par LIGUE : gagné contre annoncé (z) et dérive du marché (t) — lecture seule, 0 requête externe
    python scripts/ops.py nba [jours]                 # NBA : points pris sur la ligne de CLÔTURE (ESPN/DraftKings, ~110 req pour 30 j, lecture seule) — le juge à lire à la place du gagné/perdu
    python scripts/ops.py wiz [jours]                 # Wiz : part des paris de football colorés, et par couleur gagné contre annoncé (Wilson, point mort, z) — lecture seule
    python scripts/ops.py wiz essai [matchs]          # Wiz À BLANC sur les paris envoyés du moment : faits lus, arguments, couleur — n'écrit rien (~3 listes + 2 req par match)
    python scripts/ops.py ai                          # sonde CHAQUE fournisseur IA par une INFÉRENCE réelle (catalogue ≠ utilisable)
    python scripts/ops.py watchdog                    # le chien de garde Cloudflare fait-il son travail ? PAT, cron, invocations 24 h, incident Cloudflare, créneau dû
    python scripts/ops.py secrets-push [--run]        # recopie les clés du .env vers les secrets Actions (403 depuis un Codespace)
    python scripts/ops.py secrets-prune [--run]       # secrets Actions qu'AUCUN workflow ne lit plus (dérivé de l'historique git) → gh secret delete

    python scripts/ops.py supabase secrets list       # app_secrets (noms + mis à jour, jamais les valeurs)
    python scripts/ops.py supabase secrets set KEY VAL
    python scripts/ops.py supabase secrets del KEY
    python scripts/ops.py supabase meta [prefix]      # table meta (seuils, caches, horodatages)
    python scripts/ops.py supabase meta-set KEY VAL
    python scripts/ops.py supabase signals [jours]    # signaux par jour/statut (défaut 10 jours)
    python scripts/ops.py supabase sql "SELECT ..."   # SQL brut (Management API — SUPABASE_ACCESS_TOKEN)
    python scripts/ops.py supabase migrate sql/migrate_vX_Y.sql   # applique un fichier SQL (idem)

    python scripts/ops.py vercel projects
    python scripts/ops.py vercel deployments [n]
    python scripts/ops.py vercel env list
    python scripts/ops.py vercel env set KEY VAL [production,preview,development]
    python scripts/ops.py vercel env del KEY
    python scripts/ops.py vercel redeploy             # nouveau déploiement de main

Credentials (dans .env à la racine — gitignoré — ou l'environnement) :
    SUPABASE_URL              défaut https://<SUPABASE_PROJECT_REF>.supabase.co
    SUPABASE_PROJECT_REF      défaut chnyxeyqpdipeogirrpu (cf. .mcp.json)
    SUPABASE_SERVICE_KEY      service_role — lecture/écriture app_secrets, meta, signals (PostgREST)
    SUPABASE_ACCESS_TOKEN     Personal Access Token (supabase.com/dashboard/account/tokens) — SQL brut, migrations
    VERCEL_TOKEN              vercel.com/account/tokens
    VERCEL_PROJECT            nom ou id du projet (défaut : predator) — `vercel projects` pour le trouver
    VERCEL_TEAM_ID            optionnel (compte d'équipe)
    CLOUDFLARE_API_TOKEN      Workers Scripts Edit + Account Analytics Read — `watchdog`
    CLOUDFLARE_ACCOUNT_ID     compte Workers — `watchdog`
    GITHUB_PAT                le PAT posé comme secret WATCHDOG_PAT du Worker — `watchdog`

Tout est en REST (requests) : aucune dépendance à npm/node/CLI. Les CLIs
officiels (`supabase`, `vercel`) restent utilisables à côté quand ils sont
installés ; ce script couvre les gestes courants du projet.
"""
import json
import os
import pathlib
import sys
from datetime import datetime, timedelta, timezone

import requests
from dotenv import load_dotenv

sys.path.insert(0, __file__.rsplit("/scripts/", 1)[0])
load_dotenv()

REF      = os.environ.get("SUPABASE_PROJECT_REF", "chnyxeyqpdipeogirrpu")
SB_URL   = (os.environ.get("SUPABASE_URL") or f"https://{REF}.supabase.co").rstrip("/")
SB_SRV   = os.environ.get("SUPABASE_SERVICE_KEY", "")
SB_PAT   = os.environ.get("SUPABASE_ACCESS_TOKEN", "")
VC_TOKEN = os.environ.get("VERCEL_TOKEN", "")
VC_PROJ  = os.environ.get("VERCEL_PROJECT", "predator")
VC_TEAM  = os.environ.get("VERCEL_TEAM_ID", "")


def die(msg: str, code: int = 1):
    print(f"ERREUR : {msg}", file=sys.stderr)
    raise SystemExit(code)


def _p(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


# ── Supabase — PostgREST (service_role) ───────────────────────────────

def _rest(method: str, table: str, *, params=None, body=None, prefer=None):
    if not SB_SRV:
        die("SUPABASE_SERVICE_KEY manquant (PostgREST écriture/lecture RLS)")
    h = {"apikey": SB_SRV, "Authorization": f"Bearer {SB_SRV}", "Content-Type": "application/json"}
    if prefer:
        h["Prefer"] = prefer
    r = requests.request(method, f"{SB_URL}/rest/v1/{table}", headers=h,
                         params=params, json=body, timeout=30)
    if r.status_code >= 300:
        die(f"PostgREST {method} {table} → HTTP {r.status_code} : {r.text[:400]}")
    return r.json() if r.text else None


def sb_secrets(args):
    sub = args[0] if args else "list"
    if sub == "list":
        rows = _rest("GET", "app_secrets", params={"select": "key,note,updated_at", "order": "key"})
        for r in rows:
            print(f"{r['key']:<22} maj={str(r.get('updated_at') or '?')[:19]}  {r.get('note') or ''}")
        if not rows:
            print("(vide)")
    elif sub == "set" and len(args) >= 3:
        key, val = args[1], args[2]
        _rest("POST", "app_secrets", params={"on_conflict": "key"},
              body={"key": key, "value": val, "note": f"ops.py {datetime.now(timezone.utc):%Y-%m-%d}"},
              prefer="resolution=merge-duplicates")
        print(f"OK — {key} posé (…{val[-4:]})")
    elif sub == "del" and len(args) >= 2:
        _rest("DELETE", "app_secrets", params={"key": f"eq.{args[1]}"})
        print(f"OK — {args[1]} supprimé")
    else:
        die("usage : supabase secrets list | set KEY VAL | del KEY")


def sb_meta(args):
    prefix = args[0] if args else ""
    params = {"select": "key,value,updated_at", "order": "key"}
    if prefix:
        params["key"] = f"like.{prefix}%"
    for r in _rest("GET", "meta", params=params):
        v = str(r.get("value") or "")
        print(f"{r['key']:<32} {v[:70]:<70} {str(r.get('updated_at') or '')[:19]}")


def sb_meta_set(args):
    if len(args) < 2:
        die("usage : supabase meta-set KEY VAL")
    _rest("POST", "meta", params={"on_conflict": "key"},
          body={"key": args[0], "value": args[1], "updated_at": datetime.now(timezone.utc).isoformat()},
          prefer="resolution=merge-duplicates")
    print(f"OK — meta.{args[0]} = {args[1][:60]}")


def sb_signals(args):
    days = int(args[0]) if args else 10
    rows = _rest("GET", "signals", params={"select": "scanned_at", "order": "scanned_at.desc", "limit": "1"})
    last = rows[0]["scanned_at"] if rows else None
    # Agrégat par jour/statut sur N jours (PostgREST ne fait pas de GROUP BY : on compte côté client)
    from datetime import timedelta
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    rows = _rest("GET", "signals", params={"select": "scanned_at,status,sport",
                                           "scanned_at": f"gte.{since}", "limit": "5000"})
    per_day: dict = {}
    for r in rows:
        d = str(r.get("scanned_at") or "")[:10]
        per_day.setdefault(d, {}).setdefault(r.get("status") or "?", 0)
        per_day[d][r.get("status") or "?"] += 1
    print(f"Dernier signal : {last or 'aucun sur la période'}")
    for d in sorted(per_day):
        print(f"{d}  " + "  ".join(f"{k}={v}" for k, v in sorted(per_day[d].items())))
    if not per_day:
        print(f"(aucun signal depuis {days} jours)")


# ── Supabase — Management API (PAT) ───────────────────────────────────

def sb_sql(query: str):
    if not SB_PAT:
        die("SUPABASE_ACCESS_TOKEN manquant (Management API — SQL brut / migrations)")
    r = requests.post(f"https://api.supabase.com/v1/projects/{REF}/database/query",
                      headers={"Authorization": f"Bearer {SB_PAT}", "Content-Type": "application/json"},
                      json={"query": query}, timeout=60)
    if r.status_code >= 300:
        die(f"Management API → HTTP {r.status_code} : {r.text[:400]}")
    return r.json()


def sb_migrate(path: str):
    if not os.path.exists(path):
        die(f"fichier introuvable : {path}")
    sql = open(path).read()
    print(f"Application de {path} ({len(sql)} octets) sur {REF}…")
    _p(sb_sql(sql))
    print("OK")


# ── Vercel ─────────────────────────────────────────────────────────────

def _vc(method: str, path: str, *, params=None, body=None):
    if not VC_TOKEN:
        die("VERCEL_TOKEN manquant")
    params = dict(params or {})
    if VC_TEAM:
        params["teamId"] = VC_TEAM
    r = requests.request(method, f"https://api.vercel.com{path}",
                         headers={"Authorization": f"Bearer {VC_TOKEN}"},
                         params=params, json=body, timeout=30)
    if r.status_code >= 300:
        die(f"Vercel {method} {path} → HTTP {r.status_code} : {r.text[:400]}")
    return r.json() if r.text else None


def vc_projects():
    for p in _vc("GET", "/v9/projects").get("projects", []):
        link = p.get("link") or {}
        print(f"{p['name']:<24} id={p['id']}  repo={link.get('org', '?')}/{link.get('repo', '?')}  fw={p.get('framework')}")


def vc_deployments(args):
    n = int(args[0]) if args else 5
    proj = _vc("GET", f"/v9/projects/{VC_PROJ}")
    for d in _vc("GET", "/v6/deployments", params={"projectId": proj["id"], "limit": n}).get("deployments", []):
        ts = datetime.fromtimestamp(d["created"] / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
        meta = d.get("meta") or {}
        print(f"{ts}  {d.get('state'):<9} {d.get('target') or 'preview':<10} {d.get('url')}  "
              f"{(meta.get('githubCommitSha') or '')[:7]} {meta.get('githubCommitMessage', '')[:50]}")


def vc_env(args):
    sub = args[0] if args else "list"
    if sub == "list":
        for e in _vc("GET", f"/v9/projects/{VC_PROJ}/env").get("envs", []):
            print(f"{e['key']:<28} {','.join(e.get('target') or []):<34} {e.get('type')}")
    elif sub == "set" and len(args) >= 3:
        targets = args[3].split(",") if len(args) > 3 else ["production", "preview", "development"]
        _vc("POST", f"/v10/projects/{VC_PROJ}/env", params={"upsert": "true"},
            body={"key": args[1], "value": args[2], "type": "encrypted", "target": targets})
        print(f"OK — {args[1]} posé sur {','.join(targets)} (redeploy nécessaire pour prise en compte)")
    elif sub == "del" and len(args) >= 2:
        envs = [e for e in _vc("GET", f"/v9/projects/{VC_PROJ}/env").get("envs", []) if e["key"] == args[1]]
        for e in envs:
            _vc("DELETE", f"/v9/projects/{VC_PROJ}/env/{e['id']}")
        print(f"OK — {len(envs)} entrée(s) {args[1]} supprimée(s)")
    else:
        die("usage : vercel env list | set KEY VAL [targets] | del KEY")


def vc_redeploy():
    proj = _vc("GET", f"/v9/projects/{VC_PROJ}")
    link = proj.get("link") or {}
    if link.get("type") != "github":
        die("projet non lié à GitHub — redeploy via git push ou Deploy Hook")
    d = _vc("POST", "/v13/deployments", body={
        "name": proj["name"], "target": "production",
        "gitSource": {"type": "github", "repoId": link["repoId"], "ref": link.get("productionBranch", "main")},
    })
    print(f"Déploiement lancé : https://{d.get('url')}  (état : {d.get('readyState') or d.get('state')})")


# ── Vue d'ensemble ─────────────────────────────────────────────────────

# Clés du routeur IA à recopier dans les secrets du dépôt. `.env` ne sert
# qu'en local : les crons GitHub Actions ne lisent QUE les secrets du dépôt.
# Clés d'IA que `secrets-push` recopie du .env vers les secrets Actions.
#
# DÉRIVÉE DU REGISTRE, PLUS ÉCRITE À LA MAIN (2026-08-22). La liste était un
# tuple figé : il lui manquait OVH_AI_API_KEY — un fournisseur pourtant
# PRODUCTION_SAFE. Conséquence, si l'opérateur obtenait une clé OVH et la
# mettait dans son .env, `secrets-push` la SAUTAIT sans un mot, et le
# fournisseur restait invisible en production. Exactement la même panne, au
# même moment, que les deux workflows qui ne passaient pas ces clés.
#
# Toute liste de fournisseurs tenue à la main finit par diverger de
# core/ai_router.py. Celle-ci se calcule ; tests/test_workflow_secrets.py
# vérifie qu'elle reste complète.
def _ai_secrets() -> tuple:
    from core.ai_router import REGISTRY
    noms = {p.env_key for p in REGISTRY}
    # Compagnon légitimement HORS registre :
    #  - CLOUDFLARE_ACCOUNT_ID : l'URL Workers AI contient l'id de compte.
    # MISTRAL_API_KEY N'EST PLUS listée ici : depuis la suppression de Wiz
    # (2026-08-26), Mistral est un fournisseur ORDINAIRE du registre, donc
    # déjà couvert par `noms` ci-dessus. TAVILY_API_KEY et GROQ_API_KEY_2…5
    # sont parties le 2026-09-02 avec la suppression de Groq/Tavily.
    noms |= {"CLOUDFLARE_ACCOUNT_ID"}
    return tuple(sorted(noms))


_AI_SECRETS = _ai_secrets()


def secrets_push(args):
    """Recopie les clés du `.env` local vers les secrets Actions du dépôt.

    POURQUOI CETTE COMMANDE — le token d'un Codespace est un token d'APP sans
    permission `secrets` : il rend 403 sur
    /repos/{owner}/{repo}/actions/secrets. Impossible de pousser les secrets
    depuis ici, quelle que soit la bonne volonté. Cette commande fabrique donc
    la ligne de commande exacte à exécuter depuis une machine où `gh` est
    authentifié avec un compte personnel, sans avoir à recopier une seule clé
    à la main — c'est là que les erreurs se glissent.

    `--run` tente réellement l'envoi (utile hors Codespace) ; sans lui, la
    commande se contente d'AFFICHER, ce qui est le comportement sûr.
    """
    import subprocess
    repo = os.environ.get("GITHUB_REPOSITORY", "ipotrading-bot/predator")
    run = "--run" in args

    env_path = pathlib.Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        print("Aucun .env — rien à pousser."); return
    vals = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() in _AI_SECRETS and v.strip():
            vals[k.strip()] = v.strip()

    if not vals:
        print("Aucune clé IA renseignée dans .env."); return

    print(f"Dépôt : {repo}\n{len(vals)} clé(s) trouvée(s) dans .env :\n")
    for k, v in vals.items():
        print(f"gh secret set {k} --repo {repo} --body '{v}'")
    print()
    if not run:
        print("↑ Copie ces lignes sur une machine où `gh auth status` montre ton")
        print("  compte personnel, puis exécute-les. Ou relance ici avec --run.")
        print(f"\nVérification : gh secret list --repo {repo}")
        return

    for k, v in vals.items():
        r = subprocess.run(["gh", "secret", "set", k, "--repo", repo, "--body", v],
                           capture_output=True, text=True)
        etat = "OK" if r.returncode == 0 else f"ÉCHEC — {(r.stderr or '').strip()[:90]}"
        print(f"  {k:<24} {etat}")


def _secrets_referenced(rev: str | None = None) -> set:
    """Noms `secrets.X` lus par les workflows — à HEAD (rev=None) ou dans une
    révision donnée. Lu par git, pas par l'API GitHub : le token d'un
    Codespace n'a pas le droit de lister les secrets."""
    import re
    import subprocess
    racine = pathlib.Path(__file__).resolve().parent.parent
    motif = re.compile(r"secrets\.([A-Z0-9_]+)")
    out: set = set()
    if rev is None:
        for f in (racine / ".github" / "workflows").glob("*.yml"):
            out |= set(motif.findall(f.read_text(encoding="utf-8")))
        return out
    lst = subprocess.run(["git", "ls-tree", "-r", "--name-only", rev, ".github/workflows"],
                         capture_output=True, text=True, cwd=racine)
    for f in lst.stdout.split():
        blob = subprocess.run(["git", "show", f"{rev}:{f}"], capture_output=True,
                              text=True, cwd=racine)
        out |= set(motif.findall(blob.stdout))
    return out


def secrets_orphelins() -> list:
    """Secrets Actions qu'un workflow a lus UN JOUR et que plus aucun ne lit.

    Dérivé, jamais tenu à la main (règle dure n°6) : union des `secrets.X`
    sur toute l'histoire git des workflows, moins ceux de HEAD. C'est la
    liste EXACTE de ce que `ci_env.py --write` et les retraits de sources
    ont laissé derrière eux côté GitHub — LineFeed, api-sports, Groq/Tavily,
    les six IA mortes, odds500/7M, siliconflow/upstage.
    """
    import subprocess
    racine = pathlib.Path(__file__).resolve().parent.parent
    revs = subprocess.run(["git", "rev-list", "--all", "--", ".github/workflows"],
                          capture_output=True, text=True, cwd=racine).stdout.split()
    jadis: set = set()
    for rev in revs:
        jadis |= _secrets_referenced(rev)
    return sorted(jadis - _secrets_referenced())


def secrets_prune(args):
    """Supprime (ou AFFICHE, sans --run) les secrets Actions orphelins.

    Même mur que `secrets-push` : le token d'un Codespace est un token d'APP
    sans permission `secrets` — DELETE /repos/…/actions/secrets/X rend 403,
    et le GITHUB_TOKEN d'un workflow n'a pas ce droit non plus. La commande
    calcule donc la liste et fabrique les `gh secret delete` exacts ; `--run`
    les exécute là où `gh` est authentifié avec un compte personnel. Un
    secret que GitHub ne connaît pas rend 404 : ce n'est pas un échec.
    """
    import subprocess
    repo = os.environ.get("GITHUB_REPOSITORY", "ipotrading-bot/predator")
    run = "--run" in args
    noms = secrets_orphelins()
    if not noms:
        print("Aucun secret orphelin : tout ce que l'histoire a lu est encore lu."); return
    print(f"Dépôt : {repo}\n{len(noms)} secret(s) qu'aucun workflow ne lit plus :\n")
    for k in noms:
        print(f"gh secret delete {k} --repo {repo}")
    print()
    if not run:
        print("↑ Copie ces lignes sur une machine où `gh auth status` montre ton")
        print("  compte personnel, puis exécute-les. Ou relance ici avec --run.")
        print(f"\nVérification : gh secret list --repo {repo}")
        return
    for k in noms:
        r = subprocess.run(["gh", "secret", "delete", k, "--repo", repo],
                           capture_output=True, text=True)
        err = (r.stderr or "").strip()
        if r.returncode == 0:
            etat = "supprimé"
        elif "404" in err or "Not Found" in err:
            etat = "absent (déjà supprimé)"
        else:
            etat = f"ÉCHEC — {err[:90]}"
        print(f"  {k:<24} {etat}")


def wiz(args):
    """Wiz : l'avis indépendant sur chaque pari envoyé (core.constants, bloc
    Wiz : la règle, les deux mesures qui la bornent, le critère fixé d'avance).

    `ops.py wiz [jours]` — LA MESURE, lecture seule : part des paris de
    football envoyés qui ont reçu une couleur, état des sources, puis par
    couleur le gagné-perdu avec son intervalle de Wilson, le point mort à la
    cote moyenne (règle 7) et l'écart z à l'ANNONCÉ du pipeline — le seul
    juge : un rouge qui gagne moins parce que sa cote est plus haute ne
    prouve rien.

    `ops.py wiz essai [matchs]` — À BLANC : étudie les paris envoyés du
    moment (5 matchs par défaut), affiche faits, arguments et couleur.
    Lecture directe HORS budget des runners, plafonnée à WIZ_ESSAI_REQUETES ;
    rien n'est écrit en base, ni avis ni compteur."""
    from core import constants as C                                # noqa: E402
    if args and args[0] == "essai":
        return _wiz_essai(args[1:])
    from core.learning_layer import calibration_stats              # noqa: E402
    from core.stats_utils import p_breakeven, wilson_ci             # noqa: E402

    try:
        jours = int(args[0]) if args else 90
    except ValueError:
        die("usage : ops.py wiz [jours] | ops.py wiz essai [matchs]")
    depuis = (datetime.now(timezone.utc) - timedelta(days=jours)).isoformat()
    sports = ", ".join(f"'{x}'" for x in C.WIZ_SPORTS)
    avis = sb_sql(
        "select w.signal_id, w.couleur, w.score, w.cote_vue as odds, w.market_key, w.sources, "
        "w.arguments, w.essais, w.version, coalesce(s.outcome, a.outcome) as outcome, "
        "coalesce(s.sharp_prob, a.sharp_prob) as sharp_prob "
        "from wiz_avis w left join signals s on s.id = w.signal_id "
        f"left join signals_archive a on a.id = w.signal_id where w.etudie_at >= '{depuis}'") or []
    premier = sb_sql("select min(etudie_at) as debut from wiz_avis") or [{}]
    debut = (premier[0] or {}).get("debut")
    print(f"── Wiz — avis des {jours} derniers jours (règle {C.WIZ_VERSION}, premier avis : {debut or 'aucun'}) ──")
    if not avis or not debut:
        print("Aucun avis écrit. Le job `wiz` tourne-t-il ? La migration v10_27 est-elle appliquée ?")
        return
    # LE DÉNOMINATEUR : les paris que Wiz POUVAIT étudier — match encore à venir
    # au premier avis. Compter les paris CRÉÉS depuis le premier avis donnait
    # « 0 envoyé, 3 colorés » le jour de la mise en service (2026-12-04) : les
    # paris étudiés avaient été envoyés avant. `match_time` est un texte dans
    # `signals` : il est lu par le même lecteur que le job (`run_wiz.candidats`).
    import run_wiz                                                  # noqa: E402
    borne = max(d for d in (run_wiz.heure_utc(depuis), run_wiz.heure_utc(debut)) if d)
    marge = (borne - timedelta(days=7)).isoformat()                 # un pari part au plus quelques jours avant son match
    lignes = sb_sql(
        f"select id, sport, match_time from signals where is_shadow is false and sport in ({sports}) "
        f"and created_at >= '{marge}' union all "
        f"select id, sport, match_time from signals_archive where is_shadow is false and sport in ({sports}) "
        f"and created_at >= '{marge}'") or []
    n_envoyes = len({r.get("id") for r in run_wiz.candidats(lignes, borne)})
    colores = [r for r in avis if r.get("couleur")]
    part = 100 * len(colores) / n_envoyes if n_envoyes else 0.0
    print(f"Paris de football étudiables depuis le premier avis : {n_envoyes} — colorés : {len(colores)} "
          f"({part:.0f} %, critère ≥ 70 %) — étudiés sans couleur : {len(avis) - len(colores)}")
    etats: dict = {}
    for r in avis:
        for source, etat in (r.get("sources") or {}).items():
            etats.setdefault(source, {}).setdefault(etat, 0)
            etats[source][etat] += 1
    for source in sorted(etats):
        print(f"  source {source:<10} " + ", ".join(f"{e} {n}" for e, n in sorted(etats[source].items())))

    def _ligne(titre, rows):
        regles = [r for r in rows if r.get("outcome") in ("WIN", "LOSS") and r.get("odds")]
        if not regles:
            return f"{titre:<26}{len(rows):>5}  {0:>6}  (aucun réglé)"
        g, n = sum(1 for r in regles if r["outcome"] == "WIN"), len(regles)
        bas, haut = wilson_ci(g, n)
        cote = sum(float(r["odds"]) for r in regles) / n
        cal = calibration_stats([r for r in regles if r.get("sharp_prob")])
        z = "—" if cal.get("z") is None else f"{cal['z']:+.2f}"
        return (f"{titre:<26}{len(rows):>5}  {n:>6}  {g:>3}-{n - g:<3} {100 * g / n:>5.1f} %  "
                f"[{100 * bas:>4.1f} ; {100 * haut:>4.1f}]  {100 * p_breakeven(cote, C.TAX_RATE):>5.1f} %  "
                f"{cote:>5.2f}  {z:>6}")

    print(f"\n{'':<26}{'avis':>5}  {'réglés':>6}  {'bilan':<7} {'réussite':>8}  {'Wilson 95 %':<15}  "
          f"{'pt mort':>7}  {'cote':>5}  {'z/annoncé':>6}")
    from core.wiz_view import COULEURS                              # noqa: E402
    for couleur in COULEURS:
        print(_ligne(couleur, [r for r in colores if r["couleur"] == couleur]))
    print(_ligne("sans couleur", [r for r in avis if not r.get("couleur")]))
    for famille in ("modele", "absents"):
        for sens in ("pour", "contre"):
            rows = [r for r in avis if any(a.get("famille") == famille and a.get("sens") == sens
                                           for a in (r.get("arguments") or []))]
            print(_ligne(f"  {famille} {sens}", rows))
    print("Critère fixé d'avance (REVUE le 2027-03-01) : ≥ 70 % de paris colorés ET, à 100 réglés par couleur, "
          "z du rouge < z du vert → Wiz reste ; sinon il sort (WIZ_ACTIF = False).")


WIZ_ESSAI_REQUETES = 60


def _wiz_essai(args):
    import urllib.request                                          # noqa: E402
    import run_wiz                                                 # noqa: E402
    from core import score_sources as ss                           # noqa: E402
    from core import wiz_engine, wiz_sources, wiz_view             # noqa: E402

    try:
        maxi = int(args[0]) if args else 5
    except ValueError:
        die("usage : ops.py wiz essai [matchs]")
    requetes = {"n": 0}

    def _lecture_directe(url, _bucket, _budget, source=None):
        if requetes["n"] >= WIZ_ESSAI_REQUETES:
            return None
        requetes["n"] += 1
        entetes = dict(ss._SOURCE_HEADERS.get(source or "", {"User-Agent": "PREDATOR/1.0"}))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=entetes),
                                        timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:                                     # noqa: BLE001
            print(f"  (source muette : {url.split('?')[0]} — {e})")
            return None

    class _SansCompteur:                                           # ni lecture ni écriture de quota
        spent = staticmethod(lambda _b: 0)
        add = staticmethod(lambda _b, _n: None)

    _bsd_reel = wiz_sources._bsd_lire

    def _bsd_compte(url, cle):                                     # BSD sous le même plafond d'essai
        if requetes["n"] >= WIZ_ESSAI_REQUETES:
            return None
        requetes["n"] += 1
        return _bsd_reel(url, cle)

    wiz_sources._get_json = _lecture_directe
    wiz_sources._bsd_lire = _bsd_compte
    wiz_sources.daily_quota = _SansCompteur
    wiz_sources.reset()
    lignes = sb_sql(f"select {run_wiz.COLONNES_SIGNAL} from signals "
                    "where status = 'active' and is_shadow is false") or []
    paris = run_wiz.a_etudier(lignes, {}, datetime.now(timezone.utc))
    par_match: dict = {}
    for sig in paris:
        par_match.setdefault(run_wiz.cle_du_match(sig), []).append(sig)
    print(f"── Wiz à blanc — {len(paris)} pari(s) envoyé(s) à venir sur {len(par_match)} match(s), "
          f"{min(maxi, len(par_match))} étudié(s) ; rien n'est écrit ──")
    for groupe in list(par_match.values())[:maxi]:
        vue0 = wiz_engine.vue_du_signal(groupe[0])
        if vue0 is None:
            print(f"\n{groupe[0].get('match')} — pari illisible")
            continue
        faits, etats = wiz_sources.faits_du_match(vue0["sport"], vue0["home"], vue0["away"],
                                                  groupe[0].get("match_time"))
        print(f"\n{groupe[0].get('match')} — {str(groupe[0].get('match_time'))[:16]} — sources {etats}")
        for sig in groupe:
            vue = wiz_engine.vue_du_signal(sig)
            if vue is None:
                continue
            a = wiz_engine.avis(vue, faits)
            pastille = wiz_view.PASTILLES.get(a["couleur"], wiz_view.SANS_AVIS)
            print(f"  {pastille} {a['couleur'] or 'sans couleur':<12} ({a['score']:+d})  "
                  f"{sig.get('market_key')} {sig.get('selection_name')} @ {sig.get('xbet_odd')}")
            for arg in a["arguments"]:
                print(f"       {arg['sens']:<6} {arg['poids']}  {arg['libelle']}  [{arg['source']}]")
    print(f"\n{requetes['n']} requête(s) externes (plafond {WIZ_ESSAI_REQUETES}), sources coupées : "
          f"{sorted(wiz_sources.coupees()) or 'aucune'}")


def ai():
    """Sonde CHAQUE fournisseur IA par une inférence réelle.

    Un catalogue lisible ne prouve pas qu'un fournisseur est utilisable :
    Cerebras et SambaNova rendent 200 sur /models et 402 sur la première
    inférence. Cette commande fait donc le vrai appel.
    """
    from core.ai_router import REGISTRY, verify
    icons = {"OK": "✅", "absent": "· ", "paiement-requis": "💳",
             "cle-refusee": "🔑", "quota": "⏳", "reponse-vide": "⚠️ ",
             "incomplet": "🧩", "sans-modele": "🚫"}
    rows = verify()
    for r in rows:
        p = next((x for x in REGISTRY if x.name == r["provider"]), None)
        flag = f" ⚖️{p.terms_flag}" if p and p.terms_flag else ""
        bascule = " (bascule)" if r.get("switched") else ""
        print(f"{icons.get(r['state'], '❓')} {r['provider']:<14}{flag:<18} "
              f"{r.get('model') or '-':<34} {r['state']:<16} {r['detail'][:70]}{bascule}")
    ok = [r for r in rows if r["state"] == "OK"]
    print(f"\n{len(ok)}/{len([r for r in rows if r['state'] != 'absent'])} "
          f"fournisseur(s) configuré(s) réellement utilisable(s) : "
          f"{', '.join(r['provider'] for r in ok) or 'aucun'}")


def sources():
    """Sonde toutes les sources de cotes et dit laquelle peut réellement
    servir. Écrit pour l'incident d'août 2026 : la panne a duré dix jours
    parce que rien ne répondait à « qu'est-ce qui marche, là, maintenant ».

    Aucune sonde ne consomme de crédit facturé : OddsAPI /v4/sports est
    gratuit. (Les sondes LineFeed 1xbet/Melbet/22bet et api-sports sont
    parties avec leurs sources, retirées le 2026-09-03.)
    """
    from core.odds_api import candidate_keys, probe_key            # noqa: E402
    from core.ai_search import ai_available                        # noqa: E402

    print("── Tier 1 · The Odds API (sharp Pinnacle + soft 1xbet) ──")
    keys = candidate_keys()
    if not keys:
        print("  aucune clé — `rotate_odds_key.py --add <clé>`")
    for i, k in enumerate(keys, 1):
        ok, detail = probe_key(k)
        print(f"  #{i} …{k[-4:]}  {'VIVANTE' if ok else 'MORTE  '}  {detail}")

    print("── Tier 1.5 · Matchbook Exchange (sharp, sans clé) ──")
    from core.matchbook import probe as mb_probe, fetch_matchbook_prices   # noqa: E402
    ok, detail = mb_probe()
    print(f"  joignabilité : {'OK' if ok else 'KO'} — {detail}")
    if ok:
        n = len(fetch_matchbook_prices(
            sports=["soccer", "basketball", "baseball", "hockey"], hours_ahead=24))
        print(f"  marchés sharp exploitables dans 24h : {n}")

    print("── Tier 1.5 · Smarkets Exchange (sharp, sans clé, comblement) ──")
    from core.smarkets import probe as sm_probe                        # noqa: E402
    ok, detail = sm_probe()
    print(f"  joignabilité : {'OK' if ok else 'KO'} — {detail}")

    print("── Tier 2 · odds-api.io (books soft authentifiés) ──")
    from core.odds_api_io import probe as oai_probe                    # noqa: E402
    ok, detail = oai_probe()
    print(f"  {'OK' if ok else 'KO'} — {detail}")

    print("── Tier 2 · Titan007 (foot, ligues hors Europe) ──")
    from core.titan007 import probe as t7_probe                        # noqa: E402
    ok, detail = t7_probe()
    print(f"  {'OK' if ok else 'KO'} — {detail}")

    # (Les sources gratuites Asie — odds500, 7M — sont RETIRÉES le 2026-09-03 :
    # mur anti-bot EdgeOne sur 500.com, décision opérateur. Les marchés de
    # prédiction, seule pièce restante de la « mission 3 », sont sondés ici
    # parce que ce sont eux qui meurent en silence.)

    print("── Consensus · Kalshi & Polymarket (jamais sharp, arbitre) ──")
    from core.prediction_markets import probe as pm_probe             # noqa: E402
    from core.prediction_markets import fetch_consensus               # noqa: E402
    ok, detail = pm_probe()
    print(f"  joignabilité : {'OK' if ok else 'KO'} — {detail}")
    if ok:
        for league in ("epl", "ucl", "nfl", "nba"):
            try:
                print(f"    {league:<4} {len(fetch_consensus(league)):>3} marché(s) coté(s)")
            except Exception as e:
                print(f"    {league:<4} ERREUR {type(e).__name__}")

    print("── IA (routeur — alias CJK, analyse) ──")
    print(f"  Fournisseurs : {'au moins un configuré' if ai_available() else 'AUCUN configuré'}"
          " — le settlement n'en dépend plus (scores structurés, 2026-09-02)")


def watchdog():
    """Le chien de garde Cloudflare (scripts/cloudflare_watchdog_worker.js)
    fait-il son travail, LÀ, MAINTENANT ? Lecture seule, aucun secret affiché.

    Écrit le 2026-09-11 : le Worker s'est tu de 07:31 à l'après-midi (0
    invocation, incident Cloudflare « Workers Cron Triggers degraded » ouvert
    depuis le 09-09), le créneau standard 11:03 n'a pas été servi, 14 ticks
    de closing line sur 15 ont sauté — tous les runs livrés verts. Rien dans
    le dépôt ne répondait à « qui s'est tu : le PAT, le cron, Cloudflare ? ».
    Chaque bloc ci-dessous tranche UNE de ces causes.
    """
    from scripts.ci_scan_mode import SLOT_META_KEY, due_slot   # noqa: E402

    now = datetime.now(timezone.utc)
    pat = os.environ.get("GITHUB_PAT", "")
    cf_tok = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    cf_acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
    repo = "ipotrading-bot/predator"
    gh = {"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json",
          "User-Agent": "predator-ops"}

    print("── 1. Le PAT que le Worker utilise (GITHUB_PAT du .env = WATCHDOG_PAT posé) ──")
    if not pat:
        print("  GITHUB_PAT ABSENT → impossible de sonder ; le Worker peut porter un PAT différent")
    else:
        try:
            r = requests.get("https://api.github.com/user", headers=gh, timeout=20)
            exp = r.headers.get("github-authentication-token-expiration", "")
            print(f"  /user : HTTP {r.status_code}"
                  + (f" — expire le {exp}" if exp else " — sans expiration"))
            if exp:
                try:
                    dexp = datetime.strptime(exp[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                    jours = (dexp - now).total_seconds() / 86400
                    print(f"  {'⚠️  ' if jours < 7 else ''}{jours:.1f} jour(s) avant expiration"
                          + (" — REGÉNÉRER puis `python scripts/deploy_watchdog_worker.py`" if jours < 7 else ""))
                except ValueError:
                    pass
            r = requests.get(f"https://api.github.com/repos/{repo}/actions/workflows/scan.yml/runs",
                             params={"per_page": 1, "branch": "main"}, headers=gh, timeout=20)
            print(f"  liste des runs : HTTP {r.status_code} "
                  f"({'OK' if r.status_code == 200 else 'le Worker ne verrait rien non plus'})")
        except requests.RequestException as e:
            print(f"  GitHub injoignable : {type(e).__name__}")

    print("── 2. Cloudflare : script, cron, secret, invocations 24 h ──")
    if not (cf_tok and cf_acc):
        print("  CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID absents → état du Worker inconnu")
    else:
        base = f"https://api.cloudflare.com/client/v4/accounts/{cf_acc}/workers/scripts/predator-watchdog"
        h = {"Authorization": f"Bearer {cf_tok}"}
        try:
            r = requests.get(f"{base}/schedules", headers=h, timeout=20)
            crons = [s.get("cron") for s in (r.json().get("result") or {}).get("schedules", [])] if r.ok else []
            print(f"  cron posé      : {crons or 'AUCUN — `python scripts/deploy_watchdog_worker.py`'}"
                  if r.ok else f"  cron           : HTTP {r.status_code}")
            r = requests.get(f"{base}/settings", headers=h, timeout=20)
            noms = [b.get("name") for b in (r.json().get("result") or {}).get("bindings", [])] if r.ok else []
            print(f"  secret         : {'WATCHDOG_PAT posé' if 'WATCHDOG_PAT' in noms else 'WATCHDOG_PAT ABSENT'}"
                  if r.ok else f"  settings       : HTTP {r.status_code}")
            q = """query($acc: String!, $start: Time!) { viewer { accounts(filter: {accountTag: $acc}) {
                     workersInvocationsAdaptive(limit: 200, orderBy: [datetimeHour_ASC],
                       filter: {scriptName: "predator-watchdog", datetime_geq: $start}) {
                       dimensions { datetimeHour } sum { requests errors } } } } }"""
            r = requests.post("https://api.cloudflare.com/client/v4/graphql",
                              headers={**h, "Content-Type": "application/json"},
                              json={"query": q, "variables": {
                                  "acc": cf_acc,
                                  "start": (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")}},
                              timeout=30)
            body = r.json() if r.content else {}
            if body.get("errors"):
                print(f"  invocations    : GraphQL refusé ({str(body['errors'])[:120]}) — "
                      "jeton sans « Account Analytics Read » ?")
            else:
                rows = ((((body.get("data") or {}).get("viewer") or {}).get("accounts") or [{}])[0]
                        .get("workersInvocationsAdaptive") or [])
                total = sum(x["sum"]["requests"] for x in rows)
                erreurs = sum(x["sum"]["errors"] for x in rows)
                derniere = rows[-1]["dimensions"]["datetimeHour"] if rows else None
                print(f"  invocations    : {total} sur 24 h ({erreurs} en erreur) — nominal ≈ 144 (une / 10 min)")
                if derniere:
                    age_h = (now - datetime.strptime(derniere, "%Y-%m-%dT%H:%M:%SZ")
                             .replace(tzinfo=timezone.utc)).total_seconds() / 3600
                    print(f"  dernière heure avec invocation : {derniere} "
                          f"({'⚠️  MUET depuis ' if age_h > 1.5 else 'il y a '}{age_h:.1f} h)")
                else:
                    print("  ⚠️  AUCUNE invocation sur 24 h")
            # Journal du Worker (Workers Logs, activé par deploy_watchdog_worker
            # le 2026-09-29) : combien de rattrapages PARTIS, combien RETENUS
            # parce que la relecture voyait le run déjà là (lecture périmée).
            t_ms = int(now.timestamp() * 1000)
            compte = {}
            for motif in ("-> dispatch HTTP", "LECTURE PÉRIMÉE", "Error"):
                r = requests.post(
                    f"https://api.cloudflare.com/client/v4/accounts/{cf_acc}/workers/observability/telemetry/query",
                    headers={**h, "Content-Type": "application/json"}, timeout=30,
                    json={"queryId": "ops-watchdog", "view": "events", "limit": 2000,
                          "timeframe": {"from": t_ms - 24 * 3600 * 1000, "to": t_ms},
                          "parameters": {"filters": [{"key": "$metadata.message", "operation": "includes",
                                                      "type": "string", "value": motif}]}})
                ev = ((r.json().get("result") or {}).get("events") or {}).get("events") if r.ok else None
                compte[motif] = None if ev is None else len(ev)
            if all(v is None for v in compte.values()):
                print("  journal 24 h   : illisible (Workers Logs désactivé ? rejouer le déploiement)")
            else:
                print(f"  journal 24 h   : {compte['-> dispatch HTTP']} dispatch(s), "
                      f"{compte['LECTURE PÉRIMÉE']} retenu(s) sur lecture périmée, "
                      f"{compte['Error']} erreur(s) JS")
        except (requests.RequestException, ValueError) as e:
            print(f"  Cloudflare injoignable : {type(e).__name__}")

    print("── 3. Incidents Cloudflare ouverts (Workers) ──")
    try:
        r = requests.get("https://www.cloudflarestatus.com/api/v2/incidents/unresolved.json", timeout=15)
        incs = [i for i in r.json().get("incidents", [])
                if "worker" in (i.get("name", "") + " ".join(c.get("name", "") for c in i.get("components", []))).lower()]
        for i in incs:
            print(f"  ⚠️  {i['name']} — {i['status']} depuis {i['created_at'][:16]}")
        if not incs:
            print("  aucun")
    except (requests.RequestException, ValueError) as e:
        print(f"  cloudflarestatus.com injoignable : {type(e).__name__}")

    print("── 4. Ce que ça donne côté GitHub ──")
    if pat:
        try:
            r = requests.get(f"https://api.github.com/repos/{repo}/actions/runs",
                             params={"event": "workflow_dispatch", "per_page": 1}, headers=gh, timeout=20)
            runs = r.json().get("workflow_runs", []) if r.ok else []
            if runs:
                age_h = (now - datetime.strptime(runs[0]["created_at"], "%Y-%m-%dT%H:%M:%SZ")
                         .replace(tzinfo=timezone.utc)).total_seconds() / 3600
                print(f"  dernier dispatch du Worker : {runs[0]['created_at']} "
                      f"{runs[0].get('name', '')} ({age_h:.1f} h)")
            else:
                print(f"  dispatches : {'aucun' if r.ok else 'HTTP ' + str(r.status_code)}")
        except (requests.RequestException, ValueError) as e:
            print(f"  GitHub injoignable : {type(e).__name__}")
    slot = due_slot(now)
    servi = None
    if SB_SRV:
        rows = _rest("GET", "meta", params={"key": f"eq.{SLOT_META_KEY}", "select": "value"})
        servi = rows[0]["value"] if rows else None
    retard = (now - datetime.fromisoformat(slot).replace(tzinfo=timezone.utc)).total_seconds() / 60
    print(f"  créneau standard dû : {slot[11:]} (il y a {retard:.0f} min) — "
          f"{'SERVI' if servi == slot else '⚠️  NON SERVI (dernier servi : ' + str(servi or '?')[11:] + ')'}"
          if SB_SRV else f"  créneau standard dû : {slot[11:]} — SUPABASE_SERVICE_KEY absent, marque illisible")
    print("Rattrapage manuel si le Worker est muet : `gh workflow run closing_line.yml` ; "
          "`gh workflow run scan.yml -f mode=reprice` ; `gh workflow run scan.yml -f mode=standard` "
          "seulement si le créneau dû n'est pas servi (il paie).")


def doctor():
    print(f"Supabase projet  : {REF}  ({SB_URL})")
    print(f"  SERVICE_KEY    : {'présent' if SB_SRV else 'ABSENT  → secrets/meta/signals indisponibles'}")
    print(f"  ACCESS_TOKEN   : {'présent' if SB_PAT else 'ABSENT  → sql/migrate indisponibles'}")
    print(f"Vercel projet    : {VC_PROJ}{' (team ' + VC_TEAM + ')' if VC_TEAM else ''}")
    print(f"  VERCEL_TOKEN   : {'présent' if VC_TOKEN else 'ABSENT  → deployments/env/redeploy indisponibles'}")
    print("Chien de garde   : predator-watchdog (Cloudflare)")
    for var in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "GITHUB_PAT"):
        print(f"  {var:<21}: {'présent' if os.environ.get(var) else 'ABSENT  → watchdog partiel'}")
    if SB_SRV:
        try:
            _rest("GET", "meta", params={"select": "key", "limit": "1"})
            print("  PostgREST      : OK (service_role accepté)")
        except SystemExit:
            print("  PostgREST      : ÉCHEC (clé refusée ?)")
    if SB_PAT:
        try:
            sb_sql("select 1 as ok")
            print("  Management API : OK")
        except SystemExit:
            print("  Management API : ÉCHEC (token refusé ?)")
    if VC_TOKEN:
        try:
            _vc("GET", f"/v9/projects/{VC_PROJ}")
            print("  Vercel API     : OK")
        except SystemExit:
            print("  Vercel API     : ÉCHEC (token refusé ou projet introuvable — essayer `vercel projects`)")


def status():
    from core.odds_api import candidate_keys, probe_key  # noqa: E402
    print("── OddsAPI pool ──")
    keys = candidate_keys()
    if not keys:
        print("  aucune clé (ni app_secrets ni env)")
    for i, k in enumerate(keys, 1):
        ok, d = probe_key(k)
        print(f"  #{i} …{k[-4:]}  {'OK   ' if ok else 'MORTE'} {d}")
    if SB_SRV:
        print("── Signaux ──")
        sb_signals(["7"])
        print("── Seuils (meta.threshold_*) ──")
        sb_meta(["threshold_"])
        print("── Horodatages incident (meta.alert_* / harvest_empty_at) ──")
        # Les tampons de dé-doublonnage Telegram (`alert_signal_<empreinte>`,
        # un par pari annoncé) ne sont pas des incidents : comptés, pas listés.
        rows = _rest("GET", "meta", params={"select": "key,value,updated_at", "order": "key",
                                            "key": "like.alert_%"})
        for r in rows:
            if not r["key"].startswith("alert_signal_"):
                print(f"{r['key']:<32} {str(r.get('value') or '')[:70]:<70} "
                      f"{str(r.get('updated_at') or '')[:19]}")
        n_sig = sum(1 for r in rows if r["key"].startswith("alert_signal_"))
        print(f"{'alert_signal_* (dédup Telegram)':<32} {n_sig} tampon(s) — purgés après 7 j par le moteur")
        sb_meta(["harvest_"])
    if VC_TOKEN:
        print("── Vercel ──")
        vc_deployments(["3"])


def ligues(args):
    """Catalogue OddsAPI des ligues d'un sport, avec le nombre de matchs à
    venir et ce que coûterait leur scan — 0 CRÉDIT (/v4/sports et
    /v4/sports/<clé>/events sont gratuits, comme le pré-vol du moteur).

    Sert la règle 13 : « une source n'entre qu'avec budget chiffré ». Une
    ligue ne se juge pas sur son nom mais sur (a) combien de matchs elle
    fournit par semaine, (b) combien de ces matchs sont JOUABLES (coup
    d'envoi au-delà de T-2h30, sinon le signal sort fantôme), (c) ce que
    coûtent ses cotes. Défaut : soccer, 7 jours.
    """
    from core.odds_api import (candidate_keys, SPORT_KEYS, BASE_URL,      # noqa: E402
                               league_cost, _MARKETS_BY_SPORT)
    import requests                                                        # noqa: E402
    from datetime import datetime, timedelta, timezone                     # noqa: E402

    prefixe = (args[0] if args else "soccer").rstrip("_") + "_"
    jours = int(args[1]) if len(args) > 1 else 7
    keys = candidate_keys()
    if not keys:
        die("aucune cle OddsAPI (ni app_secrets ni environnement)")
    key = keys[0]
    r = requests.get(f"{BASE_URL}/sports/", params={"apiKey": key}, timeout=20)
    if r.status_code != 200:
        die(f"catalogue HTTP {r.status_code}")
    reste_avant = r.headers.get("x-requests-remaining")
    cat = [s for s in (r.json() or [])
           if str(s.get("key", "")).startswith(prefixe) and s.get("active")]

    now = datetime.now(timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    t_from, t_to = now.strftime(fmt), (now + timedelta(days=jours)).strftime(fmt)
    jouable_des = (now + timedelta(minutes=150)).strftime(fmt)

    sport_type = SPORT_KEYS.get(next((k for k in SPORT_KEYS
                                      if k.startswith(prefixe)), ""), "soccer")
    cout = league_cost(sport_type)
    lignes = []
    for s in cat:
        k = s["key"]
        try:
            e = requests.get(f"{BASE_URL}/sports/{k}/events/",
                             params={"apiKey": key, "commenceTimeFrom": t_from,
                                     "commenceTimeTo": t_to}, timeout=15)
            ev = (e.json() or []) if e.status_code == 200 else []
            jouables = sum(1 for x in ev
                           if str(x.get("commence_time", "")) >= jouable_des)
        except Exception:
            ev, jouables = [], 0
        lignes.append((k, str(s.get("title", ""))[:34], len(ev), jouables, ev))

    # COUVERTURE DE REGLEMENT (regle 13 : une ligue qu'on ne sait pas regler
    # est un credit perdu deux fois). Pour chaque ligue candidate, on prend
    # ses prochains matchs et on demande a ESPN puis a LiveScore s'ils les
    # connaissent — exactement la porte `run_engine._reglable`. ESPN se lit
    # UN JOUR PAR REQUETE (regle dure 15 : une plage rend HTTP 400).
    def couverture(cles_evts):
        from core.score_sources import (_espn_jour, fixture_connue,      # noqa: E402
                                        livescore_connait)
        vus, connus = 0, 0
        cache_jour = {}
        for ev in cles_evts[:6]:
            ct = str(ev.get("commence_time", ""))
            nom = f"{ev.get('home_team', '')} vs {ev.get('away_team', '')}"
            if not ct or "vs" == nom.strip():
                continue
            jour = ct[:10].replace("-", "")
            if jour not in cache_jour:
                try:
                    cache_jour[jour] = _espn_jour("soccer/all", jour)
                except Exception:
                    cache_jour[jour] = []
            vus += 1
            if fixture_connue(nom, cache_jour[jour]):
                connus += 1
            else:
                try:
                    if livescore_connait(nom, "soccer", ct[:10]):
                        connus += 1
                except Exception:
                    pass
        return vus, connus

    lignes.sort(key=lambda x: -x[2])
    deja = set(SPORT_KEYS)
    print(f"-- Catalogue {prefixe}* sur {jours} j -- marches « "
          f"{_MARKETS_BY_SPORT.get(sport_type, 'h2h')} » = {cout} credits par scan de ligue --")
    print(f"{'cle':40s} {'titre':30s} {'matchs':>6s} {'jouab':>6s} {'cred/sem':>8s} "
          f"{'reglables':>10s}  scannee")
    tot_nouveaux = 0
    for k, t, n, j, evts in lignes:
        # Une ligue DEJA scannee est affichee meme a 0 match : « ma ligue
        # dort-elle cette semaine ? » est la premiere question quand
        # l'emission tombe (treve internationale, intersaison).
        if n == 0 and k not in deja:
            continue
        # Une ligue n'est payee que les jours ou elle a un match jouable :
        # le pre-vol saute les autres. Majorant : 1 scan payant par jour avec
        # match (le plafond par creneau empeche d'y revenir huit fois).
        sem = cout * min(jours, max(1, j)) if j else 0
        marque = "OUI" if k in deja else ""
        if not marque and j:
            tot_nouveaux += sem
        vus, connus = couverture(evts) if (j and k not in deja) else (0, 0)
        cov = f"{connus}/{vus}" if vus else "-"
        print(f"{k:40s} {t[:30]:30s} {n:6d} {j:6d} {sem:8d} {cov:>10s}  {marque}")
    n_new = len([x for x in lignes if x[2] and x[0] not in deja])
    print(f"\n{n_new} ligue(s) hors scan avec au moins un match ; les ajouter "
          f"TOUTES couterait ~{tot_nouveaux} credits/semaine, soit "
          f"{tot_nouveaux / 7:.0f}/jour.")
    print(f"Credits restants sur la cle sondee : {reste_avant} -> "
          f"{r.headers.get('x-requests-remaining')} (la sonde est gratuite).")


def books(args):
    """Quels books cotent RÉELLEMENT une ligue — 1 CRÉDIT OddsAPI (h2h, région
    eu, sans filtre de book), plus 2 requêtes odds-api.io si un slug y est
    donné.

    Écrit le 2026-09-29 : la NFL était payée à chaque créneau et ne rendait
    AUCUN match exploitable — `_parse_event` exige Pinnacle ET un book
    d'exécution, et rien ne disait lequel manquait. `ligues` compte les
    matchs (gratuit) ; `books` dit si ces matchs sont jouables.

        ops.py books americanfootball_nfl [slug-odds-api.io]
    """
    from core.odds_api import (candidate_keys, BASE_URL, PINNACLE_KEY,    # noqa: E402
                               _execution_keys)
    from collections import Counter                                        # noqa: E402
    import requests                                                        # noqa: E402

    sport_key = args[0] if args else "americanfootball_nfl"
    keys = candidate_keys()
    if not keys:
        die("aucune cle OddsAPI (ni app_secrets ni environnement)")
    r = None
    for k in keys:
        r = requests.get(f"{BASE_URL}/sports/{sport_key}/odds/", timeout=20,
                         params={"apiKey": k, "regions": "eu", "markets": "h2h",
                                 "oddsFormat": "decimal"})
        if r.status_code not in (401, 403, 422):
            break
    if r is None or r.status_code != 200:
        die(f"OddsAPI {sport_key} : HTTP {r.status_code if r is not None else '?'}")
    evs = r.json() or []
    compte = Counter(b.get("key") for e in evs for b in e.get("bookmakers") or [])
    exe = _execution_keys()
    jouables = sum(1 for e in evs
                   if {b.get("key") for b in e.get("bookmakers") or []} >= {PINNACLE_KEY}
                   and any(b.get("key") in exe for b in e.get("bookmakers") or []))
    print(f"── OddsAPI {sport_key} (région eu, h2h) — {len(evs)} match(s) ──")
    for book, n in compte.most_common():
        marque = " ← sharp" if book == PINNACLE_KEY else (" ← exécution" if book in exe else "")
        print(f"  {book:24s} {n:4d}{marque}")
    print(f"  exploitables par le moteur (Pinnacle + {'/'.join(exe)}) : {jouables}/{len(evs)}")
    print(f"  crédit dépensé : {r.headers.get('x-requests-last')} — restants sur la clé : "
          f"{r.headers.get('x-requests-remaining')}")

    if len(args) > 1:
        from core import odds_api_io as io                                 # noqa: E402
        from datetime import datetime, timedelta, timezone                 # noqa: E402
        slug = args[1]
        now = datetime.now(timezone.utc)
        pool = io.candidate_keys()
        if not pool:
            die("aucune cle odds-api.io")
        cle = pool[0]
        status, body = io._get("events", cle, {
            "sport": slug,
            "from": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": (now + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "limit": "100"})
        evs = [e for e in (body if isinstance(body, list) else [])
               if str(e.get("status", "")).lower() == "pending"]
        print(f"── odds-api.io « {slug} » — HTTP {status}, {len(evs)} match(s) à venir sur 7 j ──")
        if not evs:
            return
        ligues_io = Counter(str((e.get("league") or {}).get("name", "?")) for e in evs)
        print("  ligues : " + ", ".join(f"{n} {k}" for k, n in ligues_io.most_common(6)))
        ids = ",".join(str(e.get("id")) for e in evs[:10])
        demandes = ",".join(io.usable_bookmakers(cle))
        status, body = io._get("odds/multi", cle, {"eventIds": ids, "bookmakers": demandes})
        for e in (body if isinstance(body, list) else []):
            bk = e.get("bookmakers") or {}
            marches = {b: sorted({str(m.get("name")) for m in (v or [])}) for b, v in bk.items()}
            print(f"  {e.get('home')} vs {e.get('away')} — {marches or 'aucun prix'}")
        print(f"  books demandés : {demandes or 'aucun'} — 2 requêtes dépensées")


def candidats(args):
    """Classement des books CANDIDATS (core/mesure_books) : combien de DNB de
    football passeraient la porte d'émission chez chacun, sur les N derniers
    jours de `meta.mesure_books_AAAAMMJJ`. Lecture seule, 0 crédit.

        ops.py candidats [jours]      # défaut 7
    """
    from core import mesure_books as mb                                    # noqa: E402
    from core.constants import (AH0_VALUE_THRESHOLD, EV_EDGE_FLOOR,          # noqa: E402
                                SUSPECT_EDGE)
    from core.paim_engine import SHARP_PROB_BY_MARKET                       # noqa: E402

    jours = int(args[0]) if args else 7
    rows = _rest("GET", "meta", params={"select": "key,value",
                                        "key": f"like.{mb.META_PREFIX}%",
                                        "order": "key.desc", "limit": str(jours)})
    blobs, cles = [], []
    for r in rows or []:
        try:
            blobs.append(json.loads(r.get("value") or "{}"))
            cles.append(r["key"][len(mb.META_PREFIX):])
        except ValueError:
            continue
    if not blobs:
        die("aucune mesure en base (meta.mesure_books_*) — elle s'écrit aux scans standard")
    seuil = _rest("GET", "meta", params={"select": "value", "key": "eq.threshold_soccer"})
    seuil_foot = float((seuil or [{}])[0].get("value") or 4.0)
    prob_min = SHARP_PROB_BY_MARKET["h2h_soccer"]

    def porte(mesure):
        return mb.passe(mesure, seuil_foot, EV_EDGE_FLOOR, AH0_VALUE_THRESHOLD,
                        SUSPECT_EDGE, prob_min)

    n_matchs = sum(len(b.get("matchs") or {}) for b in blobs)
    print(f"── Books candidats — DNB foot, zone jouable, {len(blobs)} jour(s) "
          f"({min(cles)} → {max(cles)}), {n_matchs} matchs mesurés ──")
    print(f"   porte : EV ≥ {max(0.8, EV_EDGE_FLOOR)} % (cote > {AH0_VALUE_THRESHOLD}) "
          f"ou ≥ {max(seuil_foot, EV_EDGE_FLOOR)} %, ≤ {SUSPECT_EDGE} %, "
          f"prob ≥ {prob_min:.0%}, EV pire devig > 0 — plafonds appris non rejoués")
    print(f"   {'book':14s} {'famille':12s} {'cotés':>6s} {'passent':>8s} {'/jour':>6s} "
          f"{'majeures':>9s} {'apport':>7s} {'EV moy':>7s}")
    for r in mb.classement(blobs, porte):
        ev = f"{r['ev_moy']:+.2f}" if r["ev_moy"] is not None else "—"
        print(f"   {r['book']:14s} {r['famille']:12s} {r['cotes']:6d} {r['passent']:8d} "
              f"{r['passent'] / len(blobs):6.1f} {r['majeures']:9d} {r['apport']:7d} {ev:>7s}")
    print("   apport = passe chez ce book et chez AUCUN book de la famille 1xbet")


def chaine(args):
    """Le chemin d'un sport du Tier 2, de bout en bout, SANS rien écrire :
    odds-api.io (prix exécutables) → Matchbook + Smarkets (prix sharp) →
    garde « marché vivant » → garde ESPN « réglable ». Coût : ~4 requêtes
    odds-api.io, 0 crédit OddsAPI (le Pinnacle payé n'est pas rejoué).

    Écrit le 2026-09-29 pour la NFL : aucun match n'entre dans la fenêtre de
    24 h des scans avant le jeudi — `chaine americanfootball 96` montre dès
    maintenant ce qu'un scan en ferait.

        ops.py chaine americanfootball [heures]
    """
    from core import odds_api_io as io                                     # noqa: E402
    from core.matchbook import fetch_matchbook_prices                      # noqa: E402
    from core.smarkets import fetch_smarkets_prices                        # noqa: E402
    import run_engine as eng                                               # noqa: E402

    sport = args[0] if args else "americanfootball"
    heures = int(args[1]) if len(args) > 1 else 24
    # Comme le scan (2026-12-01) : une ligue exclue par l'opérateur ne se paie pas.
    from core.source_adapter import LIGUES_EXCLUES_META_KEY, motifs_ligues  # noqa: E402
    exclues = _rest("GET", "meta", params={"select": "value", "key": f"eq.{LIGUES_EXCLUES_META_KEY}"})
    io.declarer_ligues_exclues(motifs_ligues((exclues or [{}])[0].get("value")))
    matchs = io.fetch_sport(sport, hours_ahead=heures)
    print(f"── odds-api.io[{sport}] {heures} h : {len(matchs)} match(s) avec prix exécutable ──")
    sharp: dict = {}
    sharp.update(fetch_matchbook_prices(sports=[sport], hours_ahead=heures))
    # Le comblement du moteur lui-même, pas une copie (règle 6).
    eng._combler_exchange(sharp, fetch_smarkets_prices(sports=[sport], hours_ahead=heures))
    print(f"── exchanges : {len(sharp)} prix sharp (Matchbook puis Smarkets) ──")

    class _Muet:
        def info(self, *a, **k):
            pass
        warning = info

    eng._enrich_from_exchange(matchs, sharp, _Muet())
    # Le périmètre du moteur lui-même, pas une copie (règle 6) : ESPN (deux
    # camps exigés hors football depuis le 2026-10-01) PUIS LiveScore, qui
    # admet ce qu'ESPN ne couvre pas — football depuis le 2026-09-21, tennis
    # et hockey depuis le 2026-11-10. Jusqu'à ce jour cet outil n'appelait que
    # `_reglable` (ESPN seul) et sous-comptait ce que le scan garde.
    # sb=None : ni alerte Telegram, ni lecture de meta.
    gardes = {id(m) for m in eng._filtrer_perimetre(list(matchs), _Muet(), (), sb=None)}
    exploitables = 0
    for m in sorted(matchs, key=lambda x: str(x.get("commence_time", ""))):
        vivant = eng._marche_vivant(m)
        reglable = id(m) in gardes or not vivant
        ok = id(m) in gardes and bool(m.get("odds_pinnacle"))
        exploitables += ok
        pin = m.get("odds_pinnacle") or {}
        soft = m.get("odds_1xbet") or {}
        print(f"  {'✅' if ok else '❌'} {str(m.get('commence_time', ''))[:16]} {m.get('sport'):17s} "
              f"{m['match'][:52]:52s} 1xbet {soft.get('1', 0):.2f}/{soft.get('2', 0):.2f} "
              f"sharp {pin.get('1', 0):.2f}/{pin.get('2', 0):.2f} ({m.get('_exchange') or '—'}) "
              f"{'' if reglable else 'NON RÉGLABLE'}"
              f"{' +totals' if m.get('totals_pinnacle') and m.get('totals_1xbet') else ''}"
              f"{' +spreads' if m.get('spreads_pinnacle') and m.get('spreads_1xbet') else ''}")
    print(f"\n{exploitables}/{len(matchs)} match(s) exploitables par le moteur "
          f"(prix exécutable + prix sharp + réglable). Le Pinnacle payé à OddsAPI "
          f"s'y ajoute au créneau NFL (jeudi/dimanche/lundi soir).")


def noms():
    """Les signaux ACTIFS se régleront-ils PAR LEUR NOM ?

    Règle opérateur du 2026-10-02 : toujours vérifier les noms entre sources
    (ordre des mots, sponsor, anglais / français / langue locale). Trois
    défauts du même jour venaient tous d'un nom : « CD Inca » / « Inca
    Aruba », « Xinran Sun » / « Sun Xinran », « Czech Republic » / « Czechia ».

    Pour chaque match actif : lit ESPN (jour du match et veille — ESPN date
    les sports américains à l'heure locale) et, au football, la journée
    LiveScore, puis demande à `score_sources.diagnostic_noms` combien de
    candidats sont appariés sur les DEUX camps. Un seul = réglable ; zéro avec
    des « proches » = un nom à vérifier, AVANT que l'audit ne sorte stérile.

    LECTURE SEULE et HORS BUDGET : les requêtes ne passent pas par les
    compteurs `daily_quota` (une par sport et par jour de match, quelques
    unités par appel) et rien n'est écrit en base."""
    import urllib.request                                          # noqa: E402
    from core import score_sources as ss                           # noqa: E402

    def _lecture_directe(url, _bucket, _budget, source=None):
        entetes = dict(ss._SOURCE_HEADERS.get(source or "", {"User-Agent": "Mozilla/5.0"}))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=entetes),
                                        timeout=40) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:                                     # noqa: BLE001
            print(f"  (source muette : {url.split('?')[0]} — {e})")
            return None

    ss._get_json = _lecture_directe
    lignes = _rest("GET", "signals", params={
        "select": "match,sport,league,match_time,is_shadow", "status": "eq.active",
        "order": "match_time.asc"}) or []
    matchs: dict = {}
    for r in lignes:
        matchs.setdefault((r.get("match") or "", r.get("sport") or ""), r)
    print(f"── Noms : {len(matchs)} match(s) actif(s) ──")
    a_verifier = 0
    for (match, sport), r in matchs.items():
        jour = str(r.get("match_time") or "")[:10]
        if len(jour) != 10:
            print(f"  ?  {match} — sans heure de match, non vérifié")
            continue
        veille = (datetime.fromisoformat(jour) - timedelta(days=1)).date().isoformat()
        espn = ss.fixtures_espn(sport, veille, jour)
        segment = ss._LS_SPORTS.get(sport)
        ls = ss._livescore_du_jour(segment, jour) if segment else None
        d = ss.diagnostic_noms(match, espn, ls)
        total = d["espn"] + d["livescore"]
        if espn is None and ls is None:
            print(f"  –  {match} ({sport}) — aucune source de scores à lire pour ce sport")
        elif total and max(d["espn"], d["livescore"]) == 1:
            ou = " + ".join(n for n in ("espn", "livescore") if d[n])
            print(f"  ✓  {match} ({sport}, {jour}) — {ou}")
        elif total:
            a_verifier += 1
            print(f"  ⚠  {match} ({sport}, {jour}) — PLUSIEURS candidats "
                  f"(espn {d['espn']}, livescore {d['livescore']}) : le règlement refusera")
        else:
            a_verifier += 1
            print(f"  ⚠  {match} ({sport}, {jour}) — AUCUN candidat à deux camps"
                  + (" ; un seul camp reconnu chez :" if d["proches"] else " ; aucun nom proche (ligue absente ?)"))
            for p_ in d["proches"][:5]:
                print(f"       {p_}")
    print(f"{a_verifier} match(s) à vérifier" if a_verifier else "Tous les noms s'apparient.")


def revues(_args):
    """Les dates de contrôle écrites dans le code (core/revues : pourquoi,
    comment une date est reconnue). DÉRIVÉ du dépôt, lecture seule."""
    from core import revues as rv                                              # noqa: E402

    aujourdhui = datetime.now(timezone.utc).date()
    liste = rv.revues_du_depot(pathlib.Path(__file__).resolve().parent.parent)
    depassees = [r for r in liste if r["date"] < aujourdhui]
    a_venir = [r for r in liste if r["date"] >= aujourdhui]
    print(f"── Dates de contrôle écrites dans le code — {len(a_venir)} à venir, {len(depassees)} dépassée(s) ──")
    for titre, lot in (("À VENIR", a_venir), ("DÉPASSÉES (faites ? alors la date est à réécrire ou à retirer)", depassees)):
        print(titre)
        for r in lot:
            print(f"  {r['date'].isoformat()}  {rv.etat(r['date'], aujourdhui):<18} "
                  f"{r['fichier']}:{r['ligne']:<5} {r['texte'][:92]}")
        if not lot:
            print("  (aucune)")


def baisse(args):
    """« Le book a baissé son prix après le signal » : ces paris gagnent-ils
    plus ? Prix à la PREMIÈRE vue (`ouverture_cote`) contre le dernier relevé
    (`xbet_odd`), paris ENVOYÉS. Mesuré le 2026-12-01 (matchs du 24/10 au
    30/11) : baissé de 0,5 % ou plus, 69-31 ; inchangé, 295-190 ; monté, 9-9.
    LECTURE SEULE — rien n'en dépend dans le moteur."""
    from core.learning_layer import calibration_stats                          # noqa: E402
    from core.stats_utils import wilson_ci                                     # noqa: E402

    try:
        jours = int(args[0]) if args else 45
    except ValueError:
        die("usage : ops.py baisse [jours]")
    depuis = (datetime.now(timezone.utc) - timedelta(days=jours)).isoformat()
    colonnes = ("outcome, xbet_odd as odds, ouverture_cote, sharp_prob, ouverture_sharp_prob, "
                "closing_pinnacle_price, closing_source")
    filtre = (f"match_time >= '{depuis}' and is_shadow is false and outcome in ('WIN','LOSS') "
              f"and ouverture_cote > 1 and xbet_odd > 1")
    lignes = sb_sql(f"select {colonnes} from signals where {filtre} union all "
                    f"select {colonnes} from signals_archive where {filtre}") or []

    def _groupe(r):
        d = (float(r["odds"]) / float(r["ouverture_cote"]) - 1) * 100
        return "baissé de 0,5 % ou plus" if d <= -0.5 else ("monté de 0,5 % ou plus" if d >= 0.5 else "inchangé")

    print(f"── Prix du book entre la première vue et le dernier relevé — paris envoyés, matchs des {jours} derniers jours ──")
    print(f"{'':<26}{'n':>5}  {'bilan':<8} {'réussite':>8}  {'Wilson 95 %':<14} {'annon.':>6}  {'z':>6}  "
          f"{'u. 1er prix':>11}  {'u. dernier':>10}")
    for titre in ("baissé de 0,5 % ou plus", "inchangé", "monté de 0,5 % ou plus"):
        g = [r for r in lignes if _groupe(r) == titre]
        if not g:
            print(f"{titre:<26}{0:>5}")
            continue
        w = sum(1 for r in g if r["outcome"] == "WIN")
        cal = calibration_stats(g)
        bas, haut = wilson_ci(w, len(g))
        u1 = sum(float(r["ouverture_cote"]) - 1 if r["outcome"] == "WIN" else -1.0 for r in g)
        u2 = sum(float(r["odds"]) - 1 if r["outcome"] == "WIN" else -1.0 for r in g)
        z = "—" if cal["z"] is None else f"{cal['z']:+.2f}"
        print(f"{titre:<26}{len(g):>5}  {w:>3}-{len(g) - w:<4} {100 * w / len(g):>7.1f}%  "
              f"[{100 * bas:.1f} ; {100 * haut:.1f}]  {cal['attendus']:>6.1f}  {z:>6}  {u1:>+11.2f}  {u2:>+10.2f}")
    print("Critère fixé d'avance : à 200 paris « baissé » (100 au 2026-12-01), l'écart de réussite avec « inchangé » tient-il "
          "(Wilson bas de « baissé » au-dessus de la réussite d'« inchangé ») ? Si oui, le dire à l'opérateur avant "
          "toute décision sur la relecture du prix. Rien n'est appliqué ici.")


def relecture(_args):
    """Relecture du prix avant envoi, MODE OBSERVATION : que valent les paris
    qu'elle aurait retirés ? — core.constants.RELECTURE_APPLIQUEE (pourquoi,
    critère). Rapproche `meta.relecture_journal` de l'issue des paris.
    LECTURE SEULE : rien n'est écrit, rien ne change à l'envoi."""
    from core.constants import RELECTURE_APPLIQUEE                             # noqa: E402

    brut = _rest("GET", "meta", params={"select": "value", "key": "eq.relecture_journal"})
    try:
        journal = json.loads(((brut or [{}])[0].get("value") or "[]").strip('"')) or []
    except (ValueError, AttributeError):
        journal = []
    print(f"── Relecture du prix avant envoi — mode {'APPLIQUÉ' if RELECTURE_APPLIQUEE else 'OBSERVATION'}"
          f" — {len(journal)} relecture(s) au journal ──")
    if not journal:
        print("(journal vide : aucun pari nouveau né d'un tick REPRICE depuis la mise en service)")
        return
    # Une ligne par pari : la DERNIÈRE relecture d'un (match, marché) fait foi.
    par_pari = {(j.get("match_id"), j.get("market_key")): j for j in journal}
    ids = sorted({str(k[0]).replace("'", "''") for k in par_pari if k[0]})
    liste = ", ".join(f"'{i}'" for i in ids)
    colonnes = "match_id, market_key, outcome, xbet_odd, is_shadow"
    lignes = sb_sql(f"select {colonnes} from signals where match_id in ({liste}) union all "
                    f"select {colonnes} from signals_archive where match_id in ({liste})") if ids else []
    issue = {(r.get("match_id"), r.get("market_key")): r for r in (lignes or [])
             if r.get("outcome") in ("WIN", "LOSS") and not r.get("is_shadow")}
    print(f"{'':<34}{'paris':>6}  {'réglés':>6}  {'bilan':<7} {'u. prix envoyé':>14}  {'u. prix relu':>12}  {'écart de prix':>13}")
    for cle, titre in (("confirme", "confirmés au prix relu"), ("retire", "auraient été retirés"),
                       ("non_relu", "partis sans relecture")):
        paris = [j for j in par_pari.values() if j.get("issue") == cle]
        regles = [(j, issue[(j.get("match_id"), j.get("market_key"))]) for j in paris
                  if (j.get("match_id"), j.get("market_key")) in issue]
        g = sum(1 for _, r in regles if r["outcome"] == "WIN")
        u = sum(float(j["ancien"]) - 1 if r["outcome"] == "WIN" else -1.0 for j, r in regles)
        relus = [(j, r) for j, r in regles if j.get("relu")]
        u_relu = sum(float(j["relu"]) - 1 if r["outcome"] == "WIN" else -1.0 for j, r in relus)
        ecarts = [(float(j["relu"]) / float(j["ancien"]) - 1) * 100 for j in paris if j.get("relu") and j.get("ancien")]
        print(f"{titre:<34}{len(paris):>6}  {len(regles):>6}  {g:>3}-{len(regles) - g:<3} {u:>+14.2f}  "
              f"{(f'{u_relu:+.2f}' if relus else '—'):>12}  "
              f"{(f'{sum(ecarts) / len(ecarts):+.2f} %' if ecarts else '—'):>13}")
    print("Critère fixé d'avance : à 100 paris relus (confirmés + retirés) ou au 2026-12-22, comparer la réussite "
          "des « auraient été retirés » à celle des confirmés. Appliquer la relecture = instruction opérateur.")


def justesse(args):
    """Les paris refusés JUSTE sous la barre gagnent-ils ? — fantômes
    `sous_seuil` et `pire_cas` (core.constants.REFUS_DE_JUSTESSE : pourquoi,
    garanties, critère fixé d'avance), contre les paris ENVOYÉS de la même
    période. LECTURE SEULE : rien n'est écrit, aucun seuil ne bouge ici."""
    from core.constants import (RAISONS_REFUS_DE_JUSTESSE, REFUS_MARGE_PTS,   # noqa: E402
                                REFUS_MAX_PAR_SCAN)
    from core.learning_layer import calibration_stats                          # noqa: E402

    try:
        jours = int(args[0]) if args else 60
    except ValueError:
        die("usage : ops.py justesse [jours]")
    depuis = (datetime.now(timezone.utc) - timedelta(days=jours)).isoformat()
    raisons = ", ".join(f"'{r}'" for r in RAISONS_REFUS_DE_JUSTESSE)
    colonnes = ("sport, outcome, status, xbet_odd as odds, sharp_prob, ouverture_sharp_prob, edge_pct, "
                "closing_pinnacle_price, closing_source, is_shadow, shadow_reason")
    lignes = sb_sql(
        f"select {colonnes} from signals where match_time >= '{depuis}' "
        f"and (shadow_reason in ({raisons}) or is_shadow is false) union all "
        f"select {colonnes} from signals_archive where match_time >= '{depuis}' "
        f"and (shadow_reason in ({raisons}) or is_shadow is false)") or []

    def _ligne(titre, rows):
        regles = [r for r in rows if r.get("outcome") in ("WIN", "LOSS") and r.get("odds")]
        if not regles:
            return f"{titre:<34}{0:>5}  (aucun réglé, {len(rows)} en attente)"
        cal = calibration_stats(regles)
        g = sum(1 for r in regles if r["outcome"] == "WIN")
        u = sum(float(r["odds"]) - 1 if r["outcome"] == "WIN" else -1.0 for r in regles)
        ev = sum(float(r.get("edge_pct") or 0) for r in regles) / len(regles)
        z = "—" if cal["z"] is None else f"{cal['z']:+.2f}"
        return (f"{titre:<34}{len(regles):>5}  {g:>3}-{len(regles) - g:<3} {u:>+7.2f}  "
                f"{cal['attendus']:>6.1f}  {z:>6}  {ev:>+6.2f}   {len(rows) - len(regles)} en attente")

    print(f"── Refus de justesse — matchs des {jours} derniers jours (bande : {REFUS_MARGE_PTS:.1f} pt sous le "
          f"seuil ; au plus {REFUS_MAX_PAR_SCAN} par scan standard) ──")
    print(f"{'':<34}{'n':>5}  {'bilan':<7} {'unités':>7}  {'annon.':>6}  {'z':>6}  {'EV moy':>6}")
    for raison in RAISONS_REFUS_DE_JUSTESSE:
        du_type = [r for r in lignes if r.get("shadow_reason") == raison]
        print(_ligne(raison, du_type))
        for sport in sorted({r.get("sport") for r in du_type}):
            print(_ligne(f"  {sport}", [r for r in du_type if r.get("sport") == sport]))
    print(_ligne("ENVOYÉS (repère)", [r for r in lignes if not r.get("is_shadow")]))
    print("Critère fixé d'avance, par raison : à 150 réglés (ou au 2027-01-31), z ≥ 0 ET unités > 0 → "
          "proposer à l'opérateur d'abaisser cette barre ; z < −1 → la barre est juste, retirer la mesure.")


def marche(args):
    """Par LIGUE : le réalisé contre l'annoncé (z) et la dérive du prix sharp
    depuis l'ouverture (t) — core/marche_ligues (pourquoi, seuils de lecture,
    comparaisons multiples, revue).

    Recommandés de la zone jouable, matchs des `jours` derniers jours (défaut
    100), périmètre VIVANT seulement (une ligue retirée ne se relit pas).
    LECTURE SEULE : rien n'est écrit, aucune source externe n'est appelée, et
    aucun drapeau ne change une émission."""
    from core import marche_ligues as ml                           # noqa: E402
    from core.learning_layer import _LEDGER_SELECT_OUVERTURE       # noqa: E402
    from core.source_adapter import (LIGUES_EXCLUES_META_KEY,      # noqa: E402
                                     hors_perimetre_vivant, motifs_ligues)

    try:
        jours = int(args[0]) if args else 100
    except ValueError:
        die("usage : ops.py marche [jours]")
    depuis = (datetime.now(timezone.utc) - timedelta(days=jours)).isoformat()
    colonnes = ", ".join(f"l.{c.strip()}" for c in _LEDGER_SELECT_OUVERTURE.split(","))
    lignes = sb_sql(
        # signal_created_at : la dérive retire les corrections domicile / favori
        # posées sur sharp_prob à partir de leur date de mise en service.
        f"select {colonnes}, l.is_shadow, coalesce(s.created_at, a.created_at) as signal_created_at "
        f"from ai_learning_ledger l "
        f"left join signals s on s.id = l.signal_id "
        f"left join signals_archive a on a.id = l.signal_id "
        f"where coalesce(s.match_time, a.match_time, l.created_at::text) >= '{depuis}'") or []
    exclues = _rest("GET", "meta", params={"select": "value", "key": f"eq.{LIGUES_EXCLUES_META_KEY}"})
    motifs = motifs_ligues((exclues or [{}])[0].get("value"))
    from core.odds_api import sports_au_perimetre                  # noqa: E402
    au_perimetre = sports_au_perimetre()
    vivantes = [r for r in lignes if r.get("sport") in au_perimetre
                and not hors_perimetre_vivant(r.get("sport"), r.get("league"), motifs)]
    res = ml.marche_par_ligue(vivantes)

    def _f(v, fmt):
        return "—" if v is None else format(v, fmt)

    def _ligne(d):
        return (f"{str(d['ligue'])[:34]:<35}{d['n']:>4}  {d['gagnes']:>3}-{d['perdus']:<3} {d['unites']:>+7.2f}"
                f"  {_f(d['attendus'], '.1f'):>6}  {_f(d['z'], '+.2f'):>6}   {_f(d['derive_moy'], '+.2f'):>6}"
                f"  {_f(d['t_derive'], '+.2f'):>6}  {_f(d['part_positive'], '.0%'):>5}   {d['lecture']}")

    print(f"── Le marché par ligue — recommandés en zone jouable, matchs des {jours} derniers jours "
          f"({len(vivantes)} lignes lues, {len(lignes) - len(vivantes)} hors périmètre vivant écartées) ──")
    print(f"{'ligue':<35}{'n':>4}  {'bilan':<7} {'unités':>7}  {'annon.':>6}  {'z':>6}   {'dérive':>6}  {'t':>6}  {'>0':>5}   lecture")
    for d in res["ligues"]:
        print(_ligne(d))
    for cle in ("autres", "ensemble"):
        if res[cle]:
            print(_ligne(res[cle]))
    print(f"« contre » : z ≤ {ml.Z_CONTRE:+.0f} ou t ≤ {ml.T_CONTRE:+.0f} à {ml.MIN_DECISION} paris ou plus ; "
          f"« à surveiller » : z ≤ {ml.Z_SURVEILLANCE:+.0f} et dérive négative à {ml.MIN_SURVEILLANCE} ou plus.")
    print(f"Comparaisons multiples : ~{res['faux_positifs_attendus']} ligue(s) « contre » attendue(s) par HASARD "
          f"à cette lecture. Un drapeau est une raison de regarder, pas une preuve ; "
          f"retirer une ligue reste une décision opérateur.")


def nba(args):
    """NBA : la ligne prise contre la ligne de CLÔTURE, en points.

    Le juge à lire à la place du gagné/perdu (core/points_cloture : pourquoi,
    budget, critère de retrait). Pour chaque handicap ou total NBA réglé des
    `jours` derniers jours (défaut 30) : le scoreboard ESPN du jour (un jour
    par requête, règle 15), puis le résumé du match, dont `pickcenter` porte
    la clôture DraftKings.

    LECTURE SEULE et HORS BUDGET des runners : lecture directe, sans les
    compteurs `daily_quota`, plafonnée à points_cloture.REQUETES_MAX requêtes
    par appel ; rien n'est écrit en base."""
    import urllib.request                                          # noqa: E402
    from core import points_cloture as pc                          # noqa: E402
    from core import score_sources as ss                           # noqa: E402
    from core.constants import TAX_RATE                            # noqa: E402
    from core.settlement import _ligne_du_libelle                  # noqa: E402
    from core.source_adapter import ligue_nba, presaison_nba_par_libelle  # noqa: E402

    try:
        jours = int(args[0]) if args else 30
    except ValueError:
        die("usage : ops.py nba [jours]")
    requetes = {"n": 0}

    def _lecture_directe(url, _bucket, _budget, source=None):
        if requetes["n"] >= pc.REQUETES_MAX:
            return None
        requetes["n"] += 1
        entetes = dict(ss._SOURCE_HEADERS.get(source or "", {"User-Agent": "Mozilla/5.0"}))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=entetes),
                                        timeout=40) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:                                     # noqa: BLE001
            print(f"  (source muette : {url.split('?')[0]} — {e})")
            return None

    ss._get_json = _lecture_directe
    depuis = (datetime.now(timezone.utc) - timedelta(days=jours)).isoformat()
    colonnes = "id, match, league, sport, market_key, selection_name, xbet_odd, outcome, is_shadow, match_time"
    lignes = sb_sql(
        f"select {colonnes} from signals where sport = 'basketball' and outcome in ('WIN','LOSS') "
        f"and match_time >= '{depuis}' union all "
        f"select {colonnes} from signals_archive where sport = 'basketball' "
        f"and outcome in ('WIN','LOSS') and match_time >= '{depuis}'") or []
    paris = [r for r in lignes
             if ligue_nba(r.get("sport"), r.get("league"))
             and not presaison_nba_par_libelle(r.get("sport"), r.get("league"))
             and (r.get("market_key") or "").startswith(("totals_", "spreads_"))]

    resumes: dict = {}

    def _match(r):
        """(lignes de clôture, score dom, score ext, domicile en premier) ou None."""
        cotes = ss._split(r.get("match") or "")
        jour = str(r.get("match_time") or "")[:10]
        if not cotes or len(jour) != 10:
            return None
        candidats = []
        for j in ss._jours(jour):
            for ev in ss._espn_jour(pc.CHEMIN_ESPN, j.replace("-", "")):
                for comp in ss._espn_competitions(ev):
                    if not ((comp.get("status") or {}).get("type") or {}).get("completed"):
                        continue
                    for sens, (a, b) in ((True, cotes), (False, cotes[::-1])):
                        paire = ss._espn_paire(comp, a, b)
                        if paire:
                            candidats.append((comp.get("date") or ev.get("date"), ev.get("id"),
                                              paire, sens))
        choisi = pc.le_plus_proche(candidats, r.get("match_time"))
        if not choisi:
            return None
        _date, ev_id, paire, sens = choisi
        try:
            dom, ext = int(paire[0].get("score")), int(paire[1].get("score"))
        except (TypeError, ValueError):
            return None
        if ev_id not in resumes:
            resumes[ev_id] = pc.lignes_du_resume(ss._get_json(
                f"{ss.ESPN_BASE}/{pc.CHEMIN_ESPN}/summary?event={ev_id}", "", 0, source="espn"))
        return (resumes[ev_id], dom, ext, sens) if resumes[ev_id] else None

    mesures = []
    for r in paris:
        trouve = _match(r)
        if not trouve:
            continue
        lignes_c, dom, ext, sens = trouve
        m = pc.mesurer(r["market_key"], _ligne_du_libelle(r.get("selection_name") or ""),
                       lignes_c, dom, ext, sens)
        if m:
            mesures.append({**m, "outcome": r["outcome"], "odds": r.get("xbet_odd"),
                            "is_shadow": bool(r.get("is_shadow")),
                            "famille": r["market_key"].split("_")[0]})

    print(f"── NBA : ligne prise contre la clôture DraftKings (ESPN) — {jours} j, "
          f"{len(mesures)}/{len(paris)} paris mesurés, {requetes['n']} requêtes ──")
    if requetes["n"] >= pc.REQUETES_MAX:
        print(f"  ⚠ plafond de {pc.REQUETES_MAX} requêtes atteint : lecture PARTIELLE, réduire [jours]")
    if not mesures:
        print("Aucun pari mesurable.")
        return
    print(pc.EN_TETE)
    for nom, groupe in (
            ("recommandés", [m for m in mesures if not m["is_shadow"]]),
            ("fantômes", [m for m in mesures if m["is_shadow"]]),
            ("tout", mesures),
            ("  handicaps", [m for m in mesures if m["famille"] == "spreads"]),
            ("  totaux", [m for m in mesures if m["famille"] == "totals"]),
            ("avance gardée (> 0)", [m for m in mesures if m["points"] > 0]),
            ("avance perdue (≤ 0)", [m for m in mesures if m["points"] <= 0])):
        print(pc.ligne_de_bilan(nom, pc.bilan(groupe, TAX_RATE)))
    couverture = len(mesures) / len(paris)
    print(f"couverture {couverture * 100:.0f} % (retrait sous {pc.COUVERTURE_MIN * 100:.0f} %, "
          f"revue le {pc.REVUE_LE})"
          + ("" if couverture >= pc.COUVERTURE_MIN else " — ⚠ SOUS LE CRITÈRE DE RETRAIT"))


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "doctor":
        doctor()
    elif cmd == "status":
        status()
    elif cmd == "sources":
        sources()
    elif cmd == "ligues":
        ligues(rest)
    elif cmd == "candidats":
        candidats(rest)
    elif cmd == "books":
        books(rest)
    elif cmd == "chaine":
        chaine(rest)
    elif cmd == "noms":
        noms()
    elif cmd == "revues":
        revues(rest)
    elif cmd == "baisse":
        baisse(rest)
    elif cmd == "relecture":
        relecture(rest)
    elif cmd == "justesse":
        justesse(rest)
    elif cmd == "marche":
        marche(rest)
    elif cmd == "nba":
        nba(rest)
    elif cmd == "wiz":
        wiz(rest)
    elif cmd == "ai":
        ai()
    elif cmd == "watchdog":
        watchdog()
    elif cmd == "secrets-push":
        # `rest`, pas `argv[2:]` : `--run` est argv[1], et l'ancien découpage
        # le perdait — la commande n'a jamais pu réellement envoyer (constaté
        # le 2026-09-04 en ajoutant secrets-prune).
        secrets_push(rest)
    elif cmd == "secrets-prune":
        secrets_prune(rest)
    elif cmd == "supabase":
        sub, a = (rest[0] if rest else ""), rest[1:]
        {"secrets": lambda: sb_secrets(a), "meta": lambda: sb_meta(a),
         "meta-set": lambda: sb_meta_set(a), "signals": lambda: sb_signals(a),
         "sql": lambda: _p(sb_sql(" ".join(a))), "migrate": lambda: sb_migrate(a[0] if a else ""),
         }.get(sub, lambda: die(f"sous-commande supabase inconnue : {sub}"))()
    elif cmd == "vercel":
        sub, a = (rest[0] if rest else ""), rest[1:]
        {"projects": vc_projects, "deployments": lambda: vc_deployments(a),
         "env": lambda: vc_env(a), "redeploy": vc_redeploy,
         }.get(sub, lambda: die(f"sous-commande vercel inconnue : {sub}"))()
    else:
        die(f"commande inconnue : {cmd} (voir --help)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
