#!/usr/bin/env python3
"""
scripts/etude_forme.py — la FORME RÉCENTE d'une équipe prédit-elle quelque
chose que le prix de clôture ne contient pas déjà ? L'étude du 2026-12-04,
rejouable.

POURQUOI DANS LE DÉPÔT. L'opérateur a demandé un avis indépendant sur chaque
signal (Wiz), avec un exemple : « Manchester City a eu une mauvaise série, les
signaux n'en tenaient pas compte ». Avant de donner un POIDS à l'argument
« forme » dans la couleur de Wiz, on mesure ce qu'il vaut sur six saisons :
parier SUR une équipe en mauvaise série gagne-t-il moins souvent que le prix
de clôture ne l'annonce ? La réponse dimensionne core.constants (bloc Wiz) et
doit pouvoir être REFAITE à l'identique à la revue.

CE N'EST PAS UNE SOURCE DU PIPELINE. Aucun scan, aucun workflow ne l'appelle
(gardien : tests/test_etude_forme.py). Elle se lance à la main, sur les CSV
de football-data.co.uk déjà utilisés par scripts/etude_biais_cloture.py :

    python scripts/etude_biais_cloture.py telecharger <dossier>
    python scripts/etude_forme.py ensemble <dossier> [PS|BFE] [fenetre]
    python scripts/etude_forme.py modele <dossier> [PS|BFE] [matchs_min]

`ensemble` : pour chaque match dont les deux équipes ont déjà joué `fenetre`
matchs (5 par défaut) dans la saison, range l'équipe SUR LAQUELLE on parierait
par tranche de forme (points pris sur la fenêtre) et compare son taux de
réussite à la probabilité de clôture dévigée (Pinnacle PS, ou Betfair
Exchange BFE) : 1X2, handicap asiatique à demi-ligne, et Plus de 2,5 buts
selon la série de buts des deux équipes. δ en logit (0 = le prix contient
déjà tout), erreur-type, z, et signe saison par saison.

`modele` : la même question posée à un MODÈLE MAISON (buts marqués et
encaissés par match depuis le début de la saison, loi de Poisson, avantage du
terrain MODELE_DOMICILE / MODELE_EXTERIEUR). Quand ce modèle s'écarte de la
clôture, qui a raison ? Rangé par écart (modèle − clôture, en points).

⚠️ LECTURE. La forme est comptée DANS la saison : les premières journées n'y
sont pas. Un écart isolé ne vaut rien (une quinzaine de tests : ~0,7 dépasse
|z| = 2 par hasard). N'est retenu qu'un écart qui tient sur les DEUX
références et saison après saison. Un δ nul ne dit pas que la forme est sans
intérêt : il dit que le marché l'a déjà payée, donc que la couleur de Wiz ne
peut pas en tirer un avantage sur le prix — seulement une alerte de lecture.
"""
from __future__ import annotations

import glob
import math
import os
import sys
from collections import defaultdict, deque
from datetime import date, datetime

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RACINE not in sys.path:
    sys.path.insert(0, RACINE)

from scripts.etude_biais_cloture import (  # noqa: E402
    DIVISIONS,
    cote,
    delta_logit,
    lire,
    nombre,
)

FENETRE = 5
# Points pris sur la fenêtre de 5 : ≤ 4 = au plus une victoire et un nul,
# ≥ 10 = au moins trois victoires et un nul. Bornes fixées AVANT de lire les
# résultats ; les déplacer après coup serait chercher l'écart qu'on veut.
MAUVAISE_MAX, BONNE_MIN = 4, 10
# Série de buts : matchs à plus de 2,5 buts parmi les 10 derniers (5 + 5).
SERIE_HAUTE_MIN, SERIE_BASSE_MAX = 7, 3
# Modèle maison. Avantage du terrain MESURÉ sur les 56 585 matchs de l'étude :
# 1,509 but à domicile, 1,199 à l'extérieur, soit ×1,114 et ×0,886 de la
# moyenne des deux. Une équipe n'est jugée qu'après MODELE_MATCHS_MIN matchs.
MODELE_DOMICILE, MODELE_EXTERIEUR = 1.114, 0.886
MODELE_MATCHS_MIN = 8
MODELE_BUTS_MAX = 10                 # grille de scores 0..10 : la queue pèse < 1e-6


# ── briques pures ──────────────────────────────────────────────────────────

def jour(texte) -> date | None:
    """`01/09/2025` ou `01/09/25` (les deux écritures de la source) → date."""
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime((texte or "").strip(), fmt).date()
        except ValueError:
            continue
    return None


