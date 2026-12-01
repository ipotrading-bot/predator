"""
tests/test_marche_ligues.py — le marché suit-il nos choix, ligue par ligue ?
(2026-12-01, `python scripts/ops.py marche`).

Le 2026-12-01 l'opérateur a jugé le Brésil puis la Premier League à l'œil ;
le réalisé contre l'annoncé (z) et la dérive du prix sharp (t) n'existaient
que par sport. Gardés ici :
  1. le regroupement des libellés d'une même ligue (celui du dashboard) ;
  2. recommandés de la zone jouable seulement ;
  3. z, dérive depuis l'OUVERTURE, t — clôture oracle ou absente ignorée ;
  4. les seuils de LECTURE et leur plancher d'effectif ;
  5. une lecture ne décide de rien : le moteur n'importe pas ce module.
Tests purs : aucun réseau, aucune base.
"""
import inspect
import pathlib

from core import marche_ligues as ml

RACINE = pathlib.Path(__file__).resolve().parent.parent


def _l(ligue, outcome, p=0.60, cote=1.75, cloture=None, minutes=300, **extra):
    """Une ligne de ledger. `cloture` : cote sharp de clôture (None = non capturée)."""
    d = {"league": ligue, "sport": "soccer", "outcome": outcome, "odds": cote, "sharp_prob": p,
         "time_to_match_minutes": minutes, "is_shadow": False,
         "closing_pinnacle_price": cloture, "closing_source": "pinnacle" if cloture else None}
    d.update(extra)
    return d


def _serie(ligue, gagnes, perdus, **kw):
    return [_l(ligue, "WIN", **kw) for _ in range(gagnes)] + [_l(ligue, "LOSS", **kw) for _ in range(perdus)]


class TestRegroupement:
    def test_les_libelles_dune_meme_ligue_ne_font_quune_ligne(self):
        rows = _serie("EPL", 10, 6) + _serie("England - Premier League", 4, 2)
        (d,) = ml.marche_par_ligue(rows)["ligues"]
        assert d["n"] == 22 and d["gagnes"] == 14 and d["ligue"] == "EPL"

    def test_les_petites_ligues_sont_agregees(self):
        rows = _serie("EPL", 12, 8) + _serie("Ligue Test A", 3, 1) + _serie("Ligue Test B", 2, 2)
        res = ml.marche_par_ligue(rows)
        assert [d["ligue"] for d in res["ligues"]] == ["EPL"]
        assert res["autres"]["n"] == 8 and "2 ligues" in res["autres"]["ligue"]
        assert res["ensemble"]["n"] == 28


class TestPerimetreDeLaLecture:
    def test_ni_fantomes_ni_hors_zone_ni_rembourses(self):
        rows = (_serie("EPL", 10, 6)
                + [_l("EPL", "WIN", is_shadow=True)] * 5       # jamais envoyés
                + [_l("EPL", "LOSS", minutes=60)] * 5          # sous T-2h
                + [_l("EPL", "PUSH")] * 5)                     # remboursés : ni gagnés ni perdus
        (d,) = ml.marche_par_ligue(rows)["ligues"]
        assert (d["n"], d["gagnes"], d["perdus"]) == (16, 10, 6)

    def test_sans_ligne_rien_ne_tombe(self):
        res = ml.marche_par_ligue([])
        assert res == {"ligues": [], "autres": None, "ensemble": None, "faux_positifs_attendus": 0.0}


