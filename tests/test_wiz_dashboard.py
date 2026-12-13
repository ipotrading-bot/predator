"""
tests/test_wiz_dashboard.py — ce que le dashboard montre de Wiz.

Trois engagements pris envers l'opérateur le 2026-12-04, gardés ici :

  1. ZÉRO PERTURBATION — la lecture de `wiz_avis` est isolée : la table
     absente ou une panne laissent l'accueil et ses paris intacts, sans
     pastille. Le dashboard ne fait que LIRE, et l'API des signaux ne porte
     rien de Wiz.
  2. LA COULEUR SEULE — sur l'accueil un pari reçoit une pastille et un titre
     court, jamais les arguments ; jamais une couleur fabriquée.
  3. JAMAIS UN TAUX NU (règle dure n°7) — la réussite d'une couleur sort avec
     Wilson et le point mort.

Tests purs : aucun réseau, aucun rendu de gabarit (les gabarits sont lus
comme du texte). Le rendu réel est l'affaire de la skill
`predator-dashboard-check`.
"""
from __future__ import annotations

import ast
import pathlib
import re
from datetime import datetime, timezone

import pytest

import api.index as dash
from core import constants as C
from core import wiz_view as V

RACINE = pathlib.Path(__file__).resolve().parent.parent
GABARITS = ("index", "audit", "ledger", "system", "performance", "wiz")
MENU = ["/", "/system", "/wiz", "/performance"]
INDEX_PY = (RACINE / "api/index.py").read_text(encoding="utf-8")


def _gabarit(nom: str) -> str:
    return (RACINE / "templates" / f"{nom}.html").read_text(encoding="utf-8")


def _fonction(nom: str) -> ast.FunctionDef:
    for noeud in ast.walk(ast.parse(INDEX_PY)):
        if isinstance(noeud, ast.FunctionDef) and noeud.name == nom:
            return noeud
    raise AssertionError(f"api/index.py n'a plus de fonction {nom}")


def _route(chemin: str) -> ast.FunctionDef:
    """La fonction servie à ce chemin, trouvée par son décorateur."""
    for noeud in ast.walk(ast.parse(INDEX_PY)):
        if isinstance(noeud, ast.FunctionDef) and any(
                isinstance(d, ast.Call) and d.args and getattr(d.args[0], "value", None) == chemin
                for d in noeud.decorator_list):
            return noeud
    raise AssertionError(f"api/index.py ne sert plus {chemin}")


def _avis(signal_id, couleur, **plus):
    return {"signal_id": signal_id, "match": f"A{signal_id} vs B{signal_id}", "sport": "soccer",
            "selection_name": f"A{signal_id}", "market_key": "h2h", "league": "Ligue",
            "match_time": f"2026-12-{signal_id:02d}T19:00:00+00:00", "cote_vue": 2.0,
            "couleur": couleur, "score": 0,
            "arguments": [{"famille": "absents", "sens": "contre", "poids": 2, "lu": True,
                           "libelle": "Absents titulaires 4 · adverse 0", "valeur": {"dom": ["X"]}},
                          {"famille": "forme", "sens": "neutre", "poids": 0,
                           "libelle": "Forme 1-1-3 · adverse 4-1-0"}], **plus}


class _BaseQuiLeve:
    def __init__(self):
        self.appels = 0

    def table(self, nom):
        self.appels += 1
        raise RuntimeError(f'relation "public.{nom}" does not exist')


# ── 1. la pastille de l'accueil ───────────────────────────────────────────

class TestLaPastille:
    def test_un_pari_colore_recoit_sa_pastille_et_un_titre_court(self):
        paris = [{"id": 1, "match": "A1 vs B1"}]
        assert V.poser(paris, [_avis(1, "rouge")]) == 1
        assert paris[0]["wiz"] == "rouge"
        assert paris[0]["wiz_titre"] == "Absents titulaires 4 · adverse 0 · Forme 1-1-3 · adverse 4-1-0"

    def test_rien_dautre_nest_attache_au_pari(self):
        """L'accueil recopie chaque pari dans son script : ni les arguments
        ni leurs chiffres bruts n'y partent."""
        paris = [{"id": 1}]
        V.poser(paris, [_avis(1, "vert")])
        assert set(paris[0]) == {"id", "wiz", "wiz_titre"}

    @pytest.mark.parametrize("couleur", [None, "", "bleu"])
    def test_jamais_une_couleur_fabriquee(self, couleur):
        paris = [{"id": 1}, {"id": 2}]
        assert V.poser(paris, [_avis(1, couleur)]) == 0
        assert paris == [{"id": 1}, {"id": 2}]

    def test_les_trois_couleurs_ont_une_pastille_et_une_seule_definition(self):
        assert V.COULEURS == ("vert", "jaune", "rouge") and set(V.PASTILLES) == set(V.COULEURS)
        moteur = (RACINE / "core/wiz_engine.py").read_text(encoding="utf-8")
        assert "from core.wiz_view import" in moteur
        assert not re.search(r'^VERT\s*,|^PASTILLES\s*=', moteur, re.MULTILINE)

    def test_le_gabarit_dessine_la_pastille_et_porte_son_titre(self):
        html = _gabarit("index")
        assert "{% if s.wiz %}" in html and 'class="wz-dot wz-{{ s.wiz }}"' in html and "s.wiz_titre" in html

    def test_la_pastille_est_dessinee_jamais_un_emoji(self):
        """La couleur est tout ce que l'opérateur lit : elle ne dépend pas
        d'une police d'emojis. Une classe CSS par couleur, aucune en trop."""
        css = (RACINE / "api/static/css/predator.css").read_text(encoding="utf-8")
        for couleur in V.COULEURS:
            assert re.search(rf"^\.wz-{couleur}\s*\{{[^}}]*background", css, re.MULTILINE), couleur
        assert not set(V.PASTILLES.values()) & set(_gabarit("wiz"))
        pastille = re.search(r"\{% if s\.wiz %\}.*?\{% endif %\}</span>", _gabarit("index")).group(0)
        assert not set(V.PASTILLES.values()) & set(pastille) and "{{ s.wiz }}" in pastille


