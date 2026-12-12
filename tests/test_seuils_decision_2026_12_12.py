"""
tests/test_seuils_decision_2026_12_12.py — seuils du tennis et du hockey à
1,5 % par DÉFAUT, décision opérateur du 2026-12-12 (« ok appliquer 1,5 »).

Ce qui a cassé : `meta.threshold_tennis = 1.5`, posé à la main le 11-17, a été
retiré par l'audit du 12-07 quand le verdict du tennis est passé de « gain » à
« neutre » pour deux paris ; redevenu « gain » le 12-12, il restait gelé à 2,0
par la règle des 20 réglés neufs. Une clé meta posée à la cible d'un verdict
disparaît avec ce verdict : une décision opérateur vit dans le défaut.

Gardés ici : les deux défauts au plancher du moteur ; une clé retirée par un
verdict neutre retombe sur 1,5 (la panne, rejouée) ; un gain prouvé, sport ou
segment, ne descend pas sous le plancher ; une perte prouvée remonte seule ;
les sports voisins n'ont pas bougé.
"""
import run_engine as eng
from core import learning_layer as ll
from core.constants import EV_EDGE_FLOOR

_SPORTS = ("tennis", "hockey")


class _Meta:
    """Table `meta` en mémoire : juste ce que lisent load_thresholds et
    _poser_ou_retirer (select/like, delete/eq, upsert)."""

    def __init__(self, lignes: dict[str, str]):
        self.lignes = dict(lignes)
        self._op = None

    def table(self, nom):
        assert nom == "meta"
        return self

    def select(self, _cols):
        self._op = ("select", None)
        return self

    def like(self, _col, motif):
        self._op = ("select", motif.rstrip("%"))
        return self

    def delete(self):
        self._op = ("delete", None)
        return self

    def eq(self, _col, cle):
        self._op = (self._op[0], cle)
        return self

    def upsert(self, ligne):
        self.lignes[ligne["key"]] = ligne["value"]
        self._op = ("upsert", None)
        return self

    def execute(self):
        op, arg = self._op
        if op == "delete":
            self.lignes.pop(arg, None)
        data = [{"key": k, "value": v} for k, v in self.lignes.items()
                if op == "select" and k.startswith(arg or "")]
        return type("R", (), {"data": data})()


class TestDefautsAuPlancher:
    def test_les_deux_defauts_valent_le_plancher_du_moteur(self):
        for sport in _SPORTS:
            assert ll.SPORT_DEFAULTS[sport] == EV_EDGE_FLOOR == 1.5

    def test_sans_cle_meta_le_chargement_rend_le_defaut(self):
        """Aucune clé posée (l'état de la base au 12-12) : load_thresholds
        rend 1,5 — lu AVANT la borne du moteur, qui masquerait un défaut
        tombé plus bas."""
        charges = ll.load_thresholds(_Meta({}))
        for sport in _SPORTS:
            assert charges[sport] == 1.5
            for famille in ("h2h", "totals", "spreads"):
                assert eng._segment_min_edge(charges, {}, sport, famille) == 1.5

    def test_une_cle_retiree_par_un_verdict_neutre_retombe_sur_un_virgule_cinq(self):
        """La panne du 12-07, rejouée : une clé posée, le verdict passe à
        neutre, assez de réglés neufs → la clé est RETIRÉE. Le scan suivant
        chargeait 2,0 ; il charge désormais 1,5."""
        for sport in _SPORTS:
            cle = f"threshold_{sport}"
            base = _Meta({cle: "1.0"})
            lignes: list[str] = []
            tenu = ll._poser_ou_retirer(
                base, cle, sport, 1.0, ll._cible_seuil("neutre", ll.SPORT_DEFAULTS[sport]),
                60, "60:abc", {}, "neutre", sport, ll.SPORT_DEFAULTS[sport], lignes,
                "2026-12-12T00:00:00")
            assert tenu is None and cle not in base.lignes
            assert ll.load_thresholds(base)[sport] == 1.5
            assert "défaut 1.50%" in lignes[0]


class TestLeMecanismeGardeLaMain:
    def test_un_gain_prouve_ne_descend_pas_sous_le_plancher(self):
        for sport in _SPORTS:
            cible = ll._cible_seuil("gain", ll.SPORT_DEFAULTS[sport])
            assert cible == 1.0   # ce que l'audit posera en meta
            assert eng._segment_min_edge({sport: cible}, {}, sport, "h2h") == EV_EDGE_FLOOR

    def test_un_segment_pose_a_un_ne_descend_pas_non_plus(self):
        for sport in _SPORTS:
            for famille in ("h2h", "totals", "spreads"):
                assert eng._segment_min_edge(dict(ll.SPORT_DEFAULTS), {f"{sport}:{famille}": 1.0},
                                             sport, famille) == EV_EDGE_FLOOR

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


class TestSeuilAfficheParLeDashboard:
    """/ledger tenait sa propre table de défauts (football 2,5, tennis 1,8,
    NFL 2,0) : fausse depuis des mois, et encore plus après cette décision.
    Le dashboard lit désormais le moteur — règle n°6."""

    def test_sans_cle_le_defaut_du_moteur_borne_au_plancher(self):
        for sport in ("tennis", "hockey", "americanfootball", "basketball"):
            assert ll.seuil_affiche(sport, {}) == (1.5, 1.5)
        # Football : défaut 1,2 mais le moteur n'émet rien sous 1,5.
        assert ll.seuil_affiche("soccer", {}) == (EV_EDGE_FLOOR, EV_EDGE_FLOOR)
        assert ll.seuil_affiche("baseball", {}) == (2.0, 2.0)

    def test_une_cle_posee_sous_le_plancher_saffiche_au_plancher(self):
        """`threshold_tennis = 1.0` (gain prouvé) vaut 1,5 à l'émission :
        jamais de « ↓ 1,0 % » à l'écran."""
        assert ll.seuil_affiche("tennis", {"tennis": 1.0}) == (1.5, 1.5)

    def test_un_seuil_remonte_sur_perte_prouvee_se_voit(self):
        applique, defaut = ll.seuil_affiche("hockey", {"hockey": ll._THRESHOLD_MAX})
        assert applique == ll._THRESHOLD_MAX > defaut == 1.5

    def test_le_seuil_affiche_est_celui_du_scan(self):
        for sport in ll.SPORT_DEFAULTS:
            for poses in ({}, {sport: 1.0}, {sport: 6.0}):
                charges = {**ll.SPORT_DEFAULTS, **poses}
                assert ll.seuil_affiche(sport, poses)[0] == eng._segment_min_edge(charges, {}, sport, "h2h")

    def test_un_sport_hors_scan_na_pas_de_seuil(self):
        for sport in ("esports", "darts", "tabletennis"):
            assert ll.seuil_affiche(sport, {"esports": 2.2}) is None

    def test_le_dashboard_ne_tient_plus_de_table_de_seuils(self):
        import pathlib
        racine = pathlib.Path(__file__).resolve().parent.parent
        source = (racine / "api" / "index.py").read_text(encoding="utf-8")
        assert "_DEFAULT_T" not in source
        assert "seuil_affiche(sport, thresholds)" in source
        gabarit = (racine / "templates" / "ledger.html").read_text(encoding="utf-8")
        assert "t is not none" in gabarit   # un sport hors scan ne compare pas None à un nombre
