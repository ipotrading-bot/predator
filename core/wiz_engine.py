"""
core/wiz_engine.py — Wiz : des faits sur un match → des arguments → UNE couleur.

PUR : aucune lecture réseau, aucune base, aucune IA. `core/wiz_sources.py`
ramène les faits, `run_wiz.py` écrit l'avis ; ici on ne fait que juger.

INDÉPENDANT, PAR CONSTRUCTION. Le moteur ne reçoit du pari que ce qu'un
parieur voit sur son coupon (`vue_du_signal`) : le match, le marché, la
sélection, la cote. Ni l'avantage calculé par le pipeline, ni sa probabilité
de référence, ni son score de consensus n'entrent ici — sinon la couleur ne
ferait que répéter le signal. Gardien : tests/test_wiz_engine.py
(`TestIndependance`).

LA RÈGLE (hypothèse posée le 2026-12-04, version `constants.WIZ_VERSION`) —
le détail et les deux mesures qui la bornent sont dans core/constants.py :

    famille     pèse     quand
    modele      ±1       le pronostic d'un modèle TIERS s'écarte de 5 points
                         de ce que la cote annonce ; jamais plus de 1, donc
                         jamais décisif seul (mesuré : un modèle qui contredit
                         le prix a tort)
    absents     ±1, ±2   2 (ou 4) titulaires habituels absents de plus dans
                         un camp que dans l'autre, vus par DEUX sources ;
                         sans camp (un total) ils ne pèsent pas
    forme, bilan, votes  0  notés, jamais comptés (mesuré : la forme est
                         déjà dans le prix ; décision opérateur « forme neutre »)

    score ≥ +2 → vert · score ≤ −2 → rouge · sinon jaune
    aucune famille qui pèse n'a pu être LUE → pas de couleur (None) : le pari
    reste sans pastille et sera réétudié. Jamais de couleur fabriquée.

Chaque argument garde ses chiffres bruts (`valeur`) : la revue peut rejouer
une autre règle sur les mêmes paris sans rien relire.
"""
from __future__ import annotations

import math

from core import constants as C
from core.paim_engine import resolve_selection_side
from core.settlement import determine_outcome
from core.stats_utils import p_breakeven
from core.wiz_view import JAUNE, ROUGE, VERT   # UNE définition, côté affichage

POUR, CONTRE, NEUTRE = "pour", "contre", "neutre"

# Les familles qui PEUVENT peser. Une couleur exige qu'au moins l'une d'elles
# ait été LUE en entier (`lu`) — pas qu'elle ait pesé : « rien de décisif »
# est un avis (jaune).
FAMILLES_DECISIVES = ("modele", "absents")
FAMILLES_NEUTRES = ("forme", "bilan", "votes")
MARCHES = ("h2h", "spreads_home", "spreads_away", "totals_over", "totals_under")
BUTS_MAX = 10                        # grille de scores 0..10
BUTS_ATTENDUS_MAX = 4.0              # au-delà la grille perd trop : 0,3 % de queue à 4, 1,4 % à 5


# ── ce que le moteur lit d'un pari ────────────────────────────────────────

def vue_du_signal(sig: dict) -> dict | None:
    """Le coupon, rien d'autre : sport, marché, sélection, les deux camps, la
    cote. None si le pari n'est pas lisible (pas de « A vs B », pas de cote,
    marché inconnu) — il ne sera pas étudié."""
    match = str(sig.get("match") or "")
    if " vs " not in match:
        return None
    home, away = (p.strip() for p in match.split(" vs ", 1))
    try:
        cote = float(sig.get("xbet_odd"))
    except (TypeError, ValueError):
        return None
    marche = str(sig.get("market_key") or "")
    if not home or not away or cote <= 1.0 or marche not in MARCHES:
        return None
    return {"sport": str(sig.get("sport") or "").lower(), "market_key": marche,
            "selection": str(sig.get("selection_name") or ""),
            "home": home, "away": away, "cote": cote}