def tranche(points: int, fenetre: int = FENETRE) -> str:
    """Tranche de forme d'après les points pris sur la fenêtre. Les bornes
    sont écrites pour 5 matchs et mises à l'échelle pour une autre fenêtre."""
    echelle = fenetre / FENETRE
    if points <= MAUVAISE_MAX * echelle:
        return "mauvaise"
    if points >= BONNE_MIN * echelle:
        return "bonne"
    return "moyenne"


def resume(derniers) -> dict:
    """Résumé d'une fenêtre de matchs `(buts pour, buts contre)`."""
    v = sum(1 for p, c in derniers if p > c)
    n = sum(1 for p, c in derniers if p == c)
    return {"points": 3 * v + n, "victoires": v, "nuls": n, "defaites": len(derniers) - v - n,
            "plus_2_5": sum(1 for p, c in derniers if p + c > 2.5)}


def avec_forme(matchs: list[dict], fenetre: int = FENETRE):
    """Pour chaque match (dicts `jour`, `dom`, `ext`, `bd`, `be`) dans l'ordre
    des dates, rend `(match, forme_dom, forme_ext)` où la forme ne lit que les
    matchs ANTÉRIEURS ; None tant qu'une équipe n'a pas `fenetre` matchs. Deux
    matchs du même jour ne se voient pas l'un l'autre."""
    passe: dict = defaultdict(lambda: deque(maxlen=fenetre))
    ordonnes = sorted(matchs, key=lambda m: m["jour"])
    i = 0
    while i < len(ordonnes):
        j = i
        while j < len(ordonnes) and ordonnes[j]["jour"] == ordonnes[i]["jour"]:
            j += 1
        du_jour = ordonnes[i:j]
        for m in du_jour:
            fd, fe = passe[m["dom"]], passe[m["ext"]]
            yield (m,
                   resume(fd) if len(fd) == fenetre else None,
                   resume(fe) if len(fe) == fenetre else None)
        for m in du_jour:
            passe[m["dom"]].append((m["bd"], m["be"]))
            passe[m["ext"]].append((m["be"], m["bd"]))
        i = j


def lire_matchs(lignes: list[dict], principal: bool) -> list[dict]:
    """Lignes de la source → matchs datés et joués, la ligne d'origine gardée."""
    sortie = []
    for r in lignes:
        j = jour(r.get("Date"))
        bd = nombre(r.get("FTHG") if principal else r.get("HG"))
        be = nombre(r.get("FTAG") if principal else r.get("AG"))
        dom = ((r.get("HomeTeam") if principal else r.get("Home")) or "").strip()
        ext = ((r.get("AwayTeam") if principal else r.get("Away")) or "").strip()
        if j is None or bd is None or be is None or not dom or not ext:
            continue
        sortie.append({"jour": j, "dom": dom, "ext": ext, "bd": int(bd), "be": int(be), "ligne": r})
    return sortie


# ── l'étude ────────────────────────────────────────────────────────────────

TESTS = (
    ("1X2 — sur une équipe en MAUVAISE forme", "x12_mauvaise"),
    ("1X2 — sur une équipe en forme moyenne", "x12_moyenne"),
    ("1X2 — sur une équipe en BONNE forme", "x12_bonne"),
    ("1X2 — sur un FAVORI en mauvaise forme", "x12_favori_mauvaise"),
    ("1X2 — sur un favori sans victoire (0 sur la fenêtre)", "x12_favori_sans_victoire"),
    ("1X2 — mauvaise forme contre bonne forme", "x12_mauvaise_vs_bonne"),
    ("1X2 — bonne forme contre mauvaise forme", "x12_bonne_vs_mauvaise"),
    ("Handicap — sur une équipe en MAUVAISE forme", "ah_mauvaise"),
    ("Handicap — sur une équipe en BONNE forme", "ah_bonne"),
    ("Handicap — sur un favori en mauvaise forme", "ah_favori_mauvaise"),
    ("Plus de 2,5 — série de buts HAUTE (≥ 7 sur 10)", "plus_haute"),
    ("Plus de 2,5 — série de buts BASSE (≤ 3 sur 10)", "plus_basse"),
)


