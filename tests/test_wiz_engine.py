"""
tests/test_wiz_engine.py — la règle de couleur de Wiz (core/wiz_engine.py).

Gardés ici, parce que chacun a une mesure ou une décision derrière lui
(core/constants.py, bloc Wiz) :
  - INDÉPENDANCE : le moteur ne lit du pari que le coupon ;
  - la FORME, le bilan et les votes ne pèsent JAMAIS (étude du 2026-12-04,
    décision opérateur « forme neutre ») ;
  - un MODÈLE ne décide jamais seul (mesuré : un modèle qui contredit le prix
    a tort) ;
  - un absent ne pèse que vu par DEUX sources ;
  - pas de famille décisive lue → pas de couleur. Jamais de couleur fabriquée.
Tests purs.
"""
import ast
import pathlib

import pytest

from core import constants as C
from core import wiz_engine as W
from core import wiz_view as V

RACINE = pathlib.Path(__file__).resolve().parent.parent


def _pari(marche="h2h", selection="Brentford", cote=2.0, match="Brentford vs Manchester City"):
    return W.vue_du_signal({"match": match, "sport": "soccer", "market_key": marche,
                            "selection_name": selection, "xbet_odd": cote})


def _absents(dom=0, ext=0, recoupe=True, titulaire=True):
    un = lambda i: {"nom": f"J{i}", "titulaire": titulaire, "recoupe": recoupe}      # noqa: E731
    return {"recoupe": recoupe, "dom": [un(i) for i in range(dom)], "ext": [un(i) for i in range(ext)]}


def _modele(p_dom=0.40, p_ext=0.35, buts_dom=1.4, buts_ext=1.2):
    return {"source": "bsd", "p_dom": p_dom, "p_nul": 1 - p_dom - p_ext, "p_ext": p_ext,
            "buts_dom": buts_dom, "buts_ext": buts_ext, "confiance": 0.6}


class TestLeCoupon:
    def test_la_vue_ne_porte_que_le_coupon(self):
        vue = W.vue_du_signal({"match": "A Club vs B Club", "sport": "Soccer", "market_key": "h2h",
                               "selection_name": "A Club", "xbet_odd": "1.85",
                               "edge_pct": 9.9, "sharp_prob": 0.61, "consensus_score": 3})
        assert vue == {"sport": "soccer", "market_key": "h2h", "selection": "A Club",
                       "home": "A Club", "away": "B Club", "cote": 1.85}

    @pytest.mark.parametrize("sig", [
        {"match": "Sans séparateur", "market_key": "h2h", "xbet_odd": 2.0},
        {"match": "A Club vs B Club", "market_key": "h2h", "xbet_odd": None},
        {"match": "A Club vs B Club", "market_key": "h2h", "xbet_odd": 1.0},
        {"match": "A Club vs B Club", "market_key": "btts_yes", "xbet_odd": 2.0},
    ])
    def test_un_pari_illisible_nest_pas_etudie(self, sig):
        assert W.vue_du_signal(sig) is None

    def test_le_camp_du_pari(self):
        assert W.camp(_pari("h2h", "Brentford")) == "dom"
        assert W.camp(_pari("h2h", "Manchester City")) == "ext"
        assert W.camp(_pari("spreads_away", "Manchester City -0.5")) == "ext"
        assert W.camp(_pari("totals_over", "Over 2.5")) is None
        assert W.camp(_pari("h2h", "Arsenal")) is None           # ne désigne aucun des deux


class TestIndependance:
    """Le moteur et le run ne peuvent pas répéter le signal : ils ne nomment
    aucune colonne de jugement du pipeline."""
    INTERDITS = ("sharp_prob", "edge_pct", "pinnacle_price", "consensus_score", "kelly_pct",
                 "sharp_sources", "advice", "risk_flag")

    @pytest.mark.parametrize("fichier", ["core/wiz_engine.py", "core/wiz_sources.py", "run_wiz.py"])
    def test_aucune_colonne_de_jugement_nest_nommee(self, fichier):
        source = (RACINE / fichier).read_text(encoding="utf-8")
        assert [m for m in self.INTERDITS if m in source] == []

    def test_le_moteur_nimporte_ni_reseau_ni_base(self):
        arbre = ast.parse((RACINE / "core/wiz_engine.py").read_text(encoding="utf-8"))
        modules = {n.module for n in ast.walk(arbre) if isinstance(n, ast.ImportFrom)} | \
                  {a.name for n in ast.walk(arbre) if isinstance(n, ast.Import) for a in n.names}
        assert modules == {"__future__", "math", "core", "core.paim_engine", "core.settlement",
                           "core.stats_utils", "core.wiz_view"}