def camp(vue: dict) -> str | None:
    """« dom » ou « ext » : le camp sur lequel le pari mise ; None pour un
    total (pas de camp) ou une sélection qui ne désigne aucun des deux."""
    marche = vue["market_key"]
    if marche == "spreads_home":
        return "dom"
    if marche == "spreads_away":
        return "ext"
    if marche == "h2h":
        cote_domicile = resolve_selection_side(vue["selection"], vue["home"], vue["away"])
        return None if cote_domicile is None else ("dom" if cote_domicile else "ext")
    return None


# ── la probabilité d'un modèle tiers, ramenée au pari ─────────────────────

def _loi(lam: float) -> list[float]:
    return [math.exp(-lam) * lam ** k / math.factorial(k) for k in range(BUTS_MAX + 1)]


def probabilite_poisson(vue: dict, buts_dom: float, buts_ext: float) -> float | None:
    """Probabilité que le pari GAGNE sachant qu'il n'est pas remboursé, pour
    des buts attendus donnés (deux lois de Poisson indépendantes). L'issue de
    chaque score est celle du RÈGLEMENT (`determine_outcome`) : une seule
    règle pour dire ce qu'un pari gagne. None si le règlement ne sait pas
    trancher un score (ligne en quart, sélection illisible)."""
    try:
        ld, le = float(buts_dom), float(buts_ext)
    except (TypeError, ValueError):
        return None
    # La grille s'arrête à BUTS_MAX : au-delà de BUTS_ATTENDUS_MAX par camp
    # elle tronque une part visible de la loi, on ne calcule pas.
    if not (0.0 < ld <= BUTS_ATTENDUS_MAX and 0.0 < le <= BUTS_ATTENDUS_MAX):
        return None
    gagne = perd = 0.0
    loi_d, loi_e = _loi(ld), _loi(le)
    for i, pi in enumerate(loi_d):
        for j, pj in enumerate(loi_e):
            issue = determine_outcome(vue["sport"], vue["market_key"], vue["selection"],
                                      vue["home"], vue["away"], i, j)
            if issue == "WIN":
                gagne += pi * pj
            elif issue == "LOSS":
                perd += pi * pj
            elif issue != "PUSH":
                return None
    return gagne / (gagne + perd) if gagne + perd > 0 else None


def probabilite_modele(vue: dict, modele: dict) -> tuple[float, str] | None:
    """(probabilité que le pari gagne, voie) d'après un modèle tiers :
    `direct` quand il publie le marché lui-même (1X2 → nul remboursé),
    `poisson` sur ses buts attendus sinon (handicaps, totaux). None s'il ne
    dit rien d'exploitable sur ce pari."""
    if not modele:
        return None
    if vue["market_key"] == "h2h" and vue["sport"] == "soccer":
        c = camp(vue)
        try:
            pd, pe = float(modele.get("p_dom")), float(modele.get("p_ext"))
        except (TypeError, ValueError):
            pd = pe = 0.0
        if c and pd > 0 and pe > 0:
            return (pd if c == "dom" else pe) / (pd + pe), "direct"
    p = probabilite_poisson(vue, modele.get("buts_dom"), modele.get("buts_ext"))
    return (p, "poisson") if p is not None else None


# ── les arguments ─────────────────────────────────────────────────────────

def _argument(famille: str, sens: str, poids: int, libelle: str, source: str,
              lu: bool = False, **valeur) -> dict:
    """`lu` : cet argument vient d'une famille qui pèse ET a pu être lue en
    entier — c'est lui qui autorise une couleur, même s'il ne pèse rien."""
    return {"famille": famille, "sens": sens, "poids": int(poids), "lu": bool(lu),
            "libelle": libelle, "source": source, "valeur": valeur}


def _pct(p: float) -> str:
    return f"{round(100 * p)} %"