def _observer(obs: dict, saison: str, m: dict, fd: dict, fe: dict, ref: str, principal: bool,
              fenetre: int) -> None:
    from core.math_engine import devig
    r = m["ligne"]
    ch, cd, ca = cote(r.get(f"{ref}CH")), cote(r.get(f"{ref}CD")), cote(r.get(f"{ref}CA"))
    if not (ch and cd and ca):
        return
    ph, _pd, pa = devig([ch, cd, ca])
    marge = m["bd"] - m["be"]
    camps = ((fd, fe, ph, pa, 1 if marge > 0 else 0), (fe, fd, pa, ph, 1 if marge < 0 else 0))
    for forme, adverse, p, p_adv, gagne in camps:
        t, ta = tranche(forme["points"], fenetre), tranche(adverse["points"], fenetre)
        obs[f"x12_{t}"].append((saison, p, gagne))
        if p > p_adv and t == "mauvaise":
            obs["x12_favori_mauvaise"].append((saison, p, gagne))
        if p > p_adv and forme["victoires"] == 0:
            obs["x12_favori_sans_victoire"].append((saison, p, gagne))
        if t == "mauvaise" and ta == "bonne":
            obs["x12_mauvaise_vs_bonne"].append((saison, p, gagne))
        if t == "bonne" and ta == "mauvaise":
            obs["x12_bonne_vs_mauvaise"].append((saison, p, gagne))
    if not principal:
        return
    co, cu = (cote(r.get("PC>2.5")), cote(r.get("PC<2.5"))) if ref == "PS" else \
             (cote(r.get("BFEC>2.5")), cote(r.get("BFEC<2.5")))
    if co and cu:
        po = devig([co, cu])[0]
        serie = fd["plus_2_5"] + fe["plus_2_5"]
        plus = 1 if (m["bd"] + m["be"]) > 2.5 else 0
        if serie >= SERIE_HAUTE_MIN * fenetre / FENETRE:
            obs["plus_haute"].append((saison, po, plus))
        if serie <= SERIE_BASSE_MAX * fenetre / FENETRE:
            obs["plus_basse"].append((saison, po, plus))
    kh, ka = ("PCAHH", "PCAHA") if ref == "PS" else ("BFECAHH", "BFECAHA")
    ligne, oh, oa = nombre(r.get("AHCh")), cote(r.get(kh)), cote(r.get(ka))
    if ligne is None or not (oh and oa) or abs((ligne * 2) % 2 - 1) > 1e-9:
        return                                                # demi-lignes seulement : issue binaire
    p_h, p_a = devig([oh, oa])
    couvre = 1 if (marge + ligne) > 0 else 0
    for forme, p, gagne, favori in ((fd, p_h, couvre, ligne < 0), (fe, p_a, 1 - couvre, ligne > 0)):
        t = tranche(forme["points"], fenetre)
        if t in ("mauvaise", "bonne"):
            obs[f"ah_{t}"].append((saison, p, gagne))
        if t == "mauvaise" and favori:
            obs["ah_favori_mauvaise"].append((saison, p, gagne))


def collecter(dossier: str, ref: str = "PS", fenetre: int = FENETRE) -> dict:
    """{test: [(saison, probabilité annoncée, gagné 0/1)]} sur tous les CSV du dossier."""
    obs: dict = defaultdict(list)
    for chemin in sorted(glob.glob(os.path.join(dossier, "main_*.csv"))):
        _, saison, _div = os.path.basename(chemin)[:-4].split("_")
        for m, fd, fe in avec_forme(lire_matchs(lire(chemin), True), fenetre):
            if fd and fe:
                _observer(obs, saison, m, fd, fe, ref, True, fenetre)
    for chemin in sorted(glob.glob(os.path.join(dossier, "extra_*.csv"))):
        par_saison: dict = defaultdict(list)
        for r in lire(chemin):
            saison = (r.get("Season") or "").strip()
            if saison[:4] >= "2021":
                par_saison[saison].append(r)
        for saison, lignes in sorted(par_saison.items()):
            for m, fd, fe in avec_forme(lire_matchs(lignes, False), fenetre):
                if fd and fe:
                    _observer(obs, saison, m, fd, fe, ref, False, fenetre)
    return obs