class TestLaProbabiliteDunModele:
    def test_le_1x2_devient_un_nul_rembourse(self):
        p, voie = W.probabilite_modele(_pari("h2h", "Brentford"), _modele(0.40, 0.35))
        assert voie == "direct" and abs(p - 0.40 / 0.75) < 1e-9
        p, _ = W.probabilite_modele(_pari("h2h", "Manchester City"), _modele(0.40, 0.35))
        assert abs(p - 0.35 / 0.75) < 1e-9

    def test_un_total_se_calcule_sur_les_buts_attendus(self):
        plus, voie = W.probabilite_modele(_pari("totals_over", "Over 2.5"), _modele(buts_dom=1.5, buts_ext=1.5))
        moins, _ = W.probabilite_modele(_pari("totals_under", "Under 2.5"), _modele(buts_dom=1.5, buts_ext=1.5))
        assert voie == "poisson" and 0.57 < plus < 0.58 and abs(plus + moins - 1) < 1e-6

    def test_une_ligne_entiere_rembourse_et_ne_compte_pas(self):
        """Plus de 3 : le score 2-1 rembourse ; la probabilité est celle de
        gagner SACHANT que le pari n'est pas remboursé."""
        p, _ = W.probabilite_modele(_pari("totals_over", "Over 3.0"), _modele(buts_dom=1.5, buts_ext=1.5))
        p35, _ = W.probabilite_modele(_pari("totals_over", "Over 3.5"), _modele(buts_dom=1.5, buts_ext=1.5))
        assert p > p35

    def test_un_handicap_suit_le_camp(self):
        fort, _ = W.probabilite_modele(_pari("spreads_home", "Brentford -0.5"), _modele(buts_dom=2.4, buts_ext=0.6))
        faible, _ = W.probabilite_modele(_pari("spreads_away", "Manchester City +0.5"),
                                         _modele(buts_dom=2.4, buts_ext=0.6))
        assert fort > 0.75 and abs(fort + faible - 1) < 1e-6

    def test_ce_que_le_reglement_ne_tranche_pas_reste_sans_modele(self):
        modele = _modele()
        assert W.probabilite_modele(_pari("spreads_home", "Brentford -0.25"), modele) is None   # ligne en quart
        assert W.probabilite_modele(_pari("totals_over", "Over"), modele) is None               # ligne illisible
        assert W.probabilite_modele(_pari("totals_over", "Over 2.5"), {"source": "bsd"}) is None
        assert W.probabilite_modele(_pari("totals_over", "Over 2.5"),
                                    _modele(buts_dom=0.0, buts_ext=1.0)) is None