def _argument_modele(vue: dict, modele: dict) -> dict | None:
    lu = probabilite_modele(vue, modele)
    if lu is None:
        return None
    p, voie = lu
    # Ce que la cote annonce : le point mort, au taux de l'opérateur (règle 7 ;
    # à taux nul c'est 1/cote).
    annonce = p_breakeven(vue["cote"], C.TAX_RATE)
    ecart = p - annonce
    pese = abs(ecart) >= C.WIZ_MODELE_ECART
    sens = NEUTRE if not pese else (POUR if ecart > 0 else CONTRE)
    return _argument("modele", sens, 1 if pese else 0,
                     f"Modèle {_pct(p)} · cote {_pct(annonce)}",
                     str(modele.get("source") or "modele"), lu=True,
                     p_modele=round(p, 4), p_cote=round(annonce, 4), ecart=round(ecart, 4),
                     voie=voie, confiance=modele.get("confiance"),
                     buts_dom=modele.get("buts_dom"), buts_ext=modele.get("buts_ext"))


def titulaires_absents(liste, recoupes: bool = True) -> list[str]:
    """Les titulaires habituels absents d'un camp ; avec `recoupes`, seulement
    ceux que les DEUX sources donnent absents — les seuls qui pèsent."""
    return [str(a.get("nom") or "?") for a in (liste or [])
            if a.get("titulaire") and (a.get("recoupe") or not recoupes)]


def _argument_absents(vue: dict, absents: dict) -> dict | None:
    """`absents["recoupe"]` dit si la seconde source a pu être lue. Sinon les
    absents d'une seule source sont NOTÉS (« 1 source ») : ils ne pèsent pas
    et n'autorisent pas de couleur — les deux listes ne concordent pas assez
    (mesuré le 2026-12-04 : Paderborn, 3 absents ici, 7 là)."""
    if not absents or "dom" not in absents or "ext" not in absents:
        return None
    recoupe = bool(absents.get("recoupe"))
    dom = titulaires_absents(absents["dom"], recoupe)
    ext = titulaires_absents(absents["ext"], recoupe)
    brut = {"dom": len(absents["dom"] or []), "ext": len(absents["ext"] or [])}
    source = "365scores+livescore" if recoupe else "365scores"
    suffixe = "" if recoupe else " (1 source)"
    c = camp(vue)
    if c is None:
        return _argument("absents", NEUTRE, 0,
                         f"Absents titulaires {len(dom)} – {len(ext)}{suffixe}", source, lu=recoupe,
                         dom=len(dom), ext=len(ext), noms_dom=dom[:8], noms_ext=ext[:8],
                         signales=brut, recoupe=recoupe)
    les_siens, adverses = (dom, ext) if c == "dom" else (ext, dom)
    net = len(adverses) - len(les_siens)                 # > 0 : l'adversaire est plus diminué
    poids = 0
    if recoupe:
        poids = 2 if abs(net) >= C.WIZ_ABSENTS_NET_FORT else 1 if abs(net) >= C.WIZ_ABSENTS_NET else 0
    sens = NEUTRE if not poids else (POUR if net > 0 else CONTRE)
    return _argument("absents", sens, poids,
                     f"Absents titulaires {len(les_siens)} · adverse {len(adverses)}{suffixe}",
                     source, lu=recoupe,
                     selection=len(les_siens), adverse=len(adverses), net=net,
                     noms_selection=les_siens[:8], noms_adverse=adverses[:8],
                     signales=brut, recoupe=recoupe)


def _vnd(serie: str) -> tuple[int, int, int] | None:
    """« WDDLW » (ESPN) → (victoires, nuls, défaites). None si illisible."""
    s = str(serie or "").upper()
    if not s or any(x not in "WDL" for x in s):
        return None
    return s.count("W"), s.count("D"), s.count("L")


