"""
tests/test_audit_1212_maths.py — gardiens des correctifs MATHS / RISQUE de
l'audit du 2026-12-12. Tests purs : ni réseau, ni base, ni gabarit.

  · disjoncteurs : un fantôme (`is_shadow`) n'entre pas dans la fenêtre ;
  · `strict_team_match` : un nom vide n'apparie plus rien (il valait joker) ;
  · `wilson_ci` : gains hors de [0, n] bornés au lieu de lever ;
  · copule gaussienne : marges 0 et 1 sans `inv_cdf` qui lève ;
  · `p_breakeven` : aucun appelant de production ne s'appuie sur le défaut 0,20 ;
  · un seul `MAX_EDGE` dans le dépôt.
"""
import ast
from pathlib import Path

import pytest

import core.constants as constants
import core.paim_engine as paim_engine
import core.risk_manager as risk_manager
from core.paim_engine import resolve_selection_side, strict_team_match
from core.stats_utils import wilson_ci
from core.tax_engine import _pairwise_gaussian_copula_joint, is_combo_tax_viable

RACINE = Path(__file__).resolve().parent.parent


# ── Faux client Supabase : applique réellement eq / in_ / order / limit ──

class _Requete:
    def __init__(self, lignes):
        self._lignes = list(lignes)
        self._eq, self._in, self._limite, self._ordre = {}, {}, None, None

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self._eq[col] = val
        return self

    def in_(self, col, vals):
        self._in[col] = list(vals)
        return self

    def order(self, col, desc=False, **_k):
        self._ordre = (col, desc)
        return self

    def limit(self, n, *_a, **_k):
        self._limite = n
        return self

    def upsert(self, *_a, **_k):
        return self

    def execute(self):
        lignes = [r for r in self._lignes
                  if all(r.get(c) == v for c, v in self._eq.items())
                  and all(r.get(c) in v for c, v in self._in.items())]
        if self._ordre:
            col, desc = self._ordre
            lignes.sort(key=lambda r: r.get(col) or "", reverse=desc)
        if self._limite is not None:
            lignes = lignes[:self._limite]
        return type("R", (), {"data": lignes})()


class _SB:
    def __init__(self, ledger):
        self._ledger = ledger

    def table(self, nom):
        return _Requete(self._ledger if nom == "ai_learning_ledger" else [])


def _ligne(outcome, minute, is_shadow, sport="soccer"):
    return {"outcome": outcome, "kelly_pct": 10.0, "odds": 2.0, "sport": sport,
            "created_at": f"2026-12-01T{minute // 60:02d}:{minute % 60:02d}:00",
            "is_shadow": is_shadow}


def _pertes_fantomes_recentes_gains_reels_anciens():
    reels = [_ligne("WIN", i, False) for i in range(20)]
    fantomes = [_ligne("LOSS", 100 + i, True) for i in range(20)]
    return reels + fantomes


def _gains_fantomes_recents_pertes_reelles_anciennes():
    reels = [_ligne("LOSS", i, False) for i in range(20)]
    fantomes = [_ligne("WIN", 100 + i, True) for i in range(20)]
    return reels + fantomes


class TestDisjoncteurSansFantomes:
    """Un fantôme n'a jamais été annoncé ni joué : 20 fantômes perdants ne
    doivent pas couper l'annonce, et 20 fantômes gagnants ne doivent pas
    masquer 20 pertes réelles."""

    def test_des_fantomes_perdants_n_ouvrent_pas_le_disjoncteur_global(self):
        sb = _SB(_pertes_fantomes_recentes_gains_reels_anciens())
        assert risk_manager.check_circuit_breaker(sb, window_n=20, limit_pct=0.25) is False

    def test_des_fantomes_gagnants_ne_masquent_pas_les_pertes_reelles(self):
        sb = _SB(_gains_fantomes_recents_pertes_reelles_anciennes())
        assert risk_manager.check_circuit_breaker(sb, window_n=20, limit_pct=0.25) is True

    def test_disjoncteur_par_sport_ignore_aussi_les_fantomes(self):
        sb = _SB(_pertes_fantomes_recentes_gains_reels_anciens())
        assert risk_manager.check_circuit_breaker_by_sport(
            sb, "soccer", window_n=20, limit_pct=0.25) is False
        sb = _SB(_gains_fantomes_recents_pertes_reelles_anciennes())
        assert risk_manager.check_circuit_breaker_by_sport(
            sb, "soccer", window_n=20, limit_pct=0.25) is True

    def test_les_seuils_du_disjoncteur_ne_bougent_pas(self):
        assert risk_manager.DRAWDOWN_WINDOW_N == 20
        assert risk_manager.DRAWDOWN_LIMIT_PCT == 0.25