class TestCeQuiPese:
    def test_la_forme_le_bilan_et_les_votes_ne_pesent_jamais(self):
        """Le cas de l'opérateur : une équipe en mauvaise série. Mesuré, la
        forme est déjà dans le prix — elle est notée, pas comptée."""
        faits = {"forme": {"dom": "WWWWW", "ext": "LLLLL"}, "bilan": {"dom": "12-0-0", "ext": "0-0-12"},
                 "votes": {"dom": 3, "nul": 2, "ext": 95, "n": 50000}}
        for selection in ("Brentford", "Manchester City"):
            args = W.arguments(_pari("h2h", selection), faits)
            assert {a["famille"] for a in args} == {"forme", "bilan", "votes"}
            assert all(a["poids"] == 0 and a["sens"] == W.NEUTRE and not a["lu"] for a in args)
            assert W.avis(_pari("h2h", selection), faits)["couleur"] is None

    def test_les_familles_neutres_ne_peuvent_pas_recevoir_de_poids(self):
        """Verrou de lecture : aucun chemin du moteur ne donne un poids à une
        famille neutre. Changer cela exige une nouvelle mesure."""
        source = (RACINE / "core/wiz_engine.py").read_text(encoding="utf-8")
        for famille in W.FAMILLES_NEUTRES:
            assert f'_argument("{famille}", NEUTRE, 0,' in source
            assert source.count(f'_argument("{famille}"') == 1

    def test_un_modele_pese_un_jamais_plus(self):
        vue = _pari("h2h", "Brentford", cote=2.0)                       # la cote annonce 50 %
        pour = W.arguments(vue, {"modele": _modele(0.90, 0.05)})[0]     # modèle : 95 %
        contre = W.arguments(vue, {"modele": _modele(0.05, 0.90)})[0]
        daccord = W.arguments(vue, {"modele": _modele(0.40, 0.38)})[0]  # 51 %
        assert (pour["sens"], pour["poids"]) == (W.POUR, 1)
        assert (contre["sens"], contre["poids"]) == (W.CONTRE, 1)
        assert (daccord["sens"], daccord["poids"]) == (W.NEUTRE, 0)
        assert pour["valeur"]["p_cote"] == 0.5 and pour["libelle"] == "Modèle 95 % · cote 50 %"

    def test_un_modele_seul_ne_colore_jamais(self):
        """Mesuré le 2026-12-04 : là où un modèle doute plus que le prix, le
        camp gagne PLUS que prévu. Il lui faut un second argument."""
        assert C.WIZ_SEUIL_COULEUR >= 2
        for modele in (_modele(0.95, 0.02), _modele(0.02, 0.95)):
            avec = W.avis(_pari("h2h", "Brentford"), {"modele": modele, "absents": _absents(0, 0)})
            assert avec["couleur"] == W.JAUNE and abs(avec["score"]) == 1

    def test_sans_les_absents_un_pari_a_camp_na_pas_davis(self):
        """Relecture du 2026-12-04 : un modèle lu seul donnait un jaune, le
        jaune était figé, et les absents lus au run suivant ne coloraient
        plus rien. Sans la seule famille qui peut colorer, pas d'avis : le
        pari sera réétudié."""
        for marche, selection in (("h2h", "Brentford"), ("spreads_away", "Manchester City -0.5")):
            for absents in (None, _absents(4, 0, recoupe=False)):
                faits = {"modele": _modele(0.95, 0.02)}
                if absents:
                    faits["absents"] = absents
                a = W.avis(_pari(marche, selection), faits)
                assert a["couleur"] is None and a["arguments"], (marche, absents)

    def test_un_total_a_un_avis_des_quune_famille_est_lue(self):
        vue = _pari("totals_over", "Over 2.5", cote=2.0)
        assert W.avis(vue, {"modele": _modele(buts_dom=3.0, buts_ext=2.5)})["couleur"] == W.JAUNE
        assert W.avis(vue, {"absents": _absents(1, 0)})["couleur"] == W.JAUNE
        assert W.avis(vue, {"absents": _absents(1, 0, recoupe=False)})["couleur"] is None

    def test_au_dela_de_quatre_buts_attendus_la_grille_ne_calcule_pas(self):
        vue = _pari("totals_over", "Over 2.5", cote=2.0)
        assert W.probabilite_poisson(vue, 4.0, 1.0) is not None
        assert W.probabilite_poisson(vue, 4.1, 1.0) is None
        assert W.probabilite_poisson(vue, 1.0, 7.9) is None
        # La borne tient sa promesse : la queue hors grille reste sous 0,5 %.
        assert 1 - sum(W._loi(W.BUTS_ATTENDUS_MAX)) < 0.005

    def test_les_absents_pesent_par_ecart_entre_les_camps(self):
        vue = _pari("h2h", "Manchester City")                           # mise sur l'extérieur
        cas = {(0, 2): (W.CONTRE, 1), (0, 4): (W.CONTRE, 2), (2, 0): (W.POUR, 1),
               (5, 1): (W.POUR, 2), (1, 2): (W.NEUTRE, 0), (3, 3): (W.NEUTRE, 0)}
        for (dom, ext), attendu in cas.items():
            a = W.arguments(vue, {"absents": _absents(dom, ext)})[0]
            assert (a["sens"], a["poids"]) == attendu, (dom, ext)

    def test_un_absent_dune_seule_source_ne_pese_pas_et_nautorise_rien(self):
        vue = _pari("h2h", "Manchester City")
        a = W.arguments(vue, {"absents": _absents(0, 6, recoupe=False)})[0]
        assert (a["poids"], a["lu"]) == (0, False) and "(1 source)" in a["libelle"]
        assert a["valeur"]["selection"] == 6                            # noté quand même
        assert W.avis(vue, {"absents": _absents(0, 6, recoupe=False)})["couleur"] is None

    def test_un_remplacant_absent_ne_compte_pas(self):
        vue = _pari("h2h", "Manchester City")
        a = W.arguments(vue, {"absents": _absents(0, 6, titulaire=False)})[0]
        assert (a["poids"], a["valeur"]["selection"], a["valeur"]["signales"]["ext"]) == (0, 0, 6)

    def test_un_total_na_pas_de_camp_les_absents_ny_pesent_pas(self):
        a = W.arguments(_pari("totals_over", "Over 2.5"), {"absents": _absents(6, 0)})[0]
        assert (a["sens"], a["poids"], a["lu"]) == (W.NEUTRE, 0, True)

    def test_les_votes_rares_ne_sont_pas_notes(self):
        vue = _pari("h2h", "Brentford")
        peu = {"dom": 69, "nul": 18, "ext": 13, "n": C.WIZ_VOTES_MIN - 1}
        assert W.arguments(vue, {"votes": peu}) == []
        assez = W.arguments(vue, {"votes": {**peu, "n": 4725}})[0]
        assert assez["libelle"] == "Votes 69 % (4 725)" and assez["poids"] == 0


