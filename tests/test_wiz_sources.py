"""
tests/test_wiz_sources.py — les faits de Wiz (core/wiz_sources.py).

Gardés ici :
  - Wiz ne prend JAMAIS une requête au règlement : compartiments `wiz_*`
    seuls, et aucune des lectures du règlement n'est importée ;
  - le match exige les DEUX camps, dans l'ordre, candidat unique ;
  - une source muette est coupée pour le run, et n'empêche pas les autres ;
  - un absent se lit comme mesuré le 2026-12-04 (formes réelles des réponses
    365scores et LiveScore) et ne se recoupe que par son nom de famille ;
  - BSD, source nouvelle (règle 13) : budget, critère de retrait daté, clé en
    base et jamais dans la CI, et sans clé pas UNE requête.
Tests purs : la porte HTTP est remplacée, aucun réseau.
"""
import ast
import pathlib

import pytest

from core import constants as C
from core import wiz_sources as S

RACINE = pathlib.Path(__file__).resolve().parent.parent
SOURCE = (RACINE / "core/wiz_sources.py").read_text(encoding="utf-8")
HEURE = "2026-12-05T20:00:00+00:00"
JOUR = "20261205"


# ── réponses de source, à la forme mesurée ────────────────────────────────

def _espn(dom="Brentford", ext="Manchester City", date="2026-12-05T20:00Z", ident="401"):
    camp = lambda nom, cote, forme, bilan: {                                     # noqa: E731
        "homeAway": cote, "form": forme, "records": [{"summary": bilan}],
        "team": {"displayName": nom, "shortDisplayName": nom, "name": nom, "location": nom}}
    return {"id": ident, "date": date, "competitions": [{
        "id": ident, "date": date,
        "competitors": [camp(dom, "home", "DWWLW", "5-6-2"), camp(ext, "away", "WDDDL", "8-2-3")]}]}


def _membre(ident, statut=3, apparitions="10/11", significatif=None, motif="Ankle injury"):
    stats = [{"type": 5, "text": f"Appearances ({apparitions})"}] if apparitions else []
    if significatif:
        stats.append({"type": 0, "text": significatif, "isSignificant": True})
    return {"id": ident, "status": statut, "seasonStats": stats, "injury": {"reason": motif}}


def _fiche(dom_membres, ext_membres, noms, votes=(69, 18, 13, 4725)):
    return {"game": {
        "members": [{"id": i, "name": n} for i, n in noms.items()],
        "homeCompetitor": {"name": "Brentford", "lineups": {"members": dom_membres}},
        "awayCompetitor": {"name": "Manchester City", "lineups": {"members": ext_membres}},
        "promotedPredictions": {"predictions": [
            {"type": 1, "totalVotes": votes[3], "options": [
                {"num": i + 1, "vote": {"percentage": votes[i]}} for i in range(3)]},
            {"type": 3, "totalVotes": 12, "options": [{"num": 1, "vote": {"percentage": 20}}]}]}}}


def _liste_365(dom="Brentford", ext="Manchester City", ident=4750, heure="2026-12-05T20:00:00+00:00"):
    return {"games": [{"id": ident, "startTime": heure,
                       "homeCompetitor": {"name": dom, "shortName": dom},
                       "awayCompetitor": {"name": ext, "shortName": "Man City", "longName": ext}}]}


def _liste_ls(dom="Brentford", ext="Manchester City", ident="1810"):
    return {"Stages": [{"Events": [{"Eid": ident, "T1": [{"Nm": dom}], "T2": [{"Nm": ext}]}]}]}


def _compo_ls(dom, ext):
    joueurs = lambda noms: [{"Fn": n.split(" ")[0], "Ln": " ".join(n.split(" ")[1:])} for n in noms]   # noqa: E731
    return {"Eid": "1810", "Lu": [{"Tnb": 1, "IS": joueurs(dom)}, {"Tnb": 2, "IS": joueurs(ext)}]}


class _Porte:
    """Remplace `_get_json` : rend la réponse dont l'URL contient le motif,
    note chaque appel (url, compartiment, budget, voie)."""

    def __init__(self, reponses):
        self.reponses, self.appels = reponses, []

    def __call__(self, url, compartiment, budget, voie=None):
        self.appels.append((url, compartiment, budget, voie))
        for motif, reponse in self.reponses.items():
            if motif in url:
                return reponse
        return None


