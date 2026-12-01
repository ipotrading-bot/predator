"""
core/marche_ligues.py — le marché suit-il nos choix, LIGUE PAR LIGUE ? (2026-12-01)

POURQUOI. Le 2026-12-01 l'opérateur a jugé deux ligues à l'œil (« le football
Brésil perd trop », puis la Premier League). Le gagné/perdu d'une ligue ne
tranche rien avant des centaines de paris ; deux mesures répondent plus tôt et
n'existaient que PAR SPORT (rapport hebdo, `learning_layer.calibration_stats`) :
  · le réalisé contre l'annoncé (z) — gagnons-nous ce que le moteur promet ?
  · la dérive du prix sharp entre l'ouverture et la clôture, et son t — le
    marché vient-il vers notre sélection, ou part-il contre elle ?
Mesuré ce jour-là, recommandés, matchs depuis le 08-27 : Premier League
32-28, z −1,23, dérive −1,16 % (t −1,84) ; Série A brésilienne 9-11, z −1,53,
dérive −1,59 % ; les quatre autres grands championnats 155-86, z +1,86, dérive
−0,09 %. Deux ligues sortaient du lot sans qu'aucun écran ne le dise.

CE QUE C'EST : une LECTURE. Pure, sans réseau, aucune écriture. Rien ici ne
décide d'un seuil, d'un périmètre ni d'une émission : retirer une ligue reste
une décision opérateur (règle 11), prise sur ces chiffres ou non. Gardien :
tests/test_marche_ligues.py (dont : run_engine ne l'importe pas).

⚠️ COMPARAISONS MULTIPLES. Avec une vingtaine de ligues lues et deux mesures
chacune, une ligue « contre » sort du HASARD à peu près une fois par lecture
(`faux_positifs_attendus`). Un drapeau est une raison de regarder, pas une
preuve ; il pèse quand il tient d'une lecture à la suivante.

Budget : 0 requête externe (lit `ai_learning_ledger`). Revue le 2027-01-31 :
si aucun drapeau n'a servi à une décision, retirer la commande.
"""
from __future__ import annotations

from core.learning_layer import (_DECISIVE_OUTCOMES, _depuis_ouverture, _derive_valeurs,
                                 calibration_stats, playable_rows)
from core.perf_view import libelles_regroupes

# Seuils de LECTURE, fixés avant de lire (2026-12-01) — pas des seuils d'émission.
MIN_DECISION = 30        # en dessous, aucun drapeau « contre » : trop peu pour un t ou un z
MIN_SURVEILLANCE = 15    # en dessous, la ligue n'est même pas listée seule
Z_CONTRE = -2.0          # réalisé sous l'annoncé de 2 écarts-types
T_CONTRE = -2.0          # dérive moyenne négative à 2 erreurs-types
Z_SURVEILLANCE = -1.0    # avec une dérive moyenne négative
P_UNILATERAL_2 = 0.0228  # P(Z ≤ −2) : sert au compte des faux positifs attendus

CONTRE = "contre"
SURVEILLER = "à surveiller"


def _t_et_part_positive(rows: list[dict]) -> tuple[float | None, float | None]:
    """(t de la dérive moyenne, part de lignes à dérive positive) — (None, None)
    sous 2 lignes mesurées ou à variance nulle."""
    derives = _derive_valeurs([_depuis_ouverture(r) for r in rows])
    n = len(derives)
    if n < 2:
        return None, (sum(1 for d in derives if d > 0) / n if n else None)
    moy = sum(derives) / n
    var = sum((d - moy) ** 2 for d in derives) / (n - 1)
    part = sum(1 for d in derives if d > 0) / n
    if var <= 1e-12:          # dérives identiques : l'arrondi flottant n'est pas une dispersion
        return None, part
    return moy / (var / n) ** 0.5, part


def lecture(n: int, z: float | None, derive_n: int, derive_moy: float | None,
            t: float | None) -> str:
    """« contre », « à surveiller » ou "" — la même preuve donne toujours la
    même lecture. `contre` exige MIN_DECISION sur la mesure qui le déclenche."""
    if (n >= MIN_DECISION and z is not None and z <= Z_CONTRE) or \
            (derive_n >= MIN_DECISION and t is not None and t <= T_CONTRE):
        return CONTRE
    if n >= MIN_SURVEILLANCE and z is not None and z <= Z_SURVEILLANCE \
            and derive_moy is not None and derive_moy < 0:
        return SURVEILLER
    return ""


def marche_par_ligue(rows: list[dict]) -> dict:
    """Par ligue (libellés regroupés comme PAR LIGUE du dashboard) : bilan,
    réalisé contre annoncé, dérive depuis l'ouverture et sa lecture.
    Recommandés de la zone jouable seulement — les fantômes n'ont pas été
    envoyés. Les ligues sous MIN_SURVEILLANCE sont agrégées sous « autres ».
    Pure. Tri : « contre » d'abord, puis « à surveiller », puis z croissant."""
    rows = [r for r in playable_rows(rows) if not r.get("is_shadow")
            and r.get("outcome") in _DECISIVE_OUTCOMES and r.get("odds")]
    libelles = [str(r.get("league") or "?") for r in rows]
    nom = libelles_regroupes(libelles)
    par_ligue: dict[str, list[dict]] = {}
    for r, lib in zip(rows, libelles):
        par_ligue.setdefault(nom[lib], []).append(r)

    def _stats(ligue: str, lr: list[dict]) -> dict:
        cal = calibration_stats(lr)
        t, part = _t_et_part_positive(lr)
        gagnes = sum(1 for r in lr if r["outcome"] == "WIN")
        unites = sum(float(r["odds"]) - 1 if r["outcome"] == "WIN" else -1.0 for r in lr)
        return {"ligue": ligue, "n": len(lr), "gagnes": gagnes, "perdus": len(lr) - gagnes,
                "unites": round(unites, 2), "attendus": cal["attendus"], "z": cal["z"],
                "derive_moy": cal["derive_moy"], "derive_n": cal["derive_n"],
                "t_derive": None if t is None else round(t, 2),
                "part_positive": None if part is None else round(part, 2),
                "lecture": lecture(len(lr), cal["z"], cal["derive_n"], cal["derive_moy"], t)}

    seules = [(lg, lr) for lg, lr in par_ligue.items() if len(lr) >= MIN_SURVEILLANCE]
    petites = [r for lg, lr in par_ligue.items() if len(lr) < MIN_SURVEILLANCE for r in lr]
    ordre = {CONTRE: 0, SURVEILLER: 1, "": 2}
    ligues = sorted((_stats(lg, lr) for lg, lr in seules),
                    key=lambda d: (ordre[d["lecture"]], d["z"] if d["z"] is not None else 0.0))
    jugeables = sum(1 for d in ligues if d["n"] >= MIN_DECISION)
    return {"ligues": ligues,
            "autres": _stats(f"autres ({len(par_ligue) - len(seules)} ligues < {MIN_SURVEILLANCE})",
                             petites) if petites else None,
            "ensemble": _stats("ensemble", rows) if rows else None,
            # deux mesures unilatérales par ligue jugeable
            "faux_positifs_attendus": round(2 * P_UNILATERAL_2 * jugeables, 1)}