class TestMesures:
    def test_z_unites_et_attendus(self):
        (d,) = ml.marche_par_ligue(_serie("EPL", 9, 11, p=0.60, cote=1.75))["ligues"]
        assert d["attendus"] == 12.0 and d["unites"] == round(9 * 0.75 - 11, 2)
        assert d["z"] == round((9 - 12) / (20 * 0.6 * 0.4) ** 0.5, 2)

    def test_la_derive_part_de_louverture(self):
        """Annoncé 0,60 à l'ouverture (cote juste 1,667) ; clôture à 1,75 : le
        marché est parti CONTRE nous de −4,76 %. Le dernier prix ne compte pas."""
        rows = _serie("EPL", 10, 10, p=0.50, cloture=1.75, ouverture_sharp_prob=0.60)
        (d,) = ml.marche_par_ligue(rows)["ligues"]
        assert d["derive_moy"] == round(((1 / 0.60) / 1.75 - 1) * 100, 2)
        assert d["derive_n"] == 20 and d["part_positive"] == 0.0
        assert d["t_derive"] is None, "variance nulle : pas de t inventé"

    def test_cloture_oracle_ou_absente_ignoree(self):
        """Règle 14 : jamais de dérive sans prix postérieur OBSERVÉ."""
        rows = (_serie("EPL", 8, 8) + [_l("EPL", "WIN", cloture=1.60, closing_source="oracle")] * 4)
        (d,) = ml.marche_par_ligue(rows)["ligues"]
        assert d["derive_n"] == 0 and d["derive_moy"] is None and d["t_derive"] is None

    def test_le_t_est_celui_dune_moyenne(self):
        rows = [_l("EPL", "WIN", cloture=c) for c in (1.60, 1.70, 1.80, 1.75)] * 5
        (d,) = ml.marche_par_ligue(rows)["ligues"]
        vals = [((1 / 0.60) / c - 1) * 100 for c in (1.60, 1.70, 1.80, 1.75)] * 5
        moy = sum(vals) / 20
        sd = (sum((v - moy) ** 2 for v in vals) / 19) ** 0.5
        assert d["t_derive"] == round(moy / (sd / 20 ** 0.5), 2)


class TestLecture:
    def test_contre_exige_trente_paris(self):
        assert ml.lecture(30, -2.0, 0, None, None) == ml.CONTRE
        assert ml.lecture(29, -3.5, 0, None, None) == ""
        assert ml.lecture(29, -3.5, 29, -4.0, -3.0) == ml.SURVEILLER

    def test_contre_par_la_derive_seule(self):
        assert ml.lecture(40, +0.5, 30, -1.5, -2.0) == ml.CONTRE
        assert ml.lecture(40, +0.5, 29, -1.5, -2.6) == ""

    def test_a_surveiller_demande_les_deux_signes(self):
        assert ml.lecture(15, -1.0, 15, -0.1, -0.2) == ml.SURVEILLER
        assert ml.lecture(15, -1.0, 15, +0.1, +0.2) == ""
        assert ml.lecture(14, -1.9, 14, -2.0, -1.9) == ""
        assert ml.lecture(60, -0.85, 56, -1.24, -1.85) == "", "la Premier League du 12-01 en zone jouable"

    def test_les_contre_sortent_en_tete(self):
        rows = (_serie("Serie A - Italy", 24, 6) + _serie("EPL", 9, 21)
                + _serie("La Liga - Spain", 14, 6, cloture=1.80))
        res = ml.marche_par_ligue(rows)
        assert [d["lecture"] for d in res["ligues"]][0] == ml.CONTRE
        assert res["ligues"][0]["ligue"] == "EPL"

    def test_les_faux_positifs_attendus_sont_dits(self):
        rows = _serie("EPL", 20, 12) + _serie("Serie A - Italy", 20, 12) + _serie("MLS", 10, 6)
        res = ml.marche_par_ligue(rows)
        assert res["faux_positifs_attendus"] == round(2 * ml.P_UNILATERAL_2 * 2, 1)


class TestUneLectureNeDecideRien:
    def test_le_moteur_nimporte_pas_ce_module(self):
        for fichier in ("run_engine.py", "core/learning_layer.py", "core/paim_engine.py"):
            assert "marche_ligues" not in (RACINE / fichier).read_text(encoding="utf-8"), fichier

    def test_pourquoi_budget_et_revue_sont_ecrits(self):
        doc = ml.__doc__
        assert "COMPARAISONS MULTIPLES" in doc and "Revue le 2027-01-31" in doc
        assert "décision opérateur" in doc and "0 requête externe" in doc

    def test_la_commande_existe_et_ne_tourne_dans_aucun_workflow(self):
        src = (RACINE / "scripts" / "ops.py").read_text(encoding="utf-8")
        assert 'elif cmd == "marche":' in src and "ops.py marche [jours]" in src
        assert "sb_meta_set" not in inspect.getsource(__import__("scripts.ops", fromlist=["marche"]).marche)
        for wf in (RACINE / ".github" / "workflows").glob("*.yml"):
            assert "ops.py marche" not in wf.read_text(encoding="utf-8"), wf.name