def _argument_forme(vue: dict, forme: dict) -> dict | None:
    dom, ext = _vnd((forme or {}).get("dom")), _vnd((forme or {}).get("ext"))
    if not dom or not ext:
        return None
    c = camp(vue)
    la_sienne, adverse = (ext, dom) if c == "ext" else (dom, ext)
    ecrit = lambda t: "-".join(str(x) for x in t)        # noqa: E731
    libelle = (f"Forme {ecrit(la_sienne)} · adverse {ecrit(adverse)}" if c
               else f"Forme {ecrit(dom)} / {ecrit(ext)}")
    # Poids 0, TOUJOURS : mesuré le 2026-12-04, la forme est déjà dans le prix.
    return _argument("forme", NEUTRE, 0, libelle, str(forme.get("source") or "espn"),
                     dom=list(dom), ext=list(ext), camp=c)


def _argument_bilan(vue: dict, bilan: dict) -> dict | None:
    dom, ext = str((bilan or {}).get("dom") or ""), str((bilan or {}).get("ext") or "")
    if not dom or not ext:
        return None
    c = camp(vue)
    le_sien, adverse = (ext, dom) if c == "ext" else (dom, ext)
    libelle = f"Saison {le_sien} · adverse {adverse}" if c else f"Saison {dom} / {ext}"
    return _argument("bilan", NEUTRE, 0, libelle, str(bilan.get("source") or "espn"),
                     dom=dom, ext=ext, camp=c)


def _argument_votes(vue: dict, votes: dict) -> dict | None:
    """Le vote du public : NOTÉ, jamais compté — une foule ne monte ni ne
    baisse une couleur. Sans camp, ou sous WIZ_VOTES_MIN votes : rien."""
    c = camp(vue)
    votes = votes or {}
    try:
        n = int(votes.get("n") or 0)
        part = float(votes.get(c)) if c else None
    except (TypeError, ValueError):
        return None
    if part is None or n < C.WIZ_VOTES_MIN:
        return None
    return _argument("votes", NEUTRE, 0, f"Votes {round(part)} % ({n:,})".replace(",", " "),
                     str(votes.get("source") or "365scores"),
                     part=part, n=n, dom=votes.get("dom"), nul=votes.get("nul"), ext=votes.get("ext"))


def arguments(vue: dict, faits: dict) -> list[dict]:
    """Les arguments qu'on peut écrire sur ce pari, familles qui pèsent d'abord."""
    faits = faits or {}
    sortie = [_argument_modele(vue, faits.get("modele")),
              _argument_absents(vue, faits.get("absents")),
              _argument_forme(vue, faits.get("forme")),
              _argument_bilan(vue, faits.get("bilan")),
              _argument_votes(vue, faits.get("votes"))]
    return [a for a in sortie if a]


# ── la couleur ────────────────────────────────────────────────────────────

def score(args: list[dict]) -> int:
    return sum(a["poids"] * (1 if a["sens"] == POUR else -1 if a["sens"] == CONTRE else 0)
               for a in args)


def avis(vue: dict, faits: dict) -> dict:
    """{couleur, score, arguments, version}. `couleur` vaut None quand ce
    qu'il faut pour juger n'a pas été lu : l'avis n'existe pas encore.

    CE QU'IL FAUT : sur un pari qui a un CAMP (1X2, handicap), la famille
    « absents » lue en entier — c'est la seule qui peut faire un vert ou un
    rouge (un modèle pèse 1 au plus). Avant le 2026-12-04 (relecture), un
    modèle lu seul suffisait : il donnait un jaune, le jaune était figé, et
    les absents lus au run suivant ne pouvaient plus rien colorer. Sur un
    total (aucun camp, les absents ne pèsent pas), une famille lue suffit."""
    args = arguments(vue, faits)
    total = score(args)
    lues = {a["famille"] for a in args if a["lu"]}
    if not lues or (camp(vue) is not None and "absents" not in lues):
        couleur = None
    elif total >= C.WIZ_SEUIL_COULEUR:
        couleur = VERT
    elif total <= -C.WIZ_SEUIL_COULEUR:
        couleur = ROUGE
    else:
        couleur = JAUNE
    return {"couleur": couleur, "score": total, "arguments": args, "version": C.WIZ_VERSION}

