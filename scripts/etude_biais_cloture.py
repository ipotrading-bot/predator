#!/usr/bin/env python3
"""
scripts/etude_biais_cloture.py — le prix de CLÔTURE de référence est-il biaisé,
ligue par ligue ? L'étude du 2026-12-01, rejouable.

POURQUOI DANS LE DÉPÔT. Cette étude a fondé une modification d'émission (la
correction favori de la Süper Lig turque, core.constants.CORRECTION_FAVORI_LOGIT)
et en a écarté d'autres (Premier League, Brésil : aucun biais). Sa revue est
datée (2027-03-31) : elle doit pouvoir être REFAITE à l'identique, avec le
dévig du moteur, sans réécrire les scripts de mémoire.

CE N'EST PAS UNE SOURCE DU PIPELINE. Aucun scan, aucun workflow ne l'appelle
(gardien : tests/test_etude_biais_cloture.py). Elle se lance à la main :

    python scripts/etude_biais_cloture.py telecharger <dossier>
    python scripts/etude_biais_cloture.py ensemble <dossier> [PS|BFE]
    python scripts/etude_biais_cloture.py favori <dossier> <division> [club,club…]

`telecharger` : ~112 petits CSV de football-data.co.uk (gratuit, sans clé,
redirection à suivre) — 16 championnats européens × 6 saisons, plus 16 pays
« extra » (1X2 seul). `ensemble` : par ligue, z de chaque test (domicile, nul,
extérieur, favori, nul remboursé, Plus 2,5, handicap) contre la clôture
Pinnacle (PS, colonnes arrêtées en janvier 2026) ou Betfair Exchange (BFE,
depuis 2024-25), et le nombre d'écarts attendus PAR HASARD. `favori` : le
biais favori d'une division en logit (δ), par saison, par tranche de
probabilité, avec et sans les clubs nommés — la mesure qui dimensionne
CORRECTION_FAVORI_LOGIT.

⚠️ LECTURE. Un écart isolé ne vaut rien : sur ~370 tests, une vingtaine
dépassent |z| = 2 par hasard. N'est retenu qu'un écart qui tient au nombre de
tests (|z| ≥ 3,5), sur les DEUX références, saison après saison, et qui ne
tient pas à un ou deux clubs. Les totaux ne sont testables que sur la ligne
2,5 ; coupes d'Europe et sélections sont absentes de la source.
"""
from __future__ import annotations

import csv
import glob
import math
import os
import sys
from collections import defaultdict

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RACINE not in sys.path:
    sys.path.insert(0, RACINE)

BASE = "https://www.football-data.co.uk"
SAISONS = ("2122", "2223", "2324", "2425", "2526", "2627")
DIVISIONS = {"E0": "Angleterre Premier League", "E1": "Angleterre Championship", "SC0": "Écosse Premiership",
             "D1": "Allemagne Bundesliga", "D2": "Allemagne 2. Bundesliga", "I1": "Italie Serie A",
             "I2": "Italie Serie B", "SP1": "Espagne Liga", "SP2": "Espagne Liga 2", "F1": "France Ligue 1",
             "F2": "France Ligue 2", "N1": "Pays-Bas Eredivisie", "B1": "Belgique Pro League",
             "P1": "Portugal Primeira", "T1": "Turquie Süper Lig", "G1": "Grèce Super League"}
EXTRAS = {"ARG": "Argentine", "BRA": "Brésil Série A", "MEX": "Mexique Liga MX", "USA": "MLS",
          "JPN": "Japon J-League", "AUT": "Autriche", "DNK": "Danemark", "SWE": "Suède", "NOR": "Norvège",
          "SWZ": "Suisse", "POL": "Pologne", "ROU": "Roumanie", "IRL": "Irlande", "CHN": "Chine",
          "FIN": "Finlande", "RUS": "Russie"}
TESTS = ("domicile", "nul", "exterieur", "favori", "dnb_domicile", "dnb_favori",
         "plus_2.5", "ah_domicile", "ah_favori")


# ── briques pures ──────────────────────────────────────────────────────────

def cote(x) -> float | None:
    """Une cote lisible et > 1, sinon None."""
    try:
        v = float(x)
        return v if v > 1.0 else None
    except (TypeError, ValueError):
        return None


