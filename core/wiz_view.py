"""
core/wiz_view.py — ce que le DASHBOARD montre de Wiz. Pur, sans réseau.

Séparé de core/wiz_engine.py pour une raison de poids : le moteur importe le
règlement (grille de scores), que la fonction Vercel n'a aucune raison de
charger pour afficher une pastille. Ici : les trois couleurs (UNE
définition, le moteur les importe d'ici — règle n°6), le titre court d'une
pastille, et les deux tableaux de la page /wiz.

Sur le dashboard la pastille est DESSINÉE par le CSS (`.wz-dot.wz-<couleur>`
de predator.css) : ce module ne donne que le nom de la couleur. Les emojis
de `PASTILLES` servent aux journaux et à `ops.py wiz`, jamais aux pages.

RÈGLE DE LA PAGE (dashboard sobre) : la couleur, des chiffres, des libellés
courts. Les arguments sont ceux que le moteur a écrits (`libelle`), jamais
une phrase fabriquée ici. Jamais un taux nu (règle dure n°7) : la réussite
d'une couleur sort avec Wilson et le point mort, par le même noyau que
/performance (`perf_view._bloc_decisif`).

Ce module ne lit NI n'écrit rien : les lignes de `wiz_avis` et du ledger lui
sont passées par api/index.py, qui les lit avec la clé publique.
"""
from __future__ import annotations

VERT, JAUNE, ROUGE = "vert", "jaune", "rouge"
COULEURS = (VERT, JAUNE, ROUGE)
PASTILLES = {VERT: "🟢", JAUNE: "🟡", ROUGE: "🔴"}
SANS_AVIS = "·"                    # journaux : étudié, aucune famille qui pèse n'a pu être lue
LIGNES_MAX = 100                   # paris listés sur /wiz, les plus récents d'abord

# Ce que la page lit de `wiz_avis`. La liste vit ici pour que la route et le
# gardien de la migration (tests/test_wiz_dashboard.py) lisent la même.
COLONNES_AVIS = ("signal_id, match, selection_name, market_key, sport, league, "
                 "match_time, cote_vue, couleur, score, arguments")
_DECISIFS = ("WIN", "LOSS")
_ORDRE = {VERT: 3, JAUNE: 2, ROUGE: 1}   # rang d'affichage ; sans avis = 0, en dernier


def _arguments(args) -> list:
    """Les arguments lisibles d'un avis : des dictionnaires, rien d'autre. Une
    colonne mal formée donne une liste vide, jamais une page blanche."""
    return [a for a in args if isinstance(a, dict)] if isinstance(args, list) else []


def titre_court(args) -> str:
    """Les libellés, bout à bout : l'explication d'une pastille (`title=`)."""
    return " · ".join(str(a["libelle"]) for a in _arguments(args) if a.get("libelle"))


def poser(signaux: list, avis: list) -> int:
    """Pose `wiz` (le nom de la couleur) et `wiz_titre` sur chaque pari qui a
    une COULEUR. Un pari sans avis, ou étudié sans couleur, reste sans pastille :
    jamais une couleur fabriquée. Rend le nombre de pastilles posées. Les
    arguments eux-mêmes ne sont pas attachés au pari (la page d'accueil
    recopie chaque pari dans son script)."""
    par_id = {a.get("signal_id"): a for a in (avis or []) if a.get("couleur") in PASTILLES}
    poses = 0
    for s in signaux:
        a = par_id.get(s.get("id"))
        if a:
            s["wiz"] = a["couleur"]
            s["wiz_titre"] = titre_court(a.get("arguments"))
            poses += 1
    return poses


def avec_resultat(avis: list, ledger: list) -> list:
    """Chaque avis, copié, avec `outcome` lu dans le ledger par `signal_id`
    (None tant que le pari n'est pas réglé). La cote reste celle que Wiz a
    vue (`cote_vue`) : c'est contre elle que l'avis a été rendu."""
    issues: dict = {}
    for r in ledger or []:
        cle = r.get("signal_id")
        # Un pari relancé peut avoir deux lignes : l'issue décisive l'emporte.
        if cle is not None and issues.get(cle) not in _DECISIFS:
            issues[cle] = r.get("outcome")
    return [{**a, "outcome": issues.get(a.get("signal_id"))} for a in (avis or [])]


def par_couleur(avis: list, tax_rate: float) -> list:
    """Une ligne par couleur, dans l'ordre vert, jaune, rouge : avis rendus,
    gagnés–perdus, réussite AVEC Wilson et point mort. `avis` sort de
    `avec_resultat`. Une couleur sans pari réglé garde `win_rate` None."""
    from core.perf_view import _bloc_decisif
    lignes = []
    for couleur in COULEURS:
        rendus = [a for a in avis if a.get("couleur") == couleur]
        decisifs = [{"outcome": a["outcome"], "odds": a.get("cote_vue")}
                    for a in rendus if a.get("outcome") in _DECISIFS]
        lignes.append({**_bloc_decisif(decisifs, tax_rate), "couleur": couleur,
                       "avis": len(rendus)})
    return lignes


def _signe(arg: dict) -> str:
    """« +1 », « −2 », ou vide pour un fait qui ne pèse pas."""
    poids = int(arg.get("poids") or 0)
    if not poids or arg.get("sens") not in ("pour", "contre"):
        return ""
    return f"+{poids}" if arg["sens"] == "pour" else f"−{poids}"


def _rang(a: dict) -> tuple:
    """Du meilleur au pire : vert, jaune, rouge, puis les paris sans avis ;
    dans une couleur le score le plus haut d'abord, puis le coup d'envoi le
    plus récent. Clé d'un tri DÉCROISSANT."""
    couleur = a.get("couleur")
    try:
        score = float(a.get("score") or 0)
    except (TypeError, ValueError):
        score = 0.0
    return (_ORDRE.get(couleur, 0), score if couleur in _ORDRE else 0.0,
            str(a.get("match_time") or ""), a.get("signal_id") or 0)


def lignes(avis: list, limite: int = LIGNES_MAX) -> list:
    """Les paris étudiés, DU MEILLEUR AU PIRE, toujours décroissant (demande
    opérateur du 2026-12-04) : vert, jaune, rouge, sans avis en dernier. La
    page garde les `limite` coups d'envoi les plus récents — le plafond coupe
    par date, jamais par couleur, sinon les rouges sortiraient de la page.
    Chaque ligne porte sa couleur (None = étudié sans avis) et ses arguments
    réduits à (signe, libellé) — ce que la page déplie."""
    recents = sorted(avis or [], key=lambda a: (str(a.get("match_time") or ""), a.get("signal_id") or 0),
                     reverse=True)[:limite]
    out = []
    for a in sorted(recents, key=_rang, reverse=True):
        out.append({
            "signal_id": a.get("signal_id"), "match": a.get("match"), "sport": a.get("sport"),
            "selection": a.get("selection_name"), "market_key": a.get("market_key"),
            "league": a.get("league"), "match_time": str(a.get("match_time") or ""),
            "cote": a.get("cote_vue"),
            "couleur": a.get("couleur") if a.get("couleur") in PASTILLES else None,
            "score": a.get("score"), "outcome": a.get("outcome"),
            "arguments": [{"signe": _signe(x), "libelle": x.get("libelle")}
                          for x in _arguments(a.get("arguments")) if x.get("libelle")],
        })
    return out
