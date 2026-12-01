"""
core/revues.py — les dates de contrôle écrites dans le code, listées. (2026-12-01)

POURQUOI. Chaque essai du dépôt porte sa date de revue À CÔTÉ de son critère
(« REVUE le 2026-12-22 », « ou au 2027-03-31 ») — c'est la règle depuis le
2026-11-18, quand deux revues se sont trouvées dépassées dont une sans aucune
trace (INCIDENTS.md). Mais ces dates sont dispersées dans une quinzaine de
modules : le 2026-12-01, six décisions ont été prises dans la journée, chacune
avec la sienne, et rien ne les donnait d'un coup d'œil.

La liste est DÉRIVÉE du code (règle 6 : jamais tenue à la main). Une date
compte quand elle suit de près un mot de revue sur la même ligne :
« revue », « REVUE_LE = », « ou au », « relire le ». Une date sans année, ou
loin de son mot, n'est pas vue : écrire « REVUE le AAAA-MM-JJ ».

Lecture seule, aucun réseau. `python scripts/ops.py revues`.
"""
from __future__ import annotations

import re
import subprocess
from datetime import date
from pathlib import Path

# Un mot de revue, puis au plus 40 caractères sans chiffre, puis la date.
_MOTIF = re.compile(r"(?i)(revue|relire\s+le|ou\s+au)[^0-9\n]{0,40}?(20\d\d-\d\d-\d\d)")


def dates_de_revue(texte: str) -> list[tuple[date, int, str]]:
    """(date, numéro de ligne, ligne dépouillée) pour chaque date de revue
    d'un texte source. Une date illisible (2026-13-40) est ignorée. Pur."""
    out = []
    for no, ligne in enumerate(texte.splitlines(), start=1):
        for m in _MOTIF.finditer(ligne):
            try:
                d = date.fromisoformat(m.group(2))
            except ValueError:
                continue
            out.append((d, no, ligne.strip(" #\t")))
    return out


def fichiers_du_depot(racine: Path) -> list[Path]:
    """Les `.py` SUIVIS par git, hors tests (une date de revue dans un test
    décrit l'essai, elle n'en est pas une de plus). Sans git : parcours simple."""
    try:
        sortie = subprocess.run(["git", "ls-files", "*.py"], cwd=racine, capture_output=True,
                                text=True, timeout=20, check=True).stdout.split("\n")
        noms = [n for n in sortie if n]
    except Exception:                                             # noqa: BLE001
        noms = [str(p.relative_to(racine)) for p in racine.rglob("*.py") if ".git" not in p.parts]
    return [racine / n for n in sorted(noms) if not n.startswith("tests/")]


def revues_du_depot(racine: Path) -> list[dict]:
    """Toutes les dates de revue du dépôt, de la plus ancienne à la plus
    lointaine : {date, fichier, ligne, texte}. Une même date citée deux fois
    dans un fichier ne sort qu'une fois (la première)."""
    vues, out = set(), []
    for chemin in fichiers_du_depot(racine):
        try:
            texte = chemin.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = str(chemin.relative_to(racine))
        for d, no, ligne in dates_de_revue(texte):
            if (rel, d) in vues:
                continue
            vues.add((rel, d))
            out.append({"date": d, "fichier": rel, "ligne": no, "texte": ligne})
    return sorted(out, key=lambda r: (r["date"], r["fichier"], r["ligne"]))


def etat(d: date, aujourdhui: date) -> str:
    """« dépassée de N j », « aujourd'hui » ou « dans N j ». Pur."""
    ecart = (d - aujourdhui).days
    if ecart < 0:
        return f"dépassée de {-ecart} j"
    return "aujourd'hui" if ecart == 0 else f"dans {ecart} j"