def ensemble(dossier: str, ref: str = "PS", fenetre: int = FENETRE) -> None:
    obs = collecter(dossier, ref, fenetre)
    # Une cote d'exchange aberrante (1,01 contre 1000) dévige en 0 ou 1 : sans logit.
    obs = {k: [(s, p, g) for s, p, g in v if 0.0 < p < 1.0] for k, v in obs.items()}
    print(f"RÉFÉRENCE : clôture {'Pinnacle' if ref == 'PS' else 'Betfair Exchange'} — forme sur "
          f"{fenetre} matchs dans la saison, {len(DIVISIONS)} championnats + pays « extra » (1X2 seul)")
    print(f"{'test':<54}{'n':>7}  {'observé':>8} {'annoncé':>8}  {'δ logit':>16}  {'z':>6}  saisons")
    for titre, cle in TESTS:
        lignes = obs.get(cle, [])
        d, se = delta_logit([(p, g) for _, p, g in lignes])
        if d is None:
            print(f"{titre:<54}{len(lignes):>7}  (trop peu)")
            continue
        n = len(lignes)
        signes = "".join(
            ("+" if (delta_logit([(p, g) for s, p, g in lignes if s == sa])[0] or 0) > 0 else "−")
            for sa in sorted({s for s, _, _ in lignes})
            if sum(1 for s, _, _ in lignes if s == sa) >= 50)
        print(f"{titre:<54}{n:>7}  {100 * sum(g for *_, g in lignes) / n:>7.1f}% "
              f"{100 * sum(p for _, p, _ in lignes) / n:>7.1f}%  {d:>+8.3f} ± {se:.3f}  {d / se:>+6.2f}  {signes}")
    print(f"\n{len(TESTS)} tests — attendus PAR HASARD : {len(TESTS) * 0.0455:.1f} à |z| ≥ 2. "
          "δ < 0 = l'équipe gagne MOINS que le prix ne l'annonce.")


# ── le modèle maison (2026-12-04) ──────────────────────────────────────────

def avec_bilan(matchs: list[dict], minimum: int = MODELE_MATCHS_MIN):
    """Comme `avec_forme`, mais sur TOUTE la saison écoulée : rend
    `(match, bilan_dom, bilan_ext)` où un bilan est `(joués, marqués,
    encaissés)` AVANT le jour du match, None sous `minimum` matchs."""
    passe: dict = defaultdict(lambda: [0, 0, 0])
    ordonnes = sorted(matchs, key=lambda m: m["jour"])
    i = 0
    while i < len(ordonnes):
        j = i
        while j < len(ordonnes) and ordonnes[j]["jour"] == ordonnes[i]["jour"]:
            j += 1
        du_jour = ordonnes[i:j]
        for m in du_jour:
            bd, be = passe[m["dom"]], passe[m["ext"]]
            yield (m, tuple(bd) if bd[0] >= minimum else None,
                   tuple(be) if be[0] >= minimum else None)
        for m in du_jour:
            for equipe, pour, contre in ((m["dom"], m["bd"], m["be"]), (m["ext"], m["be"], m["bd"])):
                passe[equipe][0] += 1
                passe[equipe][1] += pour
                passe[equipe][2] += contre
        i = j


def buts_attendus(bilan_dom: tuple, bilan_ext: tuple) -> tuple[float, float]:
    """Buts attendus (domicile, extérieur) : moyenne de l'attaque de l'un et
    de la défense de l'autre, par match, corrigée de l'avantage du terrain."""
    jd, pd, cd = bilan_dom
    je, pe, ce = bilan_ext
    return ((pd / jd + ce / je) / 2 * MODELE_DOMICILE,
            (pe / je + cd / jd) / 2 * MODELE_EXTERIEUR)


def probas_poisson(lam_dom: float, lam_ext: float) -> tuple[float, float, float]:
    """(victoire domicile, victoire extérieur, plus de 2,5 buts) pour deux
    lois de Poisson indépendantes."""
    def loi(lam):
        return [math.exp(-lam) * lam ** k / math.factorial(k) for k in range(MODELE_BUTS_MAX + 1)]
    ld, le = loi(lam_dom), loi(lam_ext)
    dom = ext = plus = 0.0
    for i, pi in enumerate(ld):
        for j, pj in enumerate(le):
            p = pi * pj
            dom += p if i > j else 0.0
            ext += p if j > i else 0.0
            plus += p if i + j > 2.5 else 0.0
    return dom, ext, plus


TRANCHES_MODELE = ((0.10, "modèle PLUS confiant que le prix, ≥ +10 points"),
                   (0.05, "modèle plus confiant, +5 à +10"),
                   (-0.05, "modèle d'accord à ±5 points"),
                   (-0.10, "modèle plus sceptique, −10 à −5"),
                   (-9.0, "modèle PLUS sceptique que le prix, ≤ −10 points"))


def tranche_modele(ecart: float) -> str:
    for borne, nom in TRANCHES_MODELE:
        if ecart >= borne:
            return nom
    return TRANCHES_MODELE[-1][1]