# ── 2. la lecture est isolée ──────────────────────────────────────────────

class TestLaLectureEstIsolee:
    def test_une_table_absente_ne_touche_pas_les_paris(self):
        paris = [{"id": 1, "sport": "soccer", "match": "A vs B"}]
        base = _BaseQuiLeve()
        assert dash._poser_wiz(base, paris) is None
        assert base.appels == 1 and paris == [{"id": 1, "sport": "soccer", "match": "A vs B"}]

    def test_aucune_requete_quand_rien_nest_a_lire(self):
        base = _BaseQuiLeve()
        dash._poser_wiz(base, [{"id": 1, "sport": "tennis"}, {"sport": "soccer"}])
        dash._poser_wiz(base, [])
        assert base.appels == 0

    def test_aucune_requete_quand_wiz_est_eteint(self, monkeypatch):
        monkeypatch.setattr(C, "WIZ_ACTIF", False)
        base = _BaseQuiLeve()
        dash._poser_wiz(base, [{"id": 1, "sport": "soccer"}])
        assert base.appels == 0

    def test_le_corps_entier_est_sous_son_propre_try(self):
        """Le try/except de la route viderait la page d'accueil : celui de
        `_poser_wiz` est le sien, et il couvre TOUT son corps."""
        corps = [n for n in _fonction("_poser_wiz").body
                 if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        assert len(corps) == 1 and isinstance(corps[0], ast.Try)
        attrapes = [h.type.id for h in corps[0].handlers if isinstance(h.type, ast.Name)]
        assert attrapes == ["Exception"]

    def test_laccueil_pose_la_pastille_une_fois_et_en_dernier(self):
        """En DERNIER : la dernière instruction du bloc de lecture de la
        route, après les paris, leur tri et la date du scan — rien de ce qui
        fait la page ne dépend de Wiz ni ne passe après lui."""
        route = _fonction("dashboard")
        appels = [n for n in ast.walk(route)
                  if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_poser_wiz"]
        assert len(appels) == 1
        lecture = next(n for n in route.body if isinstance(n, ast.Try))
        bloc = next(n for n in lecture.body if isinstance(n, ast.If)).body      # `if sb:`
        dernier = bloc[-1]
        assert isinstance(dernier, ast.Expr) and dernier.value is appels[0]

    def test_lapi_des_signaux_ne_porte_rien_de_wiz(self):
        source = ast.get_source_segment(INDEX_PY, _route("/api/signals"))
        assert source and "wiz" not in source.lower()

    def test_le_dashboard_ne_fait_que_lire_la_table(self):
        code = "\n".join(l for l in INDEX_PY.splitlines() if not l.lstrip().startswith("#"))
        acces = re.findall(r'table\("wiz_avis"\)\s*\.(\w+)', code)
        assert acces and set(acces) == {"select"}

    def test_laffichage_ne_charge_pas_le_reglement(self):
        """Une pastille ne doit pas faire importer le moteur (donc le
        règlement) à la fonction Vercel : `wiz_view` reste léger. Seule
        exception : `core.paim_engine`, pour `resolve_selection_side` (le
        camp d'un pari, règle du moteur) — déjà chargé par api/index.py via
        core/match_reel.py, sans règlement."""
        arbre = ast.parse((RACINE / "core/wiz_view.py").read_text(encoding="utf-8"))
        modules = {n.module for n in ast.walk(arbre) if isinstance(n, ast.ImportFrom)} | \
                  {a.name for n in ast.walk(arbre) if isinstance(n, ast.Import) for a in n.names}
        assert modules == {"__future__", "re", "core.perf_view", "core.paim_engine"}
        importes = {a.name for n in ast.walk(ast.parse(INDEX_PY)) if isinstance(n, ast.ImportFrom)
                    and n.module == "core" for a in n.names}
        assert "wiz_view" in importes and not importes & {"wiz_engine", "wiz_sources"}
        assert "wiz_engine" not in INDEX_PY and "wiz_sources" not in INDEX_PY and "run_wiz" not in INDEX_PY

    def test_les_colonnes_lues_existent_dans_la_migration(self):
        sql = (RACINE / "sql/migrate_v10_27_wiz_avis.sql").read_text(encoding="utf-8")
        declarees = set(re.findall(r"^\s{4}(\w+)\s+(?:bigint|text|timestamptz|numeric|integer|jsonb)",
                                   sql, re.MULTILINE))
        lues = {c.strip() for c in V.COLONNES_AVIS.split(",")}
        assert lues <= declarees and {"signal_id", "couleur", "arguments"} <= lues

    def test_le_dashboard_ne_demande_que_des_colonnes_publiques(self):
        """La clé publique lit `wiz_avis` PAR COLONNE (les faits bruts n'en
        sont pas) : un `select("*")` ou une colonne non accordée serait
        refusé par la base, et la page resterait vide sans rien dire."""
        sql = (RACINE / "sql/migrate_v10_27_wiz_avis.sql").read_text(encoding="utf-8")
        publiques = {c.strip() for c in re.search(
            r"GRANT SELECT \(([^)]*)\)\s+ON TABLE public\.wiz_avis TO anon", sql).group(1).split(",")}
        assert "faits" not in publiques
        demandees = {c.strip() for c in (V.COLONNES_AVIS + ", " + V.COLONNES_COMPTEUR).split(",")}
        for liste in re.findall(r'table\("wiz_avis"\)\s*\.select\("([^"]+)"\)', INDEX_PY):
            demandees |= {c.strip() for c in liste.split(",")}
        assert demandees <= publiques and "*" not in demandees
        # l'accueil (littéral), les paris de la page et son compteur (les deux listes de wiz_view) :
        assert INDEX_PY.count('table("wiz_avis")') == 3
        assert INDEX_PY.count('table("wiz_avis").select(_wiz_view.COLONNES_') == 2


# ── 3. la page /wiz ───────────────────────────────────────────────────────

class TestLeResultat:
    def test_lissue_vient_du_ledger_par_identifiant(self):
        avis = V.avec_resultat([_avis(1, "vert"), _avis(2, "rouge")],
                               [{"signal_id": 1, "outcome": "WIN"}, {"signal_id": 9, "outcome": "LOSS"}])
        assert [a["outcome"] for a in avis] == ["WIN", None]

    def test_une_issue_decisive_nest_pas_ecrasee(self):
        ledger = [{"signal_id": 1, "outcome": "LOSS"}, {"signal_id": 1, "outcome": "closed"}]
        assert V.avec_resultat([_avis(1, "vert")], ledger)[0]["outcome"] == "LOSS"
        assert V.avec_resultat([_avis(1, "vert")], list(reversed(ledger)))[0]["outcome"] == "LOSS"

    def test_les_avis_lus_ne_sont_pas_modifies(self):
        lu = [_avis(1, "vert")]
        V.avec_resultat(lu, [{"signal_id": 1, "outcome": "WIN"}])
        assert "outcome" not in lu[0]


class TestParCouleur:
    def _avis(self):
        return V.avec_resultat(
            [_avis(i, "vert") for i in range(1, 7)] + [_avis(7, "rouge"), _avis(8, None), _avis(9, "jaune")],
            [{"signal_id": i, "outcome": "WIN"} for i in range(1, 5)]
            + [{"signal_id": 5, "outcome": "LOSS"}, {"signal_id": 6, "outcome": "PUSH"},
               {"signal_id": 8, "outcome": "WIN"}])

    def test_une_ligne_par_couleur_dans_lordre(self):
        assert [c["couleur"] for c in V.par_couleur(self._avis(), 0.0)] == list(V.COULEURS)

    def test_jamais_un_taux_nu(self):
        """Règle dure n°7 : la réussite sort avec Wilson et le point mort."""
        vert = V.par_couleur(self._avis(), 0.0)[0]
        assert (vert["wins"], vert["losses"], vert["avis"]) == (4, 1, 6)
        assert vert["win_rate"] == 80.0
        assert 0 < vert["win_rate_lo"] < 80.0 < vert["win_rate_hi"] <= 100
        assert vert["p_breakeven"] == 50.0
        # 4-1 ne démontre rien : l'intervalle enjambe le point mort.
        assert not vert["above_breakeven"] and not vert["below_breakeven"]

    def test_le_point_mort_suit_la_taxe(self):
        assert V.par_couleur(self._avis(), 0.20)[0]["p_breakeven"] > 50.0

    def test_une_couleur_sans_pari_regle_na_pas_de_taux(self):
        rouge = V.par_couleur(self._avis(), 0.0)[2]
        assert rouge["avis"] == 1 and rouge["n"] == 0 and rouge["win_rate"] is None

    def test_un_pari_sans_couleur_nentre_dans_aucune_ligne(self):
        assert sum(c["avis"] for c in V.par_couleur(self._avis(), 0.0)) == 8
        assert sum(c["wins"] for c in V.par_couleur(self._avis(), 0.0)) == 4

    def test_la_page_passe_la_taxe_du_depot(self):
        assert "par_couleur(avis, _TAX_RATE)" in INDEX_PY[INDEX_PY.index("def _wiz_compteur"):
                                                           INDEX_PY.index('@app.route("/wiz")')]


class TestLesLignes:
    def test_le_coup_denvoi_le_plus_proche_dabord_et_un_plafond(self):
        """La page ne liste que l'à-venir (2026-12-08) : le plus proche
        d'abord, et le plafond garde les plus proches."""
        lignes = V.lignes([_avis(i, "jaune") for i in (3, 1, 2)], limite=2)
        assert [l["signal_id"] for l in lignes] == [1, 2]

    def test_du_meilleur_au_pire_toujours_decroissant(self):
        """Demande opérateur du 2026-12-04 : vert, jaune, rouge, sans avis en
        dernier ; dans une couleur le score le plus haut d'abord, puis le
        coup d'envoi le plus proche."""
        avis = [_avis(1, "rouge", score=-3), _avis(2, None), _avis(3, "jaune", score=0),
                _avis(4, "vert", score=2), _avis(5, "jaune", score=1), _avis(6, "vert", score=3),
                _avis(7, "jaune", score=0), _avis(8, "rouge", score=-2), _avis(9, "bleu", score=9)]
        assert [l["signal_id"] for l in V.lignes(avis)] == [6, 4, 5, 3, 7, 8, 1, 2, 9]

    def test_le_plafond_coupe_par_date_jamais_par_couleur(self):
        """Trier par couleur PUIS couper sortirait les rouges de la page dès
        que les verts et les jaunes la remplissent."""
        avis = [_avis(1, "rouge"), _avis(2, "jaune"), _avis(3, "vert"), _avis(4, "vert")]
        assert [l["signal_id"] for l in V.lignes(avis, limite=2)] == [2, 1]

    @pytest.mark.parametrize("score", [None, "texte"])
    def test_un_score_illisible_ne_casse_pas_le_tri(self, score):
        assert len(V.lignes([_avis(1, "jaune", score=score), _avis(2, "jaune", score=1)])) == 2

    def test_un_argument_garde_son_signe_et_son_libelle(self):
        ligne = V.lignes([_avis(1, "rouge")])[0]
        assert [(a["signe"], a["libelle"]) for a in ligne["arguments"]] == [
            ("−2", "Absents titulaires 4 · adverse 0"), ("", "Forme 1-1-3 · adverse 4-1-0")]
        pour = _avis(2, "vert", arguments=[{"sens": "pour", "poids": 1, "libelle": "Modèle 61 % · cote 49 %"}])
        assert V.lignes([pour])[0]["arguments"][0]["signe"] == "+1"

    @pytest.mark.parametrize("couleur", [None, "bleu"])
    def test_un_pari_sans_avis_na_pas_de_couleur(self, couleur):
        assert V.lignes([_avis(1, couleur)])[0]["couleur"] is None
        assert "wz-nul" in _gabarit("wiz")

    @pytest.mark.parametrize("mal_forme", [None, "texte", {"a": 1}, ["texte", 3]])
    def test_une_colonne_mal_formee_ne_casse_rien(self, mal_forme):
        avis = _avis(1, "jaune", arguments=mal_forme)
        assert V.lignes([avis])[0]["arguments"] == []
        assert V.titre_court(mal_forme) == ""


class TestLaPageExplique:
    """Demande opérateur du 2026-12-04, capture de /wiz à l'appui : « je ne
    comprends rien à ceci, texte explicatif avec toutes les infos, lisible ».
    Chaque information est dite en phrases, avec le nom des équipes."""
    KONYA = {"match": "Konyaspor vs Gaziantep FK", "selection_name": "Konyaspor", "market_key": "h2h"}

    def _dit(self, libelle, avis=None, **arg):
        return V.expliquer({"libelle": libelle, "sens": "neutre", "poids": 0, **arg}, avis or self.KONYA)

    def test_les_absents_sont_dits_avec_le_nom_des_equipes(self):
        e = self._dit("Absents titulaires 2 · adverse 0 (1 source)")
        assert e["titre"] == "Titulaires absents" and e["effet"] == "ne change pas la couleur"
        assert e["texte"].startswith("Konyaspor : 2 · Gaziantep FK : 0.") and "Une seule source" in e["texte"]
        contre = self._dit("Absents titulaires 6 · adverse 0", sens="contre", poids=2)
        assert contre["sens"] == "contre" and contre["effet"] == "compte contre le pari (−2)"
        assert "Confirmé par deux sources" in contre["texte"]

    def test_lequipe_jouee_est_nommee_meme_a_lexterieur(self):
        ext = {**self.KONYA, "selection_name": "Gaziantep FK"}
        assert self._dit("Absents titulaires 1 · adverse 3", ext)["texte"].startswith("Gaziantep FK : 1 · Konyaspor : 3.")
        handicap = {"match": "Bayern Munich vs SC Paderborn", "selection_name": "SC Paderborn +2.5",
                    "market_key": "spreads_away"}
        assert self._dit("Forme 0-3-2 · adverse 2-2-1", handicap)["texte"].startswith("SC Paderborn : 0 victoire")

    def test_un_nom_qui_nest_pas_sur_nest_jamais_devine(self):
        flou = {"match": "A Club vs B Club", "selection_name": "Arsenal", "market_key": "h2h"}
        assert self._dit("Absents titulaires 1 · adverse 3", flou)["texte"].startswith("Équipe jouée : 1 · Adversaire : 3.")
        assert self._dit("Absents titulaires 1 – 3", {"match": "illisible"})["texte"].startswith("Domicile : 1 · Extérieur : 3.")

    def test_un_total_dit_domicile_puis_exterieur(self):
        total = {**self.KONYA, "selection_name": "Under 2.5", "market_key": "totals_under"}
        e = self._dit("Absents titulaires 0 – 2", total)
        assert e["texte"].startswith("Konyaspor : 0 · Gaziantep FK : 2.") and "aucune équipe" in e["texte"]
        assert self._dit("Forme 4-1-0 / 2-2-1", total)["titre"] == "Forme · 5 derniers matchs"

    def test_le_modele_dit_les_deux_chiffres_et_leur_sens(self):
        e = self._dit("Modèle 37 % · cote 49 %", sens="contre", poids=1)
        assert "37 % de chances" in e["texte"] and "49 % du temps" in e["texte"]
        assert e["effet"] == "compte contre le pari (−1)" and "moins que la cote" in e["texte"]
        assert "trop petit" in self._dit("Modèle 67 % · cote 69 %")["texte"]

    def test_un_libelle_inconnu_est_rendu_tel_quel(self):
        e = self._dit("Chose nouvelle 3")
        assert e == {"titre": "", "texte": "Chose nouvelle 3", "sens": "", "traduit": False,
                     "effet": "ne change pas la couleur"}

    def test_chaque_libelle_du_moteur_est_traduit(self):
        """Le lien entre les deux fichiers : tout argument que le moteur sait
        écrire, sur un pari à camp comme sur un total, a sa phrase ici. Un
        nouveau libellé sans traduction fait échouer ce test."""
        from core import wiz_engine as W
        un = lambda i: {"nom": f"J{i}", "titulaire": True, "recoupe": True}      # noqa: E731
        vus = set()
        for recoupe in (True, False):
            faits = {"modele": {"source": "bsd", "p_dom": 0.40, "p_nul": 0.25, "p_ext": 0.35,
                                "buts_dom": 1.4, "buts_ext": 1.2, "confiance": 0.6},
                     "absents": {"recoupe": recoupe, "dom": [un(1), un(2)], "ext": []},
                     "forme": {"dom": "WDLLW", "ext": "LLDWW"}, "bilan": {"dom": "8-2-3", "ext": "10-1-2"},
                     "votes": {"n": 6741, "dom": 60.0, "nul": 20.0, "ext": 20.0}}
            for marche, choix in (("h2h", "Brentford"), ("h2h", "Manchester City"),
                                  ("spreads_away", "Manchester City -0.5"), ("totals_over", "Over 2.5")):
                sig = {"match": "Brentford vs Manchester City", "sport": "soccer", "market_key": marche,
                       "selection_name": choix, "xbet_odd": 2.0}
                for arg in W.arguments(W.vue_du_signal(sig), faits):
                    e = V.expliquer(arg, sig)
                    assert e["traduit"] and e["titre"] and e["texte"] != arg["libelle"], arg["libelle"]
                    vus.add(arg["famille"])
        assert vus == {"modele", "absents", "forme", "bilan", "votes"}

    def test_le_verdict_dit_la_couleur_ou_pourquoi_il_ny_en_a_pas(self):
        assert V.verdict({"couleur": "vert"}).startswith("Favorable")
        assert V.verdict({"couleur": "rouge"}).startswith("Défavorable")
        attend = {"couleur": None, "arguments": [{"libelle": "Absents titulaires 2 · adverse 0 (1 source)"}]}
        assert V.verdict(attend) == V.SANS_VERDICT_ABSENTS
        assert V.verdict({"couleur": None, "arguments": "mal formé"}) == V.SANS_VERDICT
        assert V.lignes([_avis(1, "jaune")])[0]["verdict"] == V.VERDICTS["jaune"]

    def test_aucun_jargon_dans_les_phrases(self):
        """Les mots du moteur ne sont pas ceux de l'opérateur."""
        textes = [*V.VERDICTS.values(), V.SANS_VERDICT, V.SANS_VERDICT_ABSENTS]
        for libelle in ("Modèle 37 % · cote 49 %", "Absents titulaires 2 · adverse 0 (1 source)",
                        "Absents titulaires 0 – 2", "Forme 2-0-3 · adverse 0-0-5",
                        "Saison 3-2-8 · adverse 2-2-9", "Votes 60 % (6 741)"):
            e = self._dit(libelle)
            textes += [e["titre"], e["texte"], e["effet"]]
        for texte in textes:
            for jargon in ("recoup", "poids", "score", "point mort", "Wilson", "Poisson", "edge", "écart z"):
                assert jargon not in texte, (jargon, texte)

    def test_la_page_ne_promet_pas_une_confirmation_avant_le_match(self):
        """Mesuré le 2026-12-04 (34 fiches) : hors grands championnats, la
        seconde source d'absents ne publie JAMAIS. La page l'avait promis
        « une heure avant le match » sur la foi d'une seule fiche."""
        for texte in (V.SANS_VERDICT_ABSENTS, V.SANS_VERDICT, *V.VERDICTS.values()):
            assert "avant le match" not in texte and "réessaie" not in texte, texte
        assert "grands championnats" in V.SANS_VERDICT_ABSENTS

    def test_le_gabarit_rend_le_verdict_et_les_phrases(self):
        html = _gabarit("wiz")
        for champ in ("p.verdict", "a.titre", "a.effet", "a.texte"):
            assert champ in html, champ

    def test_comment_lire_et_le_titre_par_couleur_sont_masques(self):
        """Demande opérateur du 2026-12-04 au soir, capture à l'appui :
        « masquer comment lire et par couleur ». Ne pas les remettre."""
        corps = re.sub(r"\{#.*?#\}", " ", _gabarit("wiz"), flags=re.DOTALL)
        for masque in ("COMMENT LIRE", "PAR COULEUR", "legende", "note_couleurs", "for note in"):
            assert masque not in corps, masque
        for retire in ("LEGENDE", "NOTES", "NOTE_COULEURS"):
            assert not hasattr(V, retire) and retire not in INDEX_PY, retire

    def test_le_detail_est_ferme_par_defaut(self):
        """Demande opérateur du 2026-12-13 : les informations Wiz restent
        fermées tant qu'on ne touche pas le pari. Le match, l'heure, le pari
        et le verdict restent visibles (dans le `summary`)."""
        g = _gabarit("wiz")
        assert '<details class="wz">' in g
        assert "<details class=\"wz\" open" not in g


class TestLeCompteurPermanent:
    """« Garder le tableau réussite / avis / G–P comme compteur permanent
    pour juger les résultats à terme » (opérateur, 2026-12-04). Permanent =
    TOUS les avis depuis le premier, jamais une fenêtre qui glisse."""

    class _Base:
        """Fausse base : `wiz_avis` rend `n` avis par pages, le ledger une
        issue par identifiant demandé. Journalise chaque requête."""
        def __init__(self, n, plafond=None):
            self.avis = [{"signal_id": i, "couleur": ("vert", "rouge", None)[i % 3], "cote_vue": 2.0}
                         for i in range(1, n + 1)]
            self.requetes = []
            self.plafond = plafond

        def table(self, nom):
            base = self

            class _Q:
                def __init__(self):
                    self.ops = {"table": nom}

                def select(self, colonnes):
                    self.ops["select"] = colonnes
                    return self

                def order(self, *a, **k):
                    self.ops.setdefault("order", []).append((a, k))
                    return self

                def range(self, debut, fin):
                    self.ops["range"] = (debut, fin)
                    return self

                def limit(self, n):
                    self.ops["limit"] = n
                    return self

                def in_(self, colonne, valeurs):
                    self.ops["in"] = list(valeurs)
                    return self

                def execute(self):
                    base.requetes.append(self.ops)
                    if nom == "wiz_avis" and "range" in self.ops:
                        debut, fin = self.ops["range"]
                        data = base.avis[debut:fin + 1]
                    elif nom == "wiz_avis":
                        data = []
                    else:
                        data = [{"signal_id": i, "outcome": "WIN" if i % 2 else "LOSS"} for i in self.ops["in"]]
                    return type("R", (), {"data": data})()
            return _Q()

    def test_tous_les_avis_sont_comptes_page_apres_page(self):
        base = self._Base(2300)
        couleurs, etudies = dash._wiz_compteur(base)
        assert etudies == 2300
        assert {c["couleur"]: c["avis"] for c in couleurs} == {"vert": 766, "jaune": 0, "rouge": 767}
        pages = [r["range"] for r in base.requetes if r["table"] == "wiz_avis"]
        assert pages == [(0, 999), (1000, 1999), (2000, 2999)]
        assert all(r["select"] == V.COLONNES_COMPTEUR for r in base.requetes if r["table"] == "wiz_avis")

    def test_seuls_les_avis_colores_demandent_leur_issue(self):
        base = self._Base(30)
        couleurs, _n = dash._wiz_compteur(base)
        demandes = [i for r in base.requetes if r["table"] == "ai_learning_ledger" for i in r["in"]]
        assert sorted(demandes) == [a["signal_id"] for a in base.avis if a["couleur"]]
        vert = next(c for c in couleurs if c["couleur"] == "vert")
        assert vert["wins"] + vert["losses"] == vert["avis"] == 10

    def test_le_plafond_atteint_se_dit(self, monkeypatch, caplog):
        monkeypatch.setattr(dash, "_WIZ_PAGES_MAX", 2)
        with caplog.at_level("ERROR"):
            _c, etudies = dash._wiz_compteur(self._Base(2500))
        assert etudies == 2000 and "TRONQUÉ" in caplog.text

    def test_les_colonnes_du_compteur_sont_publiques_et_legeres(self):
        compteur = {c.strip() for c in V.COLONNES_COMPTEUR.split(",")}
        assert compteur < {c.strip() for c in V.COLONNES_AVIS.split(",")}
        assert "arguments" not in compteur and "faits" not in compteur

    def test_le_tableau_est_toujours_affiche_sans_titre(self):
        """Hors du bloc des paris : il reste là même si la liste est vide."""
        html = _gabarit("wiz")
        assert html.index("{% if couleurs %}") < html.index("for c in couleurs") < html.index("{% if paris %}")

    def test_une_panne_du_compteur_ne_vide_pas_les_paris(self):
        route = INDEX_PY[INDEX_PY.index('@app.route("/wiz")'):INDEX_PY.index('@app.route("/system")')]
        assert route.count("try:") == 2 and "_wiz_compteur(sb)" in route
        assert "_wiz_a_venir(sb," in route


class TestLesParisPassesSortentDeLaListe:
    """« Pronostics wiz, effacer ceux qui sont déjà passés » (opérateur,
    2026-12-08). La page listait les 100 avis les plus récents, matchs joués
    compris. Effacer = sortir de la LISTE : rien n'est supprimé en base
    (règle n°9), et le compteur permanent garde tous les avis."""
    MAINTENANT = datetime(2026, 12, 8, 13, 0, tzinfo=timezone.utc)

    class _Base:
        """Fausse base qui IGNORE le filtre de la requête : elle rend tout,
        pour prouver que la règle partagée tranche même si le filtre côté
        base ne faisait rien."""
        def __init__(self, avis):
            self.avis, self.ops = avis, {}

        def table(self, nom):
            self.ops["table"] = nom
            return self

        def select(self, colonnes):
            self.ops["select"] = colonnes
            return self

        def gt(self, colonne, valeur):
            self.ops["gt"] = (colonne, valeur)
            return self

        def order(self, colonne, **k):
            self.ops["order"] = (colonne, k)
            return self

        def limit(self, n):
            self.ops["limit"] = n
            return self

        def execute(self):
            return type("R", (), {"data": self.avis})()

    def _lus(self, heures):
        avis = [dict(_avis(i, "jaune"), match_time=h) for i, h in enumerate(heures, 1)]
        base = self._Base(avis)
        return [a["signal_id"] for a in dash._wiz_a_venir(base, self.MAINTENANT)], base

    def test_un_match_commence_ou_joue_sort_de_la_liste(self):
        ids, _ = self._lus(["2026-12-07T19:45:00+00:00",     # joué hier
                            "2026-12-08T11:30:00+00:00",     # en cours ou fini
                            "2026-12-08T13:00:00+00:00",     # coup d'envoi à l'instant
                            "2026-12-08 16:15:00+00",        # à venir, format de la base
                            "2026-12-08T20:00:00+00:00"])    # à venir
        assert ids == [4, 5]

    def test_la_regle_est_celle_de_laccueil(self):
        """Une seule définition de « encore jouable » (règle n°6)."""
        appels = {n.func.id for n in ast.walk(_fonction("_wiz_a_venir"))
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        assert "_is_playable" in appels

    def test_la_requete_ne_demande_que_les_matchs_a_venir(self):
        _, base = self._lus([])
        assert base.ops["table"] == "wiz_avis" and base.ops["select"] == V.COLONNES_AVIS
        assert base.ops["gt"] == ("match_time", "2026-12-08T13:00:00Z")
        assert base.ops["order"] == ("match_time", {}) and base.ops["limit"] == V.LIGNES_MAX

    def test_la_liste_ne_lit_plus_le_ledger_et_na_plus_dissue(self):
        """Un pari à venir n'a pas de résultat : la colonne « Issue » et sa
        lecture du ledger sont parties avec les paris passés."""
        route = INDEX_PY[INDEX_PY.index('@app.route("/wiz")'):INDEX_PY.index('@app.route("/system")')]
        assert "_wiz_resultats" not in route and "avec_resultat" not in route
        corps = re.sub(r"\{#.*?#\}", " ", _gabarit("wiz"), flags=re.DOTALL)
        assert "outcome" not in corps and "Issue" not in corps and "oc-win" not in corps
        assert "outcome" not in V.lignes([_avis(1, "vert", outcome="WIN")])[0]

    def test_rien_nest_supprime_et_le_compteur_compte_tout(self):
        """Le compteur ne passe PAS par le filtre : il lit tous les avis."""
        source = ast.unparse(_fonction("_wiz_compteur"))
        assert "_is_playable" not in source and ".gt(" not in source
        assert ".delete(" not in ast.unparse(_fonction("_wiz_a_venir"))


class TestLaPage:
    def test_la_route_existe_et_nest_jamais_mise_en_cache(self):
        assert _route("/wiz").name == "wiz"
        assert dash._politique_de_cache("/wiz")["Cache-Control"] == "no-cache, no-store, must-revalidate"

    @pytest.mark.parametrize("nom", GABARITS)
    def test_les_deux_menus_portent_les_quatre_entrees_dans_lordre(self, nom):
        """Le menu du bas a déjà dérivé du menu du haut (AUDIT.md §3.3) : les
        deux sont lus, sur chaque gabarit."""
        html = _gabarit(nom)
        haut = re.search(r'<div class="nav-pages">(.*?)</div>', html, re.DOTALL).group(1)
        bas = re.search(r'<nav class="bnav">(.*?)</nav>', html, re.DOTALL).group(1)
        assert re.findall(r'href="([^"]+)"', haut) == MENU
        assert re.findall(r'href="([^"]+)"', bas) == MENU

    def test_la_page_wiz_sallume_dans_son_menu(self):
        html = _gabarit("wiz")
        assert '<a href="/wiz" class="on">WIZ</a>' in html
        assert '<a href="/wiz" class="on" aria-label="Wiz">' in html

    def test_la_reussite_est_rendue_avec_wilson_et_le_point_mort(self):
        html = _gabarit("wiz")
        for champ in ("c.win_rate_lo", "c.win_rate_hi", "c.p_breakeven", "c.above_breakeven"):
            assert champ in html, champ

    def test_le_gabarit_necrit_aucune_phrase_lui_meme(self):
        """Depuis le 2026-12-04 la page /wiz EXPLIQUE (demande opérateur),
        mais chaque phrase vient de core/wiz_view.py, où elle est testée : le
        gabarit ne porte que des libellés de quatre mots au plus."""
        html = _gabarit("wiz")
        corps = html[html.index("<body>"):]
        corps = re.sub(r"\{#.*?#\}|<script>.*?</script>|<svg.*?</svg>", " ", corps, flags=re.DOTALL)
        corps = re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " § ", corps, flags=re.DOTALL)
        corps = re.sub(r"&\w+;|&#\d+;", " ", corps)
        for morceau in re.split(r"<[^>]+>|§", corps):
            mots = re.findall(r"[A-Za-zÀ-ÿ]{2,}", morceau)
            assert len(mots) <= 4, f"texte trop long sur /wiz : {morceau.strip()!r}"

    def test_aucun_jugement_du_pipeline_sur_la_page(self):
        """L'avis est indépendant : la page ne montre ni l'avantage calculé
        par le pipeline ni sa probabilité de référence."""
        html = _gabarit("wiz")
        for interdit in ("edge_pct", "sharp_prob", "kelly", "consensus"):
            assert interdit not in html, interdit

    def test_la_version_est_injectee(self):
        assert "v{{ version }}" in _gabarit("wiz")
        assert not re.search(r"v\d+\.\d+", _gabarit("wiz")[_gabarit("wiz").index("<body>"):])

    def test_le_smoke_test_et_la_skill_connaissent_la_route(self):
        hook = (RACINE / ".claude/hooks/dashboard_smoketest.sh").read_text(encoding="utf-8")
        skill = (RACINE / ".claude/skills/predator-dashboard-check/SKILL.md").read_text(encoding="utf-8")
        assert re.search(r"for p in [^;]*/wiz", hook) and re.search(r"for p in [^;]*/wiz", skill)