class TestLaCouleur:
    def test_sans_famille_decisive_lue_pas_de_couleur(self):
        for faits in ({}, None, {"forme": {"dom": "WWWWW", "ext": "LLLLL"}}):
            a = W.avis(_pari(), faits)
            assert a["couleur"] is None and a["version"] == C.WIZ_VERSION

    def test_rien_de_decisif_est_un_avis_jaune(self):
        a = W.avis(_pari(), {"absents": _absents(0, 0)})
        assert (a["couleur"], a["score"]) == (W.JAUNE, 0)

    def test_modele_et_absents_daccord_colorent(self):
        vue = _pari("h2h", "Brentford", cote=2.0)
        vert = W.avis(vue, {"modele": _modele(0.70, 0.10), "absents": _absents(0, 2)})
        rouge = W.avis(vue, {"modele": _modele(0.10, 0.70), "absents": _absents(2, 0)})
        assert (vert["couleur"], vert["score"]) == (W.VERT, 2)
        assert (rouge["couleur"], rouge["score"]) == (W.ROUGE, -2)

    def test_quatre_titulaires_decart_colorent_seuls(self):
        vue = _pari("spreads_home", "Brentford -0.5")
        assert W.avis(vue, {"absents": _absents(4, 0)})["couleur"] == W.ROUGE
        assert W.avis(vue, {"absents": _absents(0, 4)})["couleur"] == W.VERT
        assert W.avis(vue, {"absents": _absents(3, 0)})["couleur"] == W.JAUNE

    def test_deux_arguments_opposes_sannulent(self):
        vue = _pari("h2h", "Brentford", cote=2.0)
        a = W.avis(vue, {"modele": _modele(0.70, 0.10), "absents": _absents(4, 0)})
        assert (a["couleur"], a["score"]) == (W.JAUNE, -1)

    def test_un_total_reste_jaune_quoi_quil_arrive(self):
        """Voulu, pas un défaut : sans camp, seuls les buts attendus d'un
        modèle parlent, et un modèle ne décide pas seul."""
        vue = _pari("totals_over", "Over 2.5", cote=2.0)
        a = W.avis(vue, {"modele": _modele(buts_dom=3.0, buts_ext=2.5), "absents": _absents(6, 0)})
        assert (a["couleur"], a["score"]) == (W.JAUNE, 1)

    def test_le_titre_court_enchaine_les_libelles(self):
        a = W.avis(_pari("h2h", "Brentford"), {"absents": _absents(0, 2), "forme": {"dom": "WDDLW", "ext": "LLDWW"}})
        assert V.titre_court(a["arguments"]) == "Absents titulaires 0 · adverse 2 · Forme 2-2-1 · adverse 2-1-2"
        assert V.titre_court(None) == ""

    def test_les_couleurs_et_leurs_pastilles(self):
        assert V.COULEURS == ("vert", "jaune", "rouge") and set(V.PASTILLES) == set(V.COULEURS)