def nombre(x) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def lire(chemin: str) -> list[dict]:
    """Lignes d'un CSV de la source (BOM et encodage tolérés), sans les lignes vides."""
    with open(chemin, encoding="utf-8-sig", errors="replace", newline="") as h:
        return [r for r in csv.DictReader(h) if (r.get("Date") or "").strip()]


def reglement_ah(marge: float, ligne: float) -> float:
    """Issue du camp DOMICILE à `ligne`, en fraction de mise : +1 gagné,
    0 remboursé, −1 perdu, ±0,5 sur une ligne en quart (demi-gain / demi-perte)."""
    def simple(l: float) -> float:
        x = marge + l
        return 1.0 if x > 0 else (-1.0 if x < 0 else 0.0)
    if round(ligne * 4) % 2 == 0:
        return simple(ligne)
    return (simple(ligne - 0.25) + simple(ligne + 0.25)) / 2


def delta_logit(obs: list[tuple[float, int]]) -> tuple[float | None, float | None]:
    """(δ, erreur-type) tel que Σ sigmoïde(logit(p) + δ) = gagnés, pour des
    couples (probabilité annoncée, gagné 0/1). (None, None) sous 20 lignes."""
    if len(obs) < 20:
        return None, None
    logit = lambda p: math.log(p / (1 - p))               # noqa: E731
    sig = lambda z: 1 / (1 + math.exp(-z))                # noqa: E731
    gagnes = sum(g for _, g in obs)
    bas, haut = -3.0, 3.0
    for _ in range(60):
        m = (bas + haut) / 2
        if sum(sig(logit(p) + m) for p, _ in obs) < gagnes:
            bas = m
        else:
            haut = m
    info = sum(sig(logit(p) + m) * (1 - sig(logit(p) + m)) for p, _ in obs)
    return m, 1 / math.sqrt(info)


class Test:
    """Observé contre attendu, cumulé par saison."""

    def __init__(self):
        self.s = defaultdict(lambda: [0.0, 0.0, 0.0, 0])      # observé, attendu, variance, n

    def add(self, saison, obs, att, var):
        a = self.s[saison]
        a[0] += obs; a[1] += att; a[2] += var; a[3] += 1       # noqa: E702

    def total(self):
        return tuple(sum(a[i] for a in self.s.values()) for i in range(4))

    def z(self) -> float:
        o, e, v, _n = self.total()
        return (o - e) / math.sqrt(v) if v > 0 else 0.0

    def signes(self) -> str:
        """Un signe par saison d'au moins 30 matchs."""
        return "".join("+" if o > e else "−" for o, e, v, n in
                       (self.s[k] for k in sorted(self.s)) if n >= 30 and v > 0)


# ── téléchargement ─────────────────────────────────────────────────────────

def telecharger(dossier: str) -> None:
    import urllib.request
    os.makedirs(dossier, exist_ok=True)
    cibles = [(f"main_{s}_{d}.csv", f"{BASE}/mmz4281/{s}/{d}.csv") for s in SAISONS for d in DIVISIONS]
    cibles += [(f"extra_{p}.csv", f"{BASE}/new/{p}.csv") for p in EXTRAS]
    lus = 0
    for nom, url in cibles:
        chemin = os.path.join(dossier, nom)
        if os.path.exists(chemin) and os.path.getsize(chemin) > 0:
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r, open(chemin, "wb") as h:
                h.write(r.read())
            lus += 1
        except Exception as e:                                # noqa: BLE001
            print(f"  (non lu : {nom} — {e})")
    print(f"{lus} fichier(s) téléchargé(s), {len(os.listdir(dossier))} dans {dossier}")


# ── tous les tests, toutes les ligues ──────────────────────────────────────