@pytest.fixture
def porte(monkeypatch):
    def poser(reponses, cle_bsd=""):
        p = _Porte(reponses)
        monkeypatch.setattr(S, "_get_json", p)
        monkeypatch.setattr(S, "_bsd_cle", lambda: cle_bsd)
        S.reset()
        return p
    yield poser
    S.reset()


COMPLET = {
    "espn.com": {"events": [_espn()]},
    "allscores": _liste_365(),
    "web/game/": _fiche(
        [_membre(1), _membre(2, significatif="1st goalkeeper", apparitions="3/11"),
         _membre(3, apparitions="2/11"), _membre(4, statut=5), _membre(5, statut=1)],
        [_membre(6)],
        {1: "Aaron Hickey", 2: "Mark Flekken", 3: "Rico Henry", 4: "Douteux Dupont", 5: "Titulaire Present",
         6: "Rayan Ait Nouri"}),
    f"/soccer/{JOUR}/0": _liste_ls(),
    "lineups/soccer/1810": _compo_ls(["Aaron Hickey", "Mark Flekken", "Rico Henry"], []),
}


class TestLesBudgetsSontCeuxDeWiz:
    def test_chaque_requete_part_sur_un_compartiment_wiz(self, porte):
        p = porte(COMPLET)
        S.faits_du_match("soccer", "Brentford", "Manchester City", HEURE)
        assert len(p.appels) == 5
        for _url, compartiment, budget, _voie in p.appels:
            assert compartiment.startswith("wiz_") and budget == C.WIZ_BUDGETS[compartiment]
        assert {c for _, c, _, _ in p.appels} == {"wiz_espn", "wiz_s365", "wiz_livescore"}

    def test_wiz_nest_jamais_le_premier_client_dun_site_du_reglement(self):
        """Des compteurs séparés n'isolent pas un bannissement : le site voit
        la SOMME. Le budget de Wiz ne dépasse pas celui du règlement sur le
        même site (relecture du 2026-12-04)."""
        from core import score_sources as ss
        assert C.WIZ_BUDGETS["wiz_s365"] <= ss.SCORES365_DAILY_BUDGET
        assert C.WIZ_BUDGETS["wiz_livescore"] <= ss.LIVESCORE_DAILY_BUDGET

    def test_tous_les_budgets_declares_sont_des_compartiments_wiz(self):
        assert C.WIZ_BUDGETS and all(k.startswith("wiz_") and 0 < v <= 500 for k, v in C.WIZ_BUDGETS.items())

    def test_seules_des_briques_pures_du_reglement_sont_importees(self):
        """Les lectures du règlement comptent sur SES compartiments
        (`espn_results`, `livescore_results`, `scores365_results`) : en
        importer une, c'est lui prendre des requêtes."""
        arbre = ast.parse(SOURCE)
        importes = {a.name for n in ast.walk(arbre)
                    if isinstance(n, ast.ImportFrom) and n.module == "core.score_sources" for a in n.names}
        assert importes == {"ESPN_BASE", "_LS_URL", "_S365_URL", "_apparie", "_espn_paire", "_fold",
                            "_get_json", "_jours"}
        attributs = {n.attr for n in ast.walk(arbre) if isinstance(n, ast.Attribute)}
        noms = {n.id for n in ast.walk(arbre) if isinstance(n, ast.Name)}
        for interdit in ("_espn_jour", "_espn_events", "fixtures_espn", "_livescore_du_jour",
                         "livescore_connait", "_s365_du_jour", "fetch_score", "result_from_espn",
                         "result_from_livescore", "result_from_365scores"):
            assert interdit not in attributs | noms, interdit

    def test_une_seule_porte_plus_celle_de_bsd(self):
        arbre = ast.parse(SOURCE)
        appelants = {f.name for f in ast.walk(arbre) if isinstance(f, ast.FunctionDef)
                     for n in ast.walk(f)
                     if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_get_json"}
        assert appelants == {"_lire"}
        ouvreurs = {f.name for f in ast.walk(arbre) if isinstance(f, ast.FunctionDef)
                    for n in ast.walk(f)
                    if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "urlopen"}
        assert ouvreurs == {"_bsd_lire"}

    def test_jamais_de_plage_de_dates_chez_espn(self, porte):
        """Règle dure n°15 : un jour par requête."""
        p = porte({})
        S.forme_espn("Brentford", "Manchester City", HEURE, ["2026-12-05", "2026-12-06"])
        (url, *_), = p.appels
        assert f"dates={JOUR}&" in url and "-" not in url.split("dates=")[1].split("&")[0]


class TestLeMatch:
    def test_les_faits_dun_match_trouve_partout(self, porte):
        porte(COMPLET)
        faits, etats = S.faits_du_match("soccer", "Brentford", "Manchester City", HEURE)
        assert etats == {"espn": "lu", "365scores": "lu", "livescore": "lu", "bsd": "sans_cle"}
        assert faits["forme"] == {"dom": "DWWLW", "ext": "WDDDL", "source": "espn"}
        assert faits["bilan"] == {"dom": "5-6-2", "ext": "8-2-3", "source": "espn"}
        assert faits["votes"] == {"dom": 69, "nul": 18, "ext": 13, "n": 4725, "source": "365scores"}
        dom = {a["nom"]: (a["titulaire"], a["recoupe"]) for a in faits["absents"]["dom"]}
        assert dom == {"Aaron Hickey": (True, True),       # a joué 10 matchs sur 11
                       "Mark Flekken": (True, True),       # « 1st goalkeeper »
                       "Rico Henry": (False, True)}        # 2 sur 11 : remplaçant
        assert faits["absents"]["ext"] == [{"nom": "Rayan Ait Nouri", "titulaire": True,
                                            "motif": "Ankle injury", "recoupe": False}]
        assert faits["absents"]["recoupe"] is True and "modele" not in faits

    def test_un_sport_hors_perimetre_ne_coute_rien(self, porte):
        p = porte(COMPLET)
        assert S.faits_du_match("tennis", "A Joueur", "B Joueur", HEURE) == ({}, {})
        assert p.appels == []

    def test_les_deux_camps_dans_lordre(self, porte):
        porte({"espn.com": {"events": [_espn("Manchester City", "Brentford")]}})
        assert S.forme_espn("Brentford", "Manchester City", HEURE, ["2026-12-05"]) == ("introuvable", {})
        porte({"espn.com": {"events": [_espn("Brentford", "Arsenal")]}})
        assert S.forme_espn("Brentford", "Manchester City", HEURE, ["2026-12-05"])[0] == "introuvable"

    def test_deux_candidats_on_ne_devine_pas(self, porte):
        porte({"espn.com": {"events": [_espn(ident="1"), _espn(ident="2")]}})
        assert S.forme_espn("Brentford", "Manchester City", HEURE, ["2026-12-05"]) == ("introuvable", {})

    def test_un_match_date_loin_du_pari_nest_pas_le_bon(self, porte):
        porte({"espn.com": {"events": [_espn(date="2026-12-06T20:00Z")]}})
        assert S.forme_espn("Brentford", "Manchester City", HEURE, ["2026-12-05"])[0] == "introuvable"

    def test_les_jours_voisins_ne_sont_lus_que_si_le_match_manque(self, porte):
        p = porte({"dates=20261205": {"events": []}, "dates=20261206": {"events": [_espn()]}})
        etat, faits = S.forme_espn("Brentford", "Manchester City", HEURE,
                                   ["2026-12-05", "2026-12-06", "2026-12-04"])
        assert etat == "lu" and "forme" in faits and len(p.appels) == 2      # le 04 n'est pas lu
        S.forme_espn("Brentford", "Manchester City", HEURE, ["2026-12-05", "2026-12-06"])
        assert len(p.appels) == 2                                            # listes en cache pour le run

    def test_un_libelle_vide_napparie_rien(self):
        assert not S._nomme("Brentford", ["", None])
        assert S._nomme("Brentford", [None, "Brentford"])


class TestLaRetenue:
    def test_une_source_muette_est_coupee_pour_le_run(self, porte):
        p = porte({})                                    # tout rend None
        assert S.forme_espn("Brentford", "Manchester City", HEURE, ["2026-12-05", "2026-12-06"]) == ("muette", {})
        S.forme_espn("Arsenal", "Chelsea", HEURE, ["2026-12-05"])
        assert len(p.appels) == 1 and S.coupees() == {"espn"}

    def test_une_source_muette_nempeche_pas_les_autres(self, porte):
        sans_espn = {k: v for k, v in COMPLET.items() if k != "espn.com"}
        porte(sans_espn)
        faits, etats = S.faits_du_match("soccer", "Brentford", "Manchester City", HEURE)
        assert etats["espn"] == "muette" and etats["365scores"] == "lu" and etats["livescore"] == "lu"
        assert "forme" not in faits and faits["absents"]["recoupe"] is True

    def test_sans_la_seconde_liste_rien_nest_recoupe(self, porte):
        porte({k: v for k, v in COMPLET.items() if "lineups" not in k})
        faits, etats = S.faits_du_match("soccer", "Brentford", "Manchester City", HEURE)
        assert etats["livescore"] == "muette" and faits["absents"]["recoupe"] is False
        assert not any(a["recoupe"] for a in faits["absents"]["dom"])

    def test_une_panne_inattendue_garde_les_faits_deja_lus(self, porte, monkeypatch):
        porte(COMPLET)
        monkeypatch.setattr(S, "fiche_365", lambda *a: (_ for _ in ()).throw(RuntimeError("forme inconnue")))
        faits, etats = S.faits_du_match("soccer", "Brentford", "Manchester City", HEURE)
        assert etats == {"espn": "lu"} and "forme" in faits


class TestLesAbsents:
    def test_titulaire_habituel(self):
        assert S.titulaire_365(_membre(1, apparitions="6/11"))
        assert not S.titulaire_365(_membre(1, apparitions="5/11"))
        assert S.titulaire_365(_membre(1, apparitions="1/11", significatif="Assists Leader (8)"))
        assert not S.titulaire_365(_membre(1, apparitions=None))
        assert not S.titulaire_365({"seasonStats": [{"type": 5, "text": "Appearances (0/0)"}]})

    def test_une_fiche_sans_composition_nest_pas_zero_absent(self):
        fiche = _fiche([_membre(1)], [], {1: "Aaron Hickey"})["game"]
        assert S.absents_365(fiche) is None
        del fiche["homeCompetitor"]["lineups"]
        assert S.absents_365(fiche) is None

    def test_les_douteux_ne_sont_pas_des_absents(self):
        fiche = _fiche([_membre(4, statut=5), _membre(5, statut=1)], [_membre(6)], {6: "Rayan Ait Nouri"})["game"]
        assert S.absents_365(fiche)["dom"] == []

    @pytest.mark.parametrize("a, b, attendu", [
        ("Harry Kane", "Kane", True),
        ("Oliver Batista Meier", "O. Meier", True),
        ("Josip Stanišić", "Stanisic", True),
        ("Harry Kane", "Harry Maguire", False),
        ("Kim Min-jae", "Lee Kang-in", False),
        ("Kim Min-jae", "Min-jae Kim", True),
        ("Vinicius Junior", "Vinicius", True),
        # Relecture du 2026-12-04 : le nom de famille seul confondait deux joueurs.
        ("Bernardo Silva", "Thiago Silva", False),
        ("Pedro Neto", "João Pedro", False),
        ("Bernardo Silva", "B. Silva", True),
        # Double nom espagnol, vu sur Alavés–Espanyol le 2026-12-04.
        ("Álex Calatrava", "Álex Calatrava Torrado", True),
        ("Facundo Garcés", "Facundo Garces", True),
        ("João Pedro", "João Félix", False),
        ("", "Kane", False),
    ])
    def test_meme_joueur(self, a, b, attendu):
        assert S.meme_joueur(a, b) is attendu

    def test_le_recoupement_est_par_camp(self):
        absents = {"dom": [{"nom": "Harry Kane", "titulaire": True}], "ext": []}
        assert S.recouper(absents, {"dom": [], "ext": ["Harry Kane"]})["dom"][0]["recoupe"] is False
        assert S.recouper(absents, {"dom": ["Harry Kane"], "ext": []})["dom"][0]["recoupe"] is True
        assert S.recouper(absents, None) == {"recoupe": False, "ext": [],
                                             "dom": [{"nom": "Harry Kane", "titulaire": True, "recoupe": False}]}

    def test_une_composition_livescore_incomplete_ne_recoupe_rien(self):
        assert S.absents_livescore({"Lu": [{"Tnb": 1, "IS": []}]}) is None
        assert S.absents_livescore(_compo_ls(["Harry Kane"], [])) == {"dom": ["Harry Kane"], "ext": []}

    def test_un_bloc_dabsents_manquant_nest_pas_zero_absent(self):
        """Mesuré le 2026-12-04 (Galatasaray–Rizespor) : composition pas
        encore publiée, les deux camps sans `IS`. Lue comme « zéro absent »,
        elle recoupait du vide et figeait un jaune."""
        pas_publiee = {"Lu": [{"Tnb": 1, "Ps": [{}]}, {"Tnb": 2, "Ps": [{}]}]}
        un_camp = {"Lu": [{"Tnb": 1, "IS": [{"Fn": "Harry", "Ln": "Kane"}], "Ps": []}, {"Tnb": 2, "Ps": []}]}
        assert S.absents_livescore(pas_publiee) is None
        assert S.absents_livescore(un_camp) == {"dom": ["Harry Kane"], "ext": None}      # « pas dit », pas zéro
        assert S.absents_livescore({"Lu": [{"Tnb": 1, "IS": []}, {"Tnb": 2, "IS": []}]}) == {"dom": [], "ext": []}

    def test_un_camp_sans_bloc_ne_bloque_que_si_365scores_y_signale_quelquun(self):
        """Mesuré le 2026-12-04 (Telstar–Groningen, Eredivisie) : LiveScore
        omet le bloc du camp sans absent. Si 365scores n'y signale personne,
        il n'y a rien à confirmer — le match est confirmé. S'il y signale
        quelqu'un, rien ne l'est. Sans aucun bloc (Süper Lig) : rien."""
        kane = {"nom": "Harry Kane", "titulaire": True}
        personne_a_dom = {"dom": [], "ext": [kane]}
        assert S.recouper(personne_a_dom, {"dom": None, "ext": ["Harry Kane"]}) == {
            "recoupe": True, "dom": [], "ext": [{**kane, "recoupe": True}]}
        quelquun_a_dom = {"dom": [kane], "ext": []}
        sortie = S.recouper(quelquun_a_dom, {"dom": None, "ext": ["Autre Joueur"]})
        assert sortie["recoupe"] is False and sortie["dom"][0]["recoupe"] is False
        assert S.recouper(personne_a_dom, {"dom": None, "ext": None})["recoupe"] is False
        assert S.recouper({"dom": [], "ext": []}, None)["recoupe"] is False

    @pytest.mark.parametrize("fiche, etat", [
        ({"Lu": [{"Tnb": 1, "Ps": [{}]}, {"Tnb": 2, "Ps": [{}]}]}, "pas_publie"),
        ({"Lu": [{"Tnb": 1, "IS": []}, {"Tnb": 2, "IS": []}]}, "lu"),
        (None, "muette"),
    ])
    def test_un_match_trouve_sans_absents_publies_nest_pas_introuvable(self, monkeypatch, fiche, etat):
        """Premier run de production (2026-12-04) : Galatasaray, Konyaspor et
        Amed, que le règlement trouve chez LiveScore, sortaient « introuvable »
        — même mot qu'un match absent du site. Trouvé sans bloc d'absents =
        « pas_publie » : il suffit d'attendre la composition."""
        monkeypatch.setattr(S, "_chercher", lambda *a, **k: (S.LU, "1234"))
        monkeypatch.setattr(S, "_lire", lambda *a, **k: fiche)
        assert S.composition_livescore("Galatasaray", "Rizespor", ["2026-12-04"])[0] == etat
        monkeypatch.setattr(S, "_chercher", lambda *a, **k: (S.INTROUVABLE, None))
        assert S.composition_livescore("Galatasaray", "Rizespor", ["2026-12-04"]) == (S.INTROUVABLE, None)

    def test_passe_lecheance_plus_rien_ne_part(self, porte):
        p = porte(COMPLET)
        S.reset(budget_s=0)
        assert S.hors_delai() and S._lire("espn", "https://exemple.invalid/x", "espn") is None
        assert S._bsd_lire("https://exemple.invalid/x", "cle") is None
        faits, etats = S.faits_du_match("soccer", "Brentford", "Manchester City", HEURE)
        assert faits == {} and S.coupees() == set() and p.appels == []
        S.reset()
        assert not S.hors_delai()


class TestBSD:
    """Règle 13 : une source n'entre qu'avec budget chiffré, critère de
    retrait daté et test gardien, dans le même commit."""
    PRONOSTIC = {"id": 9, "event": {"id": 77, "home_team": "Brentford", "away_team": {"name": "Manchester City"}},
                 "markets": {"match_result": {"prob_home": 28.0, "prob_draw": 24.0, "prob_away": 48.0},
                             "expected_goals": {"home": 1.1, "away": 1.7},
                             "over_under": {"prob_over_25": 57.0}},
                 "model": {"confidence": 0.62, "version": "v1"}}

    def test_le_budget_et_le_critere_de_retrait_sont_ecrits(self):
        assert 0 < C.WIZ_BUDGETS["wiz_bsd"] <= 100
        constantes = (RACINE / "core/constants.py").read_text(encoding="utf-8")
        bloc = constantes[constantes.index("Bzzoiro Sports Data"):constantes.index('"wiz_bsd"')]
        assert "CRITÈRE DE RETRAIT" in bloc and "REVUE le 2027-03-01" in bloc and "règle 13" in bloc
        audit = (RACINE / "AUDIT.md").read_text(encoding="utf-8")
        assert "Bzzoiro" in audit and "wiz_bsd" in audit

    def test_la_cle_vit_en_base_jamais_dans_la_ci(self):
        for fichier in (RACINE / ".github").rglob("*.yml"):
            assert S.BSD_SECRET not in fichier.read_text(encoding="utf-8"), fichier
        from scripts import ci_env
        assert all(S.BSD_SECRET not in spec["passthrough"] for spec in ci_env.POOLS.values())

    def test_sans_cle_pas_une_requete(self, porte, monkeypatch):
        p = porte({})
        monkeypatch.setattr(S, "_bsd_lire", lambda *a: pytest.fail("requête BSD sans clé"))
        assert S.pronostic_bsd("Brentford", "Manchester City", ["2026-12-05"]) == ("sans_cle", None)
        assert p.appels == [] and "bsd" not in S.coupees()

    def test_un_pronostic_devient_le_fait_modele(self, porte, monkeypatch):
        porte({}, cle_bsd="cle-de-test")
        vus = []
        monkeypatch.setattr(S, "_bsd_lire", lambda url, cle: vus.append((url, cle)) or {"results": [self.PRONOSTIC]})
        etat, modele = S.pronostic_bsd("Brentford", "Manchester City", ["2026-12-05"])
        assert etat == "lu" and modele == {
            "source": "bsd", "p_dom": 0.28, "p_nul": 0.24, "p_ext": 0.48,
            "buts_dom": 1.1, "buts_ext": 1.7, "plus_2_5": 0.57, "confiance": 0.62}
        (url, cle), = vus
        assert url.startswith(f"{S.BSD_BASE}/predictions/?") and "date_from=2026-12-05" in url
        assert cle == "cle-de-test"

    def test_la_forme_reelle_de_bsd_est_lue(self):
        """Premier appel réel, 2026-12-04 : tous les nombres arrivent en
        CHAÎNES, les équipes sont des libellés nus."""
        reel = {"id": "9380", "event": {"id": "656561", "event_date": "2026-12-04T03:00:00Z",
                                        "home_team": "CF Monterrey", "away_team": "CD Guadalajara"},
                "markets": {"match_result": {"prob_home": "35.9", "prob_draw": "29.1", "prob_away": "35.1"},
                            "expected_goals": {"home": "1.44", "away": "1.35"},
                            "over_under": {"prob_over_15": "70.6", "prob_over_25": "45.4"}},
                "model": {"confidence": "0.3588", "version": "dc-blend-v1"}}
        modele = S.modele_bsd(reel)
        assert modele == pytest.approx({"source": "bsd", "p_dom": 0.359, "p_nul": 0.291, "p_ext": 0.351,
                                        "buts_dom": 1.44, "buts_ext": 1.35, "plus_2_5": 0.454,
                                        "confiance": 0.3588})

    def test_les_pages_suivantes_sont_lues_tant_quelles_restent_chez_bsd(self, porte, monkeypatch):
        """Mesuré le 2026-12-04 : 200 pronostics par page au plus, la suite
        par un lien `next`. Un samedi en porte 177 ; sans suivre le lien, un
        jour plus chargé perdait ses derniers matchs."""
        porte({}, cle_bsd="cle-de-test")
        autre = {**self.PRONOSTIC, "event": {"id": 1, "home_team": "Arsenal", "away_team": "Chelsea"}}
        suite = f"{S.BSD_BASE}/predictions/?date_from=2026-12-05&limit=200&offset=200"
        pages = {"offset": {"results": [self.PRONOSTIC], "next": None}}
        vus = []

        def lire(url, cle):
            vus.append(url)
            return pages["offset"] if "offset=" in url else {"results": [autre], "next": suite}
        monkeypatch.setattr(S, "_bsd_lire", lire)
        etat, modele = S.pronostic_bsd("Brentford", "Manchester City", ["2026-12-05"])
        assert etat == "lu" and modele["p_ext"] == 0.48 and vus[1] == suite and len(vus) == 2

    def test_un_lien_qui_sort_de_bsd_nest_jamais_suivi(self, porte, monkeypatch):
        """La clé part dans l'en-tête de chaque requête : elle ne suit pas un
        lien vers un autre hôte."""
        porte({}, cle_bsd="cle-de-test")
        vus = []
        for ailleurs in ("https://exemple.invalid/api/v2/predictions/?offset=200",
                         f"{S.BSD_BASE}.exemple.invalid/predictions/?offset=200", 7):
            S.reset()
            monkeypatch.setattr(S, "_bsd_lire", lambda url, cle: vus.append(url) or
                                {"results": [self.PRONOSTIC], "next": ailleurs})
            assert S.pronostic_bsd("Brentford", "Manchester City", ["2026-12-05"])[0] == "lu"
        assert len(vus) == 3 and all(u.startswith(f"{S.BSD_BASE}/") for u in vus)

    def test_une_page_qui_manque_rend_la_source_muette_pas_une_liste_partielle(self, porte, monkeypatch):
        porte({}, cle_bsd="cle-de-test")
        suite = f"{S.BSD_BASE}/predictions/?offset=200"
        monkeypatch.setattr(S, "_bsd_lire", lambda url, cle: None if "offset=" in url else
                            {"results": [self.PRONOSTIC], "next": suite})
        assert S.pronostic_bsd("Brentford", "Manchester City", ["2026-12-05"]) == ("muette", None)

    def test_les_pages_sont_bornees(self, porte, monkeypatch):
        porte({}, cle_bsd="cle-de-test")
        vus = []
        suite = f"{S.BSD_BASE}/predictions/?offset=200"
        monkeypatch.setattr(S, "_bsd_lire", lambda url, cle: vus.append(url) or {"results": [], "next": suite})
        S.pronostic_bsd("Brentford", "Manchester City", ["2026-12-05"])
        assert len(vus) == S.BSD_PAGES_MAX and S.BSD_PAGES_MAX * 3 <= C.WIZ_BUDGETS["wiz_bsd"]

    def test_un_pronostic_vide_ou_dun_autre_match_ne_dit_rien(self, porte, monkeypatch):
        porte({}, cle_bsd="cle-de-test")
        assert S.modele_bsd({"markets": {}}) is None
        assert S.modele_bsd({"markets": {"match_result": {"prob_home": 140, "prob_away": 20}}}) is None
        autre = {**self.PRONOSTIC, "event": {"id": 1, "home_team": "Arsenal", "away_team": "Chelsea"}}
        monkeypatch.setattr(S, "_bsd_lire", lambda url, cle: [autre])          # réponse en liste nue
        assert S.pronostic_bsd("Brentford", "Manchester City", ["2026-12-05"]) == ("introuvable", None)

    def test_bsd_muet_est_coupe_et_wiz_continue(self, porte, monkeypatch):
        porte(COMPLET, cle_bsd="cle-de-test")
        monkeypatch.setattr(S.daily_quota, "spent", lambda b: 0)
        monkeypatch.setattr(S.daily_quota, "add", lambda b, n: None)
        monkeypatch.setattr(S.urllib.request, "urlopen",
                            lambda *a, **k: (_ for _ in ()).throw(OSError("HTTP 503")))
        faits, etats = S.faits_du_match("soccer", "Brentford", "Manchester City", HEURE)
        assert etats["bsd"] == "muette" and "bsd" in S.coupees()
        assert "modele" not in faits and faits["absents"]["recoupe"] is True

    def test_le_budget_atteint_ne_part_pas(self, porte, monkeypatch):
        porte({}, cle_bsd="cle-de-test")
        monkeypatch.setattr(S.daily_quota, "spent", lambda b: C.WIZ_BUDGETS["wiz_bsd"])
        monkeypatch.setattr(S.urllib.request, "urlopen", lambda *a, **k: pytest.fail("requête hors budget"))
        assert S._bsd_lire(f"{S.BSD_BASE}/predictions/", "cle-de-test") is None
