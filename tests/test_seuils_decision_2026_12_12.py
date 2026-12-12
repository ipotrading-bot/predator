"""
tests/test_seuils_decision_2026_12_12.py — seuils du tennis et du hockey à
1,5 % par DÉFAUT, décision opérateur du 2026-12-12 (« ok appliquer 1,5 »).

Ce qui a cassé : `meta.threshold_tennis = 1.5`, posé à la main le 11-17, a été
retiré par l'audit du 12-07 quand le verdict du tennis est passé de « gain » à
« neutre » pour deux paris ; redevenu « gain » le 12-12, il restait gelé à 2,0
par la règle des 20 réglés neufs. Une clé meta posée à la cible d'un verdict
disparaît avec ce verdict : une décision opérateur vit dans le défaut.

Gardés ici : les deux défauts au plancher du moteur ; un verdict neutre ne les
défait plus ; un gain prouvé ne descend pas sous le plancher ; une perte
prouvée remonte seule ; les sports voisins n'ont pas bougé.
"""
import run_engine as eng
from core import learning_layer as ll
from core.constants import EV_EDGE_FLOOR

_SPORTS = ("tennis", "hockey")


class TestDefautsAuPlancher:
    def test_les_deux_defauts_valent_le_plancher_du_moteur(self):
        for sport in _SPORTS:
            assert ll.SPORT_DEFAULTS[sport] == EV_EDGE_FLOOR == 1.5

    def test_sans_cle_meta_le_scan_applique_un_virgule_cinq(self):
        """Aucune clé posée (l'état de la base au 12-12) : le défaut vaut."""
        for sport in _SPORTS:
            for famille in ("h2h", "totals", "spreads"):
                assert eng._segment_min_edge(dict(ll.SPORT_DEFAULTS), {}, sport, famille) == 1.5

    def test_un_verdict_neutre_ne_pose_rien_donc_ne_defait_rien(self):
        """La panne du 12-07 : neutre → clé retirée → retour à 2,0. Le retour
        se fait désormais sur 1,5."""
        for sport in _SPORTS:
            assert ll._cible_seuil("neutre", ll.SPORT_DEFAULTS[sport]) is None


class TestLeMecanismeGardeLaMain:
    def test_un_gain_prouve_ne_descend_pas_sous_le_plancher(self):
        for sport in _SPORTS:
            cible = ll._cible_seuil("gain", ll.SPORT_DEFAULTS[sport])
            assert cible == 1.0   # ce que l'audit posera en meta
            assert eng._segment_min_edge({sport: cible}, {}, sport, "h2h") == EV_EDGE_FLOOR

    def test_une_perte_prouvee_remonte_seule_au_plafond(self):
        for sport in _SPORTS:
            assert ll._cible_seuil("perte", ll.SPORT_DEFAULTS[sport]) == ll._THRESHOLD_MAX
            assert eng._segment_min_edge({sport: ll._THRESHOLD_MAX}, {}, sport, "h2h") == ll._THRESHOLD_MAX


class TestPerimetreDeLaDecision:
    def test_les_sports_non_nommes_ne_bougent_pas(self):
        attendus = {"baseball": 2.0, "mma": 2.0, "euroleague_basketball": 2.0,
                    "basketball": 1.5, "soccer": 1.2, "americanfootball": 1.5}
        for sport, valeur in attendus.items():
            assert ll.SPORT_DEFAULTS[sport] == valeur