def _collecter(dossier: str, ref: str) -> dict:
    from core.math_engine import devig
    ligues: dict = defaultdict(lambda: defaultdict(Test))

    def traiter(code, saison, r, principal):
        hg = nombre(r.get("FTHG") if principal else r.get("HG"))
        ag = nombre(r.get("FTAG") if principal else r.get("AG"))
        ch, cd, ca = cote(r.get(f"{ref}CH")), cote(r.get(f"{ref}CD")), cote(r.get(f"{ref}CA"))
        if hg is None or ag is None or not (ch and cd and ca):
            return
        L = ligues[code]
        ph, pd, pa = devig([ch, cd, ca])
        res = "H" if hg > ag else ("A" if ag > hg else "D")
        L["domicile"].add(saison, res == "H", ph, ph * (1 - ph))
        L["nul"].add(saison, res == "D", pd, pd * (1 - pd))
        L["exterieur"].add(saison, res == "A", pa, pa * (1 - pa))
        fav_dom, pf = ph >= pa, max(ph, pa)
        L["favori"].add(saison, res == ("H" if fav_dom else "A"), pf, pf * (1 - pf))
        if res != "D":
            q, qf = ph / (ph + pa), pf / (ph + pa)
            L["dnb_domicile"].add(saison, res == "H", q, q * (1 - q))
            L["dnb_favori"].add(saison, res == ("H" if fav_dom else "A"), qf, qf * (1 - qf))
        if not principal:
            return
        co, cu = (cote(r.get("PC>2.5")), cote(r.get("PC<2.5"))) if ref == "PS" else \
                 (cote(r.get("BFEC>2.5")), cote(r.get("BFEC<2.5")))
        if co and cu:
            po = devig([co, cu])[0]
            L["plus_2.5"].add(saison, (hg + ag) > 2.5, po, po * (1 - po))
        kh, ka = ("PCAHH", "PCAHA") if ref == "PS" else ("BFECAHH", "BFECAHA")
        ligne, cah, caa = nombre(r.get("AHCh")), cote(r.get(kh)), cote(r.get(ka))
        if ligne is None or not (cah and caa):
            return
        p_h, p_a = devig([cah, caa])
        g = reglement_ah(hg - ag, ligne)
        profit_h = g * (1 / p_h - 1) if g > 0 else g
        profit_a = (-g) * (1 / p_a - 1) if g < 0 else -g
        var_h = p_h * (1 / p_h - 1) ** 2 + (1 - p_h)
        var_a = p_a * (1 / p_a - 1) ** 2 + (1 - p_a)
        L["ah_domicile"].add(saison, profit_h, 0.0, var_h)
        fav_h = ligne < 0 or (ligne == 0 and p_h >= p_a)
        L["ah_favori"].add(saison, profit_h if fav_h else profit_a, 0.0, var_h if fav_h else var_a)

    for chemin in sorted(glob.glob(os.path.join(dossier, "main_*.csv"))):
        _, saison, div = os.path.basename(chemin)[:-4].split("_")
        for r in lire(chemin):
            traiter(div, saison, r, True)
    for chemin in sorted(glob.glob(os.path.join(dossier, "extra_*.csv"))):
        code = os.path.basename(chemin)[6:-4]
        for r in lire(chemin):
            saison = (r.get("Season") or "").strip()
            if saison[:4] >= "2021":
                traiter(code, saison, r, False)
    return ligues


def ensemble(dossier: str, ref: str = "PS") -> None:
    ligues = _collecter(dossier, ref)
    noms = {**DIVISIONS, **EXTRAS}
    print(f"RÉFÉRENCE : clôture {'Pinnacle' if ref == 'PS' else 'Betfair Exchange'} — z par test (dévig du moteur)")
    print(f"{'ligue':<27}{'n':>6} " + " ".join(f"{t[:11]:>11}" for t in TESTS))
    tests = []
    for code in sorted(ligues, key=lambda c: -ligues[c]["domicile"].total()[3]):
        L = ligues[code]
        n = L["domicile"].total()[3]
        if n < 300:
            continue
        print(f"{noms.get(code, code)[:26]:<27}{n:>6} "
              + " ".join(f"{L[t].z():>+11.2f}" if t in L else f"{'—':>11}" for t in TESTS))
        tests += [(abs(L[t].z()), code, t, L[t]) for t in TESTS if t in L]
    print(f"\n{len(tests)} tests — attendus PAR HASARD : {len(tests) * 0.0455:.1f} à |z| ≥ 2, "
          f"{len(tests) * 0.0027:.1f} à |z| ≥ 3")
    print("Écarts |z| ≥ 2,5 :")
    for az, code, t, T in sorted(tests, key=lambda x: -x[0]):
        if az < 2.5:
            break
        o, e, _v, n = T.total()
        detail = (f"rendement au prix juste {100 * o / n:+.2f} %/pari" if t.startswith("ah_")
                  else f"observé {100 * o / n:.1f} %, annoncé {100 * e / n:.1f} %")
        print(f"  {noms.get(code, code):<28}{t:<14} z {T.z():+.2f}  n={n:<5} {detail}  saisons {T.signes()}")


