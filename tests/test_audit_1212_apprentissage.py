"""
tests/test_audit_1212_apprentissage.py — correctifs de la relecture du
2026-12-12, zone apprentissage / rapports.

1. La couche d'apprentissage lisait « toute l'époque » en UNE requête : PostgREST
   s'arrête à 1 000 lignes, le football était jugé sur 1 000 lignes sur 1 494.
   Lecture par pages (lire_par_pages), datation par signal par lots.
2. Le rapport hebdo jugeait ses deux tests pré-enregistrés (frontière jouable,
   bande de cote) sur les 1 000 dernières lignes : lecture de l'époque par
   pages, et AUCUNE conclusion quand la lecture est tronquée.
5. lignes_anomalies / load_learning_summary_at n'avaient aucun lecteur.
6. « 🤖 Santé IA — aucun fournisseur configuré » partait chaque lundi.
7. SUSPECT_DATA lisait 1 000 signaux quelconques, pas les plus récents.
8. rank_sports / calibration_report ne filtraient ni zone, ni époque, ni
   fantômes.
9. scripts/edge_frequency_audit.py, mort, est retiré.
11. Libellé « Edge 8-100%+ » de la bande ouverte.

Tests purs : faux client paginé, aucun réseau.
"""
import inspect
import os

import core.learning_layer as ll
from scripts import weekly_report as wr
from test_learning_layer import _MetaTable, _Result, _row

_RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _LedgerPagine:
    """Faux PostgREST : rend au plus `plafond` lignes par réponse, honore
    `.eq("sport", …)` et `.range(a, b)`. Les lignes sont déjà triées."""

    def __init__(self, lignes_par_sport: dict, appels: list, plafond: int = 1000):
        self._par_sport, self._appels, self._plafond = lignes_par_sport, appels, plafond
        self._sport, self._debut, self._fin = None, 0, None

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        if col == "sport":
            self._sport = val
        return self

    def gte(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, n):
        self._fin = n - 1
        return self

    def range(self, debut, fin):
        self._appels.append((self._sport, debut, fin))
        self._debut, self._fin = debut, fin
        return self

    def execute(self):
        lignes = (self._par_sport.get(self._sport, []) if self._sport is not None
                  else [r for v in self._par_sport.values() for r in v])
        fin = self._fin if self._fin is not None else len(lignes)
        lot = lignes[self._debut:fin + 1]
        return _Result(lot[:self._plafond])


class _SBPagine:
    def __init__(self, lignes_par_sport: dict):
        self.lignes_par_sport = lignes_par_sport
        self.appels: list = []
        self.meta_writes: list = []

    def table(self, nom):
        if nom == "ai_learning_ledger":
            return _LedgerPagine(self.lignes_par_sport, self.appels)
        if nom == "meta":
            return _MetaTable(self.meta_writes)
        raise AssertionError(f"table inattendue : {nom}")


def _lignes(n, **kw):
    return [dict(_row("WIN" if i % 2 else "LOSS", **kw), signal_id=i,
                 time_to_match_minutes=600, sport="soccer") for i in range(n)]


class TestLectureParPages:
    def test_rend_toutes_les_lignes_au_dela_de_1000(self):
        sb = _SBPagine({"soccer": _lignes(2500)})
        lignes, complete = ll.lire_par_pages(
            lambda: sb.table("ai_learning_ledger").select("*").eq("sport", "soccer"), 5)
        assert len(lignes) == 2500 and complete
        assert [a[1] for a in sb.appels] == [0, 1000, 2000]

    def test_plafond_de_pages_atteint_dit_tronque(self):
        sb = _SBPagine({"soccer": _lignes(2500)})
        lignes, complete = ll.lire_par_pages(
            lambda: sb.table("ai_learning_ledger").select("*").eq("sport", "soccer"), 2)
        assert len(lignes) == 2000 and complete is False

    def test_tri_stable_created_at_puis_id(self):
        src = inspect.getsource(ll.lire_par_pages)
        assert '.order("created_at", desc=True).order("id")' in src

    def test_compute_and_save_lit_toute_l_epoque(self, monkeypatch):
        """1 500 lignes de football : toutes atteignent la datation, pas 1 000.
        Aucune valeur ni règle de calcul ne change : seule la lecture."""
        vues: dict = {}

        def _dater(_sb, lignes):
            if lignes:
                vues[lignes[0]["sport"]] = len(lignes)
            return lignes

        monkeypatch.setattr(ll, "_dater_par_signal", _dater)
        ll.compute_and_save(_SBPagine({"soccer": _lignes(1500)}))
        assert vues == {"soccer": 1500}

    def test_plus_de_limit_unique_dans_compute_and_save(self):
        src = inspect.getsource(ll.compute_and_save)
        assert ".limit(_LECTURE_MAX)" not in src
        assert "lire_par_pages(" in src


class TestDatationParLots:
    def test_plus_de_1000_signaux_sont_tous_dates(self):
        lots: list = []

        class _Signals:
            def __init__(self, table):
                self.table_nom = table

            def select(self, *_a):
                return self

            def in_(self, _col, ids):
                self.ids = ids
                lots.append(len(ids))
                return self

            def execute(self):
                if self.table_nom != "signals":
                    return _Result([])
                # PostgREST : 1 000 lignes au plus par réponse.
                return _Result([{"id": i, "created_at": "2026-10-01T00:00:00+00:00"}
                                for i in self.ids][:1000])

        class _SB:
            def table(self, nom):
                return _Signals(nom)

        lignes = [{"signal_id": i} for i in range(1500)]
        rendues = ll._dater_par_signal(_SB(), lignes)
        assert all(r["signal_created_at"] for r in rendues)
        assert max(lots) <= ll._DATATION_LOT


