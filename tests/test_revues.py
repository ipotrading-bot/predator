"""
tests/test_revues.py — les dates de contrôle écrites dans le code sont
listées, jamais tenues à la main (2026-12-01, `python scripts/ops.py revues`).

Le 2026-11-18 deux revues étaient dépassées, dont une sans trace. Gardés ici :
  1. la lecture d'une date de revue, dans les formes que le dépôt emploie ;
  2. les décisions du 2026-12-01 sortent toutes de la liste dérivée ;
  3. lecture seule : la commande n'écrit rien, aucun workflow ne la lance.
Tests purs.
"""
import inspect
import pathlib
from datetime import date

from core import revues

RACINE = pathlib.Path(__file__).resolve().parent.parent


class TestLecture:
    def test_les_formes_du_depot(self):
        texte = "\n".join([
            "    # REVUE le 2026-12-22 : si les jours achetés",                      # 1
            "# réglés sous correction, ou au 2027-03-31 —",                           # 2
            'REVUE_LE = "2026-12-17"',                                                # 3
            "# par raison : à 150 réglés (ou au 2027-01-31), z ≥ 0",                  # 4
            "    # Prochaine revue le 2027-03-15 (décision opérateur du 2026-11-18)", # 5
            "Budget : 0 requête externe. Revue le 2027-01-31 :",                      # 6
        ])
        vus = [(d.isoformat(), no) for d, no, _ in revues.dates_de_revue(texte)]
        assert vus == [("2026-12-22", 1), ("2027-03-31", 2), ("2026-12-17", 3),
                       ("2027-01-31", 4), ("2027-03-15", 5), ("2027-01-31", 6)]

    def test_une_date_sans_mot_de_revue_nest_pas_une_revue(self):
        texte = ("# DÉCISION OPÉRATEUR du 2026-12-01 (règle 11)\n"
                 "CORRECTION_FAVORI_DEPUIS = \"2026-12-01T16:00:00+00:00\"\n"
                 "# mesuré le 2026-09-21, revue le 2026-10-19\n")
        assert [d.isoformat() for d, _, _ in revues.dates_de_revue(texte)] == ["2026-10-19"]

    def test_les_criteres_de_retrait_de_la_regle_13_sont_lus(self):
        """2026-12-12 : « à relever le », « retrait le » et « échéance »
        n'étaient pas des mots de revue. La revue LiveScore du 12-10 est
        passée sans que la commande la montre."""
        texte = "\n".join([
            "CRITÈRE DE RETRAIT (règle 13) — à relever le 2026-09-22",           # 1
            '"2026-09-22, ~5.4 créd/j — retrait le 2026-12-31 si < 20 %"',        # 2
            "cartes (échéance 2026-10-13) : part des lignes",                     # 3
            "Lecture : `ops.py candidats`. Échéance : 2026-10-30",                # 4
            "# relevé le 2026-09-08, sans authentification",                      # un constat, pas une échéance
        ])
        vus = [(d.isoformat(), no) for d, no, _ in revues.dates_de_revue(texte)]
        assert vus == [("2026-09-22", 1), ("2026-12-31", 2), ("2026-10-13", 3), ("2026-10-30", 4)]

    def test_une_revue_faite_sort_de_la_liste(self):
        texte = ("# CRITÈRE DE RETRAIT DATÉ — revue le 2026-10-19\n"
                 "# REVUE DU 2026-10-19, faite le 2026-12-01 — RESTE.\n"
                 "# Prochaine revue le 2027-03-01, même critère.\n")
        assert revues.revues_faites(texte) == {date(2026, 10, 19)}
        # la date d'exécution (12-01) n'est ni une échéance ni une revue faite
        assert date(2026, 12, 1) not in {d for d, _, _ in revues.dates_de_revue(texte)}

    def test_une_date_illisible_est_ignoree(self):
        assert revues.dates_de_revue("# REVUE le 2026-13-40") == []

    def test_letat(self):
        j = date(2026, 12, 1)
        assert revues.etat(date(2026, 11, 18), j) == "dépassée de 13 j"
        assert revues.etat(j, j) == "aujourd'hui"
        assert revues.etat(date(2026, 12, 22), j) == "dans 21 j"


class TestLeDepot:
    def test_les_decisions_du_1er_decembre_sont_toutes_listees(self):
        """NBA rouverte, achat NBA de 16 h, correction turque, refus de
        justesse, relecture du prix, lecture du marché par ligue."""
        liste = revues.revues_du_depot(RACINE)
        vues = {(r["fichier"], r["date"].isoformat()) for r in liste}
        for attendu in (("run_engine.py", "2027-01-31"), ("core/scan_windows.py", "2026-12-22"),
                        ("core/constants.py", "2027-03-31"), ("core/constants.py", "2027-01-31"),
                        ("core/constants.py", "2026-12-22"), ("core/marche_ligues.py", "2027-01-31")):
            assert attendu in vues, attendu
        assert liste == sorted(liste, key=lambda r: (r["date"], r["fichier"], r["ligne"]))

    def test_le_retrait_en_lot_des_ligues_en_essai_est_liste(self):
        """Le 2026-12-31 des ligues en essai n'existe que sous la forme
        « retrait le » : invisible jusqu'au 2026-12-12."""
        from core.odds_api import LIGUES_EN_ESSAI
        echeances = {r["date"].isoformat() for r in revues.revues_du_depot(RACINE)
                     if r["fichier"] == "core/odds_api.py"}
        for cle, fiche in LIGUES_EN_ESSAI.items():
            m = revues._MOTIF.search(fiche)
            assert m and m.group(2) in echeances, cle

    def test_une_revue_consignee_faite_nest_plus_listee(self):
        """`run_engine.py` porte l'échéance du 2026-10-19 ET sa consignation
        (« REVUE DU 2026-10-19, faite le 2026-12-01 ») : elle ne sort plus."""
        liste = revues.revues_du_depot(RACINE)
        assert ("run_engine.py", "2026-10-19") not in {(r["fichier"], r["date"].isoformat()) for r in liste}

    def test_les_tests_ne_sont_pas_lus(self):
        assert not any(r["fichier"].startswith("tests/") for r in revues.revues_du_depot(RACINE))

    def test_une_date_ne_sort_quune_fois_par_fichier(self):
        liste = revues.revues_du_depot(RACINE)
        cles = [(r["fichier"], r["date"]) for r in liste]
        assert len(cles) == len(set(cles))


class TestLectureSeule:
    def test_la_commande_existe_et_ne_tourne_dans_aucun_workflow(self):
        src = (RACINE / "scripts" / "ops.py").read_text(encoding="utf-8")
        assert 'elif cmd == "revues":' in src and "ops.py revues" in src
        for wf in (RACINE / ".github" / "workflows").glob("*.yml"):
            assert "ops.py revues" not in wf.read_text(encoding="utf-8"), wf.name

    def test_le_module_necrit_rien(self):
        src = inspect.getsource(revues)
        assert "write_text" not in src and "open(" not in src and "requests" not in src