# ── le biais favori d'une division, en logit ───────────────────────────────

def favori(dossier: str, division: str, sans: tuple[str, ...] = ()) -> None:
    from core.math_engine import devig, devig_bounds
    for ref in ("PS", "BFE"):
        x12, dnb, ah, clubs = [], [], [], []
        for chemin in sorted(glob.glob(os.path.join(dossier, f"main_*_{division}.csv"))):
            saison = os.path.basename(chemin).split("_")[1]
            for r in lire(chemin):
                hg, ag = nombre(r.get("FTHG")), nombre(r.get("FTAG"))
                ch, cd, ca = cote(r.get(f"{ref}CH")), cote(r.get(f"{ref}CD")), cote(r.get(f"{ref}CA"))
                if hg is None or ag is None or not (ch and cd and ca):
                    continue
                ph, _pd, pa = devig([ch, cd, ca])
                fav_dom, pf = ph >= pa, max(ph, pa)
                x12.append((saison, pf, 1 if hg != ag and (hg > ag) == fav_dom else 0))
                if hg != ag:
                    dnb.append((saison, pf / (ph + pa), 1 if (hg > ag) == fav_dom else 0))
                    clubs.append(r.get("HomeTeam") if fav_dom else r.get("AwayTeam"))
                kh, ka = ("PCAHH", "PCAHA") if ref == "PS" else ("BFECAHH", "BFECAHA")
                ligne, oh, oa = nombre(r.get("AHCh")), cote(r.get(kh)), cote(r.get(ka))
                if ligne is None or not (oh and oa) or abs((ligne * 2) % 2 - 1) > 1e-9:
                    continue                                   # demi-lignes seulement : issue binaire
                p_h = devig_bounds(oh, oa)[0]
                if 0 < p_h < 1:
                    couvre = (hg - ag + ligne) > 0
                    ah.append((saison, p_h, 1 if couvre else 0) if ligne < 0
                              else (saison, 1 - p_h, 0 if couvre else 1))
        print(f"\n== {DIVISIONS.get(division, division)} — clôture {'Pinnacle' if ref == 'PS' else 'Betfair Exchange'} ==")

        def _ligne(titre, obs):
            d, se = delta_logit([(p, g) for _, p, g in obs])
            if d is None:
                print(f"  {titre:<34} n={len(obs)} (trop peu)")
                return
            n = len(obs)
            par = " ".join(f"{s}:{delta_logit([(p, g) for ss, p, g in obs if ss == s])[0] or 0:+.2f}"
                           for s in sorted({s for s, _, _ in obs})
                           if len([1 for ss, _, _ in obs if ss == s]) >= 20)
            print(f"  {titre:<34} n={n:>5}  observé {100 * sum(g for *_, g in obs) / n:5.1f} %  "
                  f"annoncé {100 * sum(p for _, p, _ in obs) / n:5.1f} %  δ={d:+.3f} ± {se:.3f} "
                  f"(z {d / se:+.2f})  | {par}")

        _ligne("favori 1X2", x12)
        _ligne("favori, nul remboursé", dnb)
        _ligne("favori, handicap (demi-lignes)", ah)
        if sans:
            _ligne(f"nul remboursé sans {', '.join(sans)}", [o for o, c in zip(dnb, clubs) if c not in sans])
        for a, b in ((0.50, 0.60), (0.60, 0.70), (0.70, 0.80), (0.80, 1.01)):
            _ligne(f"  annoncé {a:.2f}-{min(b, 1.0):.2f}", [o for o in dnb if a <= o[1] < b])


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "telecharger":
        telecharger(argv[1])
    elif len(argv) >= 2 and argv[0] == "ensemble":
        ensemble(argv[1], argv[2] if len(argv) > 2 else "PS")
    elif len(argv) >= 3 and argv[0] == "favori":
        favori(argv[1], argv[2], tuple(argv[3].split(",")) if len(argv) > 3 else ())
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