class TestRapportHebdoTestsPreEnregistres:
    def test_main_lit_l_epoque_par_pages(self):
        src = inspect.getsource(wr.main)
        assert "lire_par_pages(" in src and "CALIBRATION_EPOCH" in src
        assert "tronque=not complete" in src
        assert ".limit(LEAGUE_LIMIT)" not in src

    def test_frontiere_tronquee_ne_conclut_rien(self):
        rangee = ([{"time_to_match_minutes": 30, "outcome": "LOSS", "odds": 1.8,
                    "sport": ll.FRONTIERE_SPORT,
                    "signal_created_at": "2026-10-01T00:00:00+00:00"}] * 300
                  + [{"time_to_match_minutes": 600, "outcome": "WIN", "odds": 1.8,
                      "sport": ll.FRONTIERE_SPORT,
                      "signal_created_at": "2026-10-01T00:00:00+00:00"}] * 300)
        complet = "\n".join(wr.format_frontiere(wr.frontiere_jouable(rangee)))
        assert "écart significatif" in complet        # n atteint : conclusion
        tronque = "\n".join(wr.format_frontiere(wr.frontiere_jouable(rangee, tronque=True)))
        assert "AUCUNE conclusion" in tronque and "significatif" not in tronque

    def test_bande_tronquee_ne_conclut_rien(self):
        ligne = {"outcome": "WIN", "odds": 1.65, "sharp_prob": 0.5,
                 "time_to_match_minutes": 600, "is_shadow": False, "sport": "soccer",
                 "signal_created_at": "2026-10-01T00:00:00+00:00",
                 "created_at": "2026-10-01T00:00:00+00:00"}
        etat = wr.bande_cote([ligne] * 250, tronque=True)
        rendu = "\n".join(wr.format_bande_cote(etat))
        assert "AUCUNE conclusion" in rendu
        assert "CONFIRMÉE" not in rendu and "hypothèse close" not in rendu
        assert "plancher" not in rendu


class TestBruitEtLibelles:
    def test_sans_fournisseur_ia_aucune_ligne(self):
        assert wr.format_ai_health([]) == []
        texte = wr.format_report({}, {}, (0, 0), __import__("datetime").datetime(2026, 12, 14))
        assert "Santé IA" not in texte

    def test_suspect_data_lit_les_signaux_les_plus_recents(self):
        src = inspect.getsource(wr.main)
        i = src.index('sb.table("signals")')
        assert '.order("created_at", desc=True).limit(1000)' in src[i:i + 300]

    def test_plus_de_voie_morte_ni_oracle_vivant(self):
        lignes = wr.closing_coverage(
            [{"closing_source": "oddsapi", "closing_pinnacle_price": 2.0}], 0)
        assert "voie morte" not in "\n".join(lignes)

    def test_bande_ouverte_sans_100(self):
        assert ll._libelle_bande(8.0, 100.0) == "≥8%"
        assert ll._libelle_bande(2.0, 4.0) == "2-4%"
        rows = ([{"outcome": "WIN", "initial_edge": 1.0, "odds": 2.0}] * 20
                + [{"outcome": "LOSS", "initial_edge": 9.0, "odds": 2.0}] * 10)
        msg = ll._edge_band_diagnostic("soccer", rows)
        assert msg and "Edge ≥8%" in msg and "8-100" not in msg


class TestCodeMort:
    def test_fonctions_sans_lecteur_retirees(self):
        assert not hasattr(ll, "lignes_anomalies")
        assert not hasattr(ll, "load_learning_summary_at")

    def test_edge_frequency_audit_retire(self):
        assert not os.path.exists(os.path.join(_RACINE, "scripts", "edge_frequency_audit.py"))


class TestScriptsDeClassementFiltres:
    def _lignes_mixtes(self):
        base = {"outcome": "WIN", "odds": 2.0, "kelly_pct": 1.0, "sport": "soccer"}
        return [
            dict(base, time_to_match_minutes=600, is_shadow=False,
                 created_at="2026-10-01T00:00:00+00:00"),             # gardée
            dict(base, time_to_match_minutes=600, is_shadow=True,
                 created_at="2026-10-01T00:00:00+00:00"),             # fantôme
            dict(base, time_to_match_minutes=30, is_shadow=False,
                 created_at="2026-10-01T00:00:00+00:00"),             # hors zone
            dict(base, time_to_match_minutes=600, is_shadow=False,
                 created_at="2026-08-01T00:00:00+00:00"),             # pré-époque
        ]

    def test_rank_sports_et_calibration_filtrent(self, monkeypatch):
        from scripts import calibration_report as cr
        from scripts import rank_sports as rs
        for mod in (rs, cr):
            monkeypatch.setattr(mod, "_dater_par_signal", lambda _sb, l: l)
            sb = _SBPagine({"soccer": self._lignes_mixtes()})
            gardees = mod._lignes(sb, "soccer")
            assert len(gardees) == 1, mod.__name__
            assert gardees[0]["is_shadow"] is False
