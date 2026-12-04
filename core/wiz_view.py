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

RÈGLE DE LA PAGE /wiz — EXCEPTION au dashboard sobre, demandée par
l'opérateur le 2026-12-04, capture à l'appui (« je ne comprends rien à ceci,
texte explicatif avec toutes les infos, lisible ») : chaque information est
dite en PHRASES simples, avec le nom des équipes, et dit si elle compte pour
ou contre le pari. Les phrases sont TRADUITES ici depuis les libellés du
moteur (`expliquer`) : aucun chiffre n'est inventé, un libellé non reconnu
est rendu tel quel. Pas de jargon (recoupé, poids, point mort…). L'accueil,
lui, reste sobre : la pastille seule.
Jamais un taux nu (règle dure n°7) : la réussite d'une couleur sort avec
Wilson et le point mort, par le même noyau que /performance
(`perf_view._bloc_decisif`).

Ce module ne lit NI n'écrit rien : les lignes de `wiz_avis` et du ledger lui
sont passées par api/index.py, qui les lit avec la clé publique.
"""
from __future__ import annotations

import re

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


# ── Les mots de la page /wiz. Tout texte visible vit ici, pas dans le gabarit.
VERDICTS = {VERT: "Favorable : les faits appuient ce pari.",
            JAUNE: "Neutre : rien de net pour ou contre ce pari.",
            ROUGE: "Défavorable : les faits vont contre ce pari."}
# Mesuré le 2026-12-04 : la seconde source d'absents ne couvre que les grands
# championnats. Ne JAMAIS promettre ici une confirmation « avant le match ».
SANS_VERDICT_ABSENTS = ("Pas d'avis : une seule source donne les absents de ce match. La deuxième ne "
                        "suit que les grands championnats, et sans elle Wiz ne tranche pas.")
SANS_VERDICT = "Pas d'avis : trop peu d'informations trouvées sur ce match."
LEGENDE = ((VERT, "Favorable", "les faits appuient le pari."),
           (JAUNE, "Neutre", "rien de net, ni pour ni contre."),
           (ROUGE, "Défavorable", "les faits vont contre le pari."),
           (None, "Pas d'avis", "il manque une information pour juger."))
NOTES = ("Wiz étudie chaque pari de football envoyé, à part, sans rien changer aux paris.",
         "Deux choses comptent : les titulaires absents de chaque équipe, et le pronostic d'un "
         "modèle indépendant.",
         "La forme, la saison et le vote du public sont montrés pour information : ils sont déjà "
         "dans la cote.",
         "La couleur n'empêche rien : le pari est envoyé de toute façon.")
NOTE_COULEURS = ("Ce que les paris de chaque couleur ont donné une fois le match joué. Si Wiz voit "
                 "juste, le vert gagne plus souvent que le rouge. Sous le pourcentage : la marge "
                 "d'erreur, puis le seuil à dépasser pour être rentable.")
_NE_COMPTE_PAS = "ne change pas la couleur"

_RE_MODELE = re.compile(r"^Modèle (\d+) % · cote (\d+) %$")
_RE_ABSENTS = re.compile(r"^Absents titulaires (\d+) (·|–) (?:adverse )?(\d+)( \(1 source\))?$")
_RE_FORME = re.compile(r"^Forme (\d+)-(\d+)-(\d+) (·|/) (?:adverse )?(\d+)-(\d+)-(\d+)$")
_RE_SAISON = re.compile(r"^Saison (\S+) (·|/) (?:adverse )?(\S+)$")
_RE_VOTES = re.compile(r"^Votes (\d+) % \(([\d\s]+)\)$")
_RE_VND = re.compile(r"^(\d+)-(\d+)-(\d+)$")


def _les_deux_noms(avis: dict, a_camp: bool) -> tuple[str, str]:
    """Les noms à écrire devant les deux chiffres d'un libellé. Pari sur une
    équipe : (équipe jouée, adversaire) ; sinon (domicile, extérieur). Sans
    nom sûr, des mots génériques — jamais un nom deviné."""
    match = str(avis.get("match") or "")
    dom, ext = (x.strip() for x in match.split(" vs ", 1)) if " vs " in match else ("", "")
    if not a_camp:
        return dom or "Domicile", ext or "Extérieur"
    choix = str(avis.get("selection_name") or "").casefold()
    marche = str(avis.get("market_key") or "")
    if dom and ext:
        if marche.endswith("_home") or (not marche.endswith("_away") and choix.startswith(dom.casefold())):
            return dom, ext
        if marche.endswith("_away") or choix.startswith(ext.casefold()):
            return ext, dom
    return "Équipe jouée", "Adversaire"


def _vnd(v, n, d) -> str:
    v, n, d = int(v), int(n), int(d)
    return (f"{v} victoire{'s' if v > 1 else ''}, {n} nul{'s' if n > 1 else ''}, "
            f"{d} défaite{'s' if d > 1 else ''}")


def _effet(arg: dict) -> tuple[str, str]:
    """(sens, texte) : « pour », « contre » ou rien, et la mention à afficher."""
    signe = _signe(arg)
    if signe.startswith("+"):
        return "pour", f"compte pour le pari ({signe})"
    if signe:
        return "contre", f"compte contre le pari ({signe})"
    return "", _NE_COMPTE_PAS


def expliquer(arg: dict, avis: dict) -> dict:
    """Un argument du moteur, dit en clair : {titre, texte, sens, effet}.
    TRADUCTION du libellé (les chiffres sont ceux du moteur) ; un libellé que
    cette fonction ne reconnaît pas est rendu tel quel, sans titre. Le
    gardien `test_chaque_libelle_du_moteur_est_traduit` lie les deux."""
    libelle = str(arg.get("libelle") or "")
    sens, effet = _effet(arg)
    sortie = {"titre": "", "texte": libelle, "sens": sens, "effet": effet, "traduit": False}

    def rendu(titre: str, texte: str) -> dict:
        return {**sortie, "titre": titre, "texte": texte, "traduit": True}

    m = _RE_MODELE.match(libelle)
    if m:
        suite = {"pour": " Le modèle y croit plus que la cote.",
                 "contre": " Le modèle y croit moins que la cote."}.get(
                     sens, " L'écart est trop petit pour compter.")
        return rendu("Pronostic d'un modèle",
                     f"Un modèle indépendant donne {m[1]} % de chances à ce pari. À cette cote, "
                     f"il faut gagner {m[2]} % du temps pour être rentable.{suite}")
    m = _RE_ABSENTS.match(libelle)
    if m:
        a_camp = m[2] == "·"
        un, deux = _les_deux_noms(avis, a_camp)
        texte = f"{un} : {m[1]} · {deux} : {m[3]}."
        if m[4]:
            texte += (" Une seule source le dit : cela ne compte pas tant qu'une deuxième ne le "
                      "confirme pas.")
        elif not a_camp:
            texte += " Ce pari ne mise sur aucune équipe : les absents ne comptent pas."
        else:
            texte += " Confirmé par deux sources." + {
                "pour": " L'adversaire est plus diminué.",
                "contre": " L'équipe jouée est plus diminuée."}.get(
                    sens, " L'écart est trop petit pour compter.")
        return rendu("Titulaires absents", texte)
    m = _RE_FORME.match(libelle)
    if m:
        un, deux = _les_deux_noms(avis, m[4] == "·")
        nombre = int(m[1]) + int(m[2]) + int(m[3])
        return rendu(f"Forme · {nombre} derniers matchs",
                     f"{un} : {_vnd(m[1], m[2], m[3])}. {deux} : {_vnd(m[5], m[6], m[7])}. "
                     "Déjà dans la cote.")
    m = _RE_SAISON.match(libelle)
    if m:
        un, deux = _les_deux_noms(avis, m[2] == "·")
        dit = lambda b: _vnd(*_RE_VND.match(b).groups()) if _RE_VND.match(b) else b   # noqa: E731
        return rendu("Saison", f"{un} : {dit(m[1])}. {deux} : {dit(m[3])}. Déjà dans la cote.")
    m = _RE_VOTES.match(libelle)
    if m:
        return rendu("Vote du public",
                     f"{m[1]} % des {m[2].strip()} votants croient à ce pari. Pour information.")
    return sortie


def verdict(avis: dict) -> str:
    """La phrase dite sous le pari : ce que la couleur veut dire, ou pourquoi
    il n'y en a pas."""
    couleur = avis.get("couleur")
    if couleur in VERDICTS:
        return VERDICTS[couleur]
    une_source = any("(1 source)" in str(a.get("libelle") or "") for a in _arguments(avis.get("arguments")))
    return SANS_VERDICT_ABSENTS if une_source else SANS_VERDICT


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
    Chaque ligne porte sa couleur (None = étudié sans avis), la phrase de
    son verdict et ses arguments dits en clair (`expliquer`)."""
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
            "verdict": verdict(a),
            "arguments": [{"signe": _signe(x), "libelle": x.get("libelle"), **expliquer(x, a)}
                          for x in _arguments(a.get("arguments")) if x.get("libelle")],
        })
    return out
