"""
core/stats_utils.py — PAIM v9.5 — Statistical rigor helpers for the
dashboard (Task 4). Wilson score interval for win-rate confidence,
tax-adjusted breakeven probability, and Brier score with its calibrated
reference — a raw win rate on its own hides both small-sample noise and
miscalibration, which is exactly what this module surfaces instead.
"""
import math

Z_95 = 1.959963984540054   # 95% two-sided normal quantile


def wilson_ci(wins: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """
    Wilson score interval for a binomial win rate (95% by default) — the
    correct interval at small/moderate sample sizes, unlike the naive
    normal approximation (p_hat ± z*sqrt(p_hat*(1-p_hat)/n)), which can
    overshoot past [0, 1] and is overconfident exactly when n is small,
    i.e. exactly when this matters most. Returns (lower, upper) in [0, 1].

    `wins` est borné à [0, n] : des gains comptés hors de l'échantillon
    (wins > n, ou négatifs) faisaient lever `math.sqrt` sur un nombre négatif.
    """
    if n <= 0:
        return (0.0, 1.0)
    wins = min(max(wins, 0), n)
    p_hat = wins / n
    denom = 1 + z ** 2 / n
    center = p_hat + z ** 2 / (2 * n)
    margin = z * math.sqrt(p_hat * (1 - p_hat) / n + z ** 2 / (4 * n ** 2))
    lower = (center - margin) / denom
    upper = (center + margin) / denom
    return (max(0.0, lower), min(1.0, upper))


def p_breakeven(avg_odds: float, tax_rate: float) -> float:
    """
    Taux de réussite minimal, net de taxe, pour une cote MOYENNE de segment :

        p > 1 / (1 + (cote − 1)·(1 − taux))

    Déduction : à l'équilibre, p·(cote−1)·(1−taux) = (1−p) — le gain net
    espéré d'un pari gagnant compense exactement la mise perdue le reste du
    temps. C'est le modèle de taxe du dépôt : la retenue frappe le GAIN NET
    d'un pari gagnant, jamais la mise ni le payout brut (cf. la docstring de
    core/tax_engine.py et `core.constants.net_b`).

    ⚠️ CORRIGÉ LE 2026-08-27. La formule précédente était
    `1 / ((1−taux)·cote)`, qui suppose la taxe prélevée sur le PAYOUT BRUT —
    un modèle que ce dépôt n'applique nulle part ailleurs. Elle surestimait
    le taux requis, d'autant plus que la cote est courte :

        cote 1,35 → 92,6 % exigés au lieu de 78,1 %  (+14,5 points)
        cote 1,30 → 96,2 % au lieu de 80,6 %         (+15,6 points)
        cote 2,50 → 62,5 % au lieu de 45,5 %         (+17,0 points)

    Le défaut était DORMANT tant que `core.constants.TAX_RATE` valait 0.0 :
    à taux nul les deux formules donnent 1/cote, à la décimale près. Le
    rétablissement du taux réel (0.20) le 2026-08-27 l'a réveillé, et il
    s'est vu tout de suite — la couche d'apprentissage déclarait « prouvée
    perdante » la bande de cotes 1,35 du 2026-08-02, dont le taux de réussite
    mesuré (82,4 %) rapporte en réalité +5,5 % d'EV nette. Poser un plafond
    de cote là-dessus aurait coupé l'essentiel du volume sur une erreur
    d'algèbre.

    Volontairement simple (cote moyenne du segment, pas le prix exact de
    chaque pari) — indicateur de lecture rapide pour le dashboard, pas un
    gate d'émission (le juge réel reste core/tax_engine.py, par signal et
    avec sa probabilité propre).

    `tax_rate` est OBLIGATOIRE (2026-12-13) : son ancien défaut, 0.20, ne
    valait pas `core.constants.TAX_RATE` (0.0 depuis le 2026-09-01, décision
    opérateur) — un appel nu rendait un point mort FAUX, p_breakeven(2.0) =
    0,5556 au lieu de 0,5. Ce module n'importe pas core.constants : chaque
    appelant passe constants.TAX_RATE.
    """
    if avg_odds <= 1.0:
        return 1.0
    return round(1 / (1 + (avg_odds - 1) * (1 - tax_rate)), 4)


def brier_score(predictions: list[tuple[float, int]]) -> float | None:
    """
    Mean Brier score over (predicted_prob, outcome) pairs, outcome in
    {0, 1}. 0 = perfect, 0.25 = an uninformative coin-flip forecast,
    1 = perfectly wrong. Win rate alone can't detect miscalibration — a
    model claiming "70% confident" that only wins 50% of the time can
    still show a healthy-looking aggregate win rate if it's mixed with
    genuinely strong 90%+ picks; brier_reference below is what makes the
    score readable.
    """
    if not predictions:
        return None
    return round(sum((p - o) ** 2 for p, o in predictions) / len(predictions), 4)


def brier_reference(predictions: list[tuple[float, int]]) -> float | None:
    """Brier qu'obtiendrait un modèle PARFAITEMENT calibré sur ces mêmes
    probabilités annoncées — c'est-à-dire la moyenne de p(1-p).

    Sans cette référence, le score brut n'est pas interprétable : le Brier a un
    plancher irréductible qui dépend de la difficulté des paris. Un portefeuille
    de quasi pile-ou-face ne peut PAS descendre sous ~0,25 même en étant
    parfaitement calibré (p=0,50 → 0,2500 ; p=0,55 → 0,2475 ; p=0,60 → 0,2400),
    alors qu'un portefeuille de gros favoris descend naturellement plus bas
    (p=0,70 → 0,2100). Comparer un Brier à une constante revient donc à juger
    la difficulté du marché, pas la qualité du modèle.

    Mesuré le 2026-08-06 : le seuil dur de 0,23 qu'utilisait
    core/learning_layer.py déclarait surconfiants TOUS les sports, y compris le
    football (0,2319 pour une référence de 0,2365) et le basket (0,2304 pour
    0,2463) qui font mieux que leur propre référence. Il forçait donc une
    hausse de plancher à chaque audit — second cliquet, indépendant de celui
    des 60%/82%.
    """
    if not predictions:
        return None
    return round(sum(p * (1 - p) for p, _ in predictions) / len(predictions), 4)