class TestNomVideNApparieRien:
    @pytest.mark.parametrize("a, b", [
        ("", "Arsenal"), ("Arsenal", ""), ("", ""), (None, "Arsenal"),
        ("Arsenal", None), ("   ", "Arsenal"), ("Arsenal", "  "),
    ])
    def test_un_nom_vide_ne_valide_jamais(self, a, b):
        assert strict_team_match(a, b) is False

    def test_un_nom_reduit_a_rien_ne_valide_pas(self):
        # « FC » et « SC » ne sont que des suffixes de club : normalisés, il
        # ne reste rien — rien ne désigne une équipe.
        assert strict_team_match("FC", "SC") is False

    def test_les_vrais_appariements_tiennent(self):
        assert strict_team_match("FC Barcelona", "Barcelona")
        assert strict_team_match("Man Utd", "Manchester United")
        assert not strict_team_match("Real Sociedad", "Real Oviedo")

    def test_le_rapprochement_de_sources_ne_prend_plus_une_ligne_sans_nom(self):
        from core.harvester import _fuzzy_match_event
        sans_nom = {"home": "", "away": ""}
        vrai = {"home": "Arsenal", "away": "Chelsea"}
        assert _fuzzy_match_event({"home": "Arsenal", "away": "Chelsea"},
                                  [sans_nom, vrai]) is vrai

    def test_le_cote_d_une_selection_reste_inchange(self):
        assert resolve_selection_side("Arsenal", "Arsenal", "Chelsea") is True
        assert resolve_selection_side("", "Arsenal", "Chelsea") is None


class TestSigleSeulIdentique:
    """Un nom réduit à rien par la normalisation (« AFC ») n'apparie rien
    par ressemblance, mais deux libellés IDENTIQUES sont la même équipe —
    sinon ses matchs ne fusionnent plus entre sources ni ne se règlent."""

    def test_deux_sigles_identiques(self):
        assert strict_team_match("AFC", "AFC") is True
        assert strict_team_match("afc ", " AFC") is True

    def test_un_sigle_n_apparie_rien_d_autre(self):
        assert strict_team_match("AFC", "FC") is False
        assert strict_team_match("AFC", "AFC Ajax") is False
        assert strict_team_match("AFC U19", "AFC") is False


class TestWilsonBorne:
    def test_plus_de_gains_que_de_paris_ne_leve_pas(self):
        assert wilson_ci(5, 3) == wilson_ci(3, 3)

    def test_gains_negatifs_bornes_a_zero(self):
        assert wilson_ci(-1, 3) == wilson_ci(0, 3)

    def test_valeurs_ordinaires_inchangees(self):
        bas, haut = wilson_ci(60, 100)
        assert bas == pytest.approx(0.502, abs=1e-3)
        assert haut == pytest.approx(0.691, abs=1e-3)


class TestCopuleMargesDegenerees:
    def test_marge_certaine(self):
        assert _pairwise_gaussian_copula_joint(1.0, 0.6, -0.2) == pytest.approx(0.6)
        assert _pairwise_gaussian_copula_joint(0.6, 1.0, -0.2) == pytest.approx(0.6)

    def test_marge_impossible(self):
        assert _pairwise_gaussian_copula_joint(0.0, 0.6, -0.2) == 0.0

    def test_mode_discount_a_proba_un_ne_leve_pas(self):
        jambes = [{"true_prob": 1.0, "odds": 1.5, "correlation_group": "g"},
                  {"true_prob": 0.6, "odds": 2.0, "correlation_group": "g"}]
        assert is_combo_tax_viable(jambes, tax_rate=0.0, correlation_mode="discount",
                                   rho=0.2) is True


def _appels_nus_de_p_breakeven():
    """(fichier, ligne) de tout appel de production à p_breakeven sans taux."""
    fichiers = [f for d in ("core", "api", "scripts") for f in (RACINE / d).rglob("*.py")]
    fichiers += list(RACINE.glob("run_*.py"))
    nus = []
    for f in fichiers:
        arbre = ast.parse(f.read_text(encoding="utf-8"))
        for n in ast.walk(arbre):
            if (isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", None))
                    == "p_breakeven"):
                if len(n.args) < 2 and not any(k.arg == "tax_rate" for k in n.keywords):
                    nus.append((f.relative_to(RACINE).as_posix(), n.lineno))
    return nus


def test_aucun_appel_de_production_ne_repose_sur_le_defaut_de_taxe_de_p_breakeven():
    """Le défaut 0,20 de p_breakeven n'est pas TAX_RATE (0,0) : un appel nu
    afficherait un point mort faux."""
    assert _appels_nus_de_p_breakeven() == []


def test_un_seul_plafond_d_edge():
    """Deux MAX_EDGE se tenaient synchrones à la main ; seul celui du moteur
    est lu (règle 6)."""
    assert not hasattr(constants, "MAX_EDGE")
    assert paim_engine.MAX_EDGE == 15.0