def collecter_modele(dossier: str, ref: str = "PS", minimum: int = MODELE_MATCHS_MIN) -> dict:
    """{marché|tranche: [(saison, probabilité de clôture, gagné 0/1)]}."""
    from core.math_engine import devig
    obs: dict = defaultdict(list)

    def saison_(lignes, saison, principal):
        for m, bd, be in avec_bilan(lire_matchs(lignes, principal), minimum):
            if not (bd and be):
                continue
            r = m["ligne"]
            ch, cd, ca = cote(r.get(f"{ref}CH")), cote(r.get(f"{ref}CD")), cote(r.get(f"{ref}CA"))
            ld, le = buts_attendus(bd, be)
            if not (ch and cd and ca) or ld <= 0 or le <= 0:
                continue
            ph, _nul, pa = devig([ch, cd, ca])
            md, me, mplus = probas_poisson(ld, le)
            marge = m["bd"] - m["be"]
            for pm, pc, gagne in ((md, ph, int(marge > 0)), (me, pa, int(marge < 0))):
                obs[f"1X2 — {tranche_modele(pm - pc)}"].append((saison, pc, gagne))
            if not principal:
                continue
            co, cu = (cote(r.get("PC>2.5")), cote(r.get("PC<2.5"))) if ref == "PS" else \
                     (cote(r.get("BFEC>2.5")), cote(r.get("BFEC<2.5")))
            if co and cu:
                po = devig([co, cu])[0]
                obs[f"Plus de 2,5 — {tranche_modele(mplus - po)}"].append(
                    (saison, po, int(m["bd"] + m["be"] > 2.5)))

    for chemin in sorted(glob.glob(os.path.join(dossier, "main_*.csv"))):
        _, saison, _div = os.path.basename(chemin)[:-4].split("_")
        saison_(lire(chemin), saison, True)
    for chemin in sorted(glob.glob(os.path.join(dossier, "extra_*.csv"))):
        par_saison: dict = defaultdict(list)
        for r in lire(chemin):
            saison = (r.get("Season") or "").strip()
            if saison[:4] >= "2021":
                par_saison[saison].append(r)
        for saison, lignes in sorted(par_saison.items()):
            saison_(lignes, saison, False)
    return obs


def modele(dossier: str, ref: str = "PS", minimum: int = MODELE_MATCHS_MIN) -> None:
    obs = collecter_modele(dossier, ref, minimum)
    obs = {k: [(s, p, g) for s, p, g in v if 0.0 < p < 1.0] for k, v in obs.items()}
    print(f"RÉFÉRENCE : clôture {'Pinnacle' if ref == 'PS' else 'Betfair Exchange'} — modèle maison "
          f"(buts par match de la saison, Poisson), équipes à ≥ {minimum} matchs")
    print(f"{'test':<62}{'n':>7}  {'observé':>8} {'annoncé':>8}  {'δ logit':>16}  {'z':>6}  saisons")
    for marche in ("1X2", "Plus de 2,5"):
        for _, nom in TRANCHES_MODELE:
            cle = f"{marche} — {nom}"
            lignes = obs.get(cle, [])
            d, se = delta_logit([(p, g) for _, p, g in lignes])
            if d is None:
                print(f"{cle:<62}{len(lignes):>7}  (trop peu)")
                continue
            n = len(lignes)
            signes = "".join(
                ("+" if (delta_logit([(p, g) for s, p, g in lignes if s == sa])[0] or 0) > 0 else "−")
                for sa in sorted({s for s, _, _ in lignes})
                if sum(1 for s, _, _ in lignes if s == sa) >= 50)
            print(f"{cle:<62}{n:>7}  {100 * sum(g for *_, g in lignes) / n:>7.1f}% "
                  f"{100 * sum(p for _, p, _ in lignes) / n:>7.1f}%  {d:>+8.3f} ± {se:.3f}  {d / se:>+6.2f}  {signes}")
    print("\nδ > 0 = le camp gagne PLUS que le prix ne l'annonce. Un modèle qui apporterait "
          "quelque chose\naurait δ > 0 là où il est plus confiant, δ < 0 là où il est plus sceptique.")


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "ensemble":
        ensemble(argv[1], argv[2] if len(argv) > 2 else "PS", int(argv[3]) if len(argv) > 3 else FENETRE)
    elif len(argv) >= 2 and argv[0] == "modele":
        modele(argv[1], argv[2] if len(argv) > 2 else "PS",
               int(argv[3]) if len(argv) > 3 else MODELE_MATCHS_MIN)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
