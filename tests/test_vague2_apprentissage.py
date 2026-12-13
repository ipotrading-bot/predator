"""
tests/test_vague2_apprentissage.py — seconde vague du 2026-12-13, zone
apprentissage et maths.

1. Écritures sans lecteur retirées : `meta.learning_summary` et
   `meta.sport_ranking` (aucun lecteur de production : dashboard, gabarits,
   scripts, run_*.py vérifiés).
2. Fantômes en zone comptés comme recommandés : la population qui DÉCIDE ne
   change pas (règle 10) ; une ligne de log en OBSERVATION donne le même
   calcul sur les recommandés seuls, sans effet.
3. `p_breakeven` : `tax_rate` obligatoire (son défaut 0,20 ne valait pas
   TAX_RATE).
C. Robustesse : une valeur illisible d'un seuil ne remet plus tous les sports
   au défaut ; une probabilité illisible ne fait plus lever la fin de
   compute_and_save ; un lot de datation en panne n'emporte que ses lignes.
D. compute_and_save : datation en UNE passe pour tous les sports, et une
   seule lecture des clés `threshold_%` — mêmes résultats, prouvés ici.

Tests purs : faux client en mémoire, aucun réseau.
"""
import logging

import pytest

import core.learning_layer as ll
import core.math_engine as me
import core.risk_manager as rm
import core.stats_utils as su


@pytest.fixture(autouse=True)
def _horloge_figee(monkeypatch):
    """`now` figé : deux runs comparés écrivent le même horodatage."""
    from datetime import datetime as _dt, timezone as _tz

    class _Fige(_dt):
        @classmethod
        def now(cls, tz=None):
            return _dt(2026, 12, 13, 12, 0, tzinfo=tz or _tz.utc)
    monkeypatch.setattr(ll, "datetime", _Fige)


# ── Faux Supabase complet : ledger paginé, meta, signals, brier_scores ──

class _R:
    def __init__(self, data):
        self.data = data


class _Requete:
    def __init__(self, sb, table):
        self.sb, self.table, self.filtres = sb, table, {}
        self.mode, self.payload, self.ids = "select", None, None
        self._debut, self._fin = 0, None

    # lecture
    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self.filtres[col] = val
        return self

    def like(self, col, motif):
        self.filtres["like"] = motif
        return self

    def gte(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def range(self, debut, fin):
        self._debut, self._fin = debut, fin
        return self

    def in_(self, _col, ids):
        self.ids = list(ids)
        return self

    # écriture
    def upsert(self, payload, **_k):
        self.mode, self.payload = "upsert", payload
        return self

    def insert(self, payload, **_k):
        self.mode, self.payload = "insert", payload
        return self

    def delete(self):
        self.mode = "delete"
        return self

    def execute(self):
        sb = self.sb
        sb.appels.append((self.table, self.mode, dict(self.filtres)))
        if self.table == "ai_learning_ledger":
            lignes = sb.ledger.get(self.filtres.get("sport"), [])
            fin = self._fin if self._fin is not None else len(lignes)
            return _R(lignes[self._debut:fin + 1])
        if self.table in ("signals", "signals_archive"):
            if self.table in sb.pannes:
                raise RuntimeError("panne")
            source = sb.signals if self.table == "signals" else {}
            return _R([dict(source[i], id=i) for i in self.ids if i in source])
        if self.table == "meta":
            if self.mode == "upsert":
                sb.meta[self.payload["key"]] = self.payload["value"]
                sb.ecritures.append(("upsert", self.payload["key"], self.payload["value"]))
                return _R(None)
            if self.mode == "delete":
                sb.meta.pop(self.filtres.get("key"), None)
                sb.ecritures.append(("delete", self.filtres.get("key"), None))
                return _R(None)
            motif = self.filtres.get("like")
            if motif:
                prefixe = motif.rstrip("%")
                return _R([{"key": k, "value": v} for k, v in sb.meta.items()
                           if k.startswith(prefixe)])
            cle = self.filtres.get("key")
            return _R([{"key": cle, "value": sb.meta[cle]}] if cle in sb.meta else [])
        if self.table == "brier_scores":
            sb.brier.append(self.payload)
            return _R(None)
        raise AssertionError(f"table inattendue : {self.table}")


class _SB:
    def __init__(self, ledger=None, signals=None, meta=None, pannes=()):
        self.ledger = ledger or {}
        self.signals = signals or {}
        self.meta = dict(meta or {})
        self.pannes = set(pannes)
        self.appels: list = []
        self.ecritures: list = []
        self.brier: list = []

    def table(self, nom):
        return _Requete(self, nom)


def _ligne(i, outcome, sport="soccer", shadow=False, **kw):
    base = {"signal_id": i, "outcome": outcome, "kelly_pct": 1.0, "odds": 1.9,
            "market_type": "h2h", "initial_edge": 2.0, "sharp_prob": 0.55,
            "clv_pct_real": None, "closing_pinnacle_price": None,
            "closing_source": None, "time_to_match_minutes": 600,
            "created_at": "2026-10-05T00:00:00+00:00", "sport": sport,
            "selection": "A", "match": "A vs B", "league": "Ligue X",
            "is_shadow": shadow}
    base.update(kw)
    return base


def _signaux(ids, refus=()):
    return {i: {"created_at": "2026-10-01T00:00:00+00:00",
                "shadow_reason": "sous_seuil" if i in refus else None} for i in ids}


# ── 1. Écritures sans lecteur ────────────────────────────────────────────

class TestEcrituresSansLecteur:
    def test_ni_resume_ni_classement_ne_sont_ecrits(self):
        lignes = [_ligne(i, "LOSS") for i in range(30)]
        sb = _SB({"soccer": lignes}, _signaux(range(30)))
        ll.compute_and_save(sb)
        cles = {c for _op, c, _v in sb.ecritures}
        assert "learning_summary" not in cles and "sport_ranking" not in cles
        assert not any(t == "meta" and f.get("key") in ("learning_summary", "sport_ranking")
                       for t, _m, f in sb.appels)

    def test_les_fonctions_retirees_n_existent_plus(self):
        for nom in ("load_learning_summary", "_persister_resume", "_SUMMARY_KEY",
                    "load_sport_ranking", "_save_sport_ranking", "_RANKING_KEY"):
            assert not hasattr(ll, nom), nom
        assert not hasattr(rm, "get_current_exposure")
        assert not hasattr(su, "bucket_predictions") and not hasattr(su, "BRIER_BUCKETS")
        assert not hasattr(me, "devig_prob")

    def test_le_resume_reste_dans_le_log(self, caplog):
        lignes = [_ligne(i, "LOSS") for i in range(30)]
        sb = _SB({"soccer": lignes}, _signaux(range(30)))
        with caplog.at_level(logging.INFO, logger="LEARN"):
            ll.compute_and_save(sb)
        assert any(r.getMessage().startswith("Résumé de l'apprentissage")
                   for r in caplog.records)


# ── 2. Observation des recommandés seuls ─────────────────────────────────

class TestObservationRecommandes:
    def _rangee(self):
        # 40 recommandés gagnants à 75 %, 40 fantômes en zone perdants.
        rec = [_ligne(i, "WIN" if i % 4 else "LOSS") for i in range(40)]
        fan = [_ligne(100 + i, "LOSS", shadow=True) for i in range(40)]
        return rec + fan

    def test_la_lecture_ecarte_les_fantomes_et_dit_wilson_et_point_mort(self):
        rangee = self._rangee()
        txt = ll._lecture_recommandes_seuls("soccer", rangee, rangee, [], None, None)
        assert "OBSERVATION" in txt and "sans effet" in txt
        assert "40 fantôme(s) en zone" in txt
        assert "(n=40)" in txt and "IC95" in txt and "point mort" in txt   # règle 7
        assert "réussite 75%" in txt

    def test_sans_aucune_ligne_rien_n_est_dit(self):
        assert ll._lecture_recommandes_seuls("soccer", [], [], [], None, None) is None

    def test_les_decisions_ne_changent_pas_avec_les_drapeaux_fantome(self):
        """Mêmes lignes, `is_shadow` posé ou non : seuils, plafonds, verdicts
        et retour IDENTIQUES — l'observation n'a aucun effet."""
        avec = self._rangee()
        sans = [dict(r, is_shadow=False) for r in avec]
        ids = [r["signal_id"] for r in avec]
        sb1, sb2 = _SB({"soccer": avec}, _signaux(ids)), _SB({"soccer": sans}, _signaux(ids))
        assert ll.compute_and_save(sb1) == ll.compute_and_save(sb2)
        assert sb1.ecritures == sb2.ecritures
        assert sb1.brier == sb2.brier

    def test_la_ligne_est_loggee_par_compute_and_save(self, caplog):
        avec = self._rangee()
        sb = _SB({"soccer": avec}, _signaux([r["signal_id"] for r in avec]))
        with caplog.at_level(logging.INFO, logger="LEARN"):
            ll.compute_and_save(sb)
        assert any("[soccer] OBSERVATION recommandés seuls" in r.getMessage()
                   for r in caplog.records)

    def test_is_shadow_est_lu_hors_de_ledger_select(self):
        # Les lecteurs qui complètent _LEDGER_SELECT de `is_shadow` ne le
        # demandent pas deux fois.
        assert "is_shadow" not in ll._LEDGER_SELECT
        assert ll._COLONNE_FANTOME.strip(", ") == "is_shadow"


# ── 3. p_breakeven sans défaut de taxe ───────────────────────────────────

class TestPointMortSansDefaut:
    def test_le_taux_est_obligatoire(self):
        with pytest.raises(TypeError):
            su.p_breakeven(2.0)

    def test_valeurs_inchangees_a_taux_passe(self):
        assert su.p_breakeven(2.0, 0.0) == 0.5
        assert su.p_breakeven(2.0, 0.20) == pytest.approx(0.5556, abs=1e-4)


# ── C. Robustesse ────────────────────────────────────────────────────────

class TestRobustesse:
    def test_une_valeur_de_seuil_illisible_n_emporte_que_sa_cle(self):
        sb = _SB(meta={"threshold_tennis": None, "threshold_soccer": "6.0"})
        seuils = ll.load_thresholds(sb)
        assert seuils["soccer"] == 6.0                       # gardé
        assert seuils["tennis"] == ll.SPORT_DEFAULTS["tennis"]
        _vals, poses = ll._seuils_en_base(sb)
        assert poses == {"threshold_tennis", "threshold_soccer"}

    def test_une_probabilite_illisible_ne_fait_pas_lever_l_audit(self):
        lignes = [_ligne(i, "WIN" if i % 2 else "LOSS") for i in range(30)]
        lignes[0]["sharp_prob"] = "NaN"                      # numeric NaN de PostgREST
        lignes[1]["sharp_prob"] = "abc"
        sb = _SB({"soccer": lignes}, _signaux(range(30)))
        ll.compute_and_save(sb)                              # ne lève pas
        assert sb.brier and sb.brier[0]["sample_size"] == 28

    def test_predictions_garde_les_memes_valeurs_numeriques(self):
        lignes = [_ligne(1, "WIN", sharp_prob=0.6), _ligne(2, "LOSS", sharp_prob=0.4),
                  _ligne(3, "PUSH", sharp_prob=0.5), _ligne(4, "WIN", sharp_prob=None)]
        assert ll._predictions(lignes) == [(0.6, 1), (0.4, 0)]

    def test_colonnes_nulles_ne_tuent_pas_compute_and_save(self):
        nulles = dict.fromkeys(("kelly_pct", "odds", "market_type", "initial_edge",
                                "sharp_prob", "time_to_match_minutes", "league",
                                "selection", "match", "is_shadow"))
        lignes = [dict(_ligne(i, "WIN" if i % 3 else "LOSS"), **nulles) for i in range(30)]
        sb = _SB({"soccer": lignes}, _signaux(range(30)))
        assert isinstance(ll.compute_and_save(sb), dict)

    def test_un_lot_de_datation_en_panne_n_emporte_que_ses_lignes(self, monkeypatch):
        monkeypatch.setattr(ll, "_DATATION_LOT", 2)
        appels = {"n": 0}

        class _T:
            def __init__(self, nom):
                self.nom = nom

            def select(self, *_a):
                return self

            def in_(self, _c, ids):
                self.ids = ids
                return self

            def execute(self):
                if self.nom != "signals":
                    return _R([])
                appels["n"] += 1
                if appels["n"] == 1:
                    raise RuntimeError("panne du premier lot")
                return _R([{"id": i, "created_at": "2026-10-01T00:00:00+00:00"}
                           for i in self.ids])

        class _S:
            def table(self, nom):
                return _T(nom)

        rendues = ll._dater_par_signal(_S(), [{"signal_id": i} for i in range(4)])
        dates = {r["signal_id"]: r["signal_created_at"] for r in rendues}
        assert dates[0] is None and dates[1] is None          # lot en panne
        assert dates[2] and dates[3]                          # lot suivant daté

    def test_une_datation_qui_leve_ne_juge_aucun_sport(self, monkeypatch):
        def _boom(_sb, _rows):
            raise RuntimeError("imprévu")
        monkeypatch.setattr(ll, "_dater_par_signal", _boom)
        lignes = [_ligne(i, "LOSS") for i in range(30)]
        sb = _SB({"soccer": lignes}, meta={"threshold_soccer": "6.0"})
        assert ll.compute_and_save(sb)["soccer"] == 6.0       # rien retiré
        assert not any(op == "delete" for op, _c, _v in sb.ecritures)


# ── D. Moins de requêtes, mêmes résultats ────────────────────────────────

class TestMoinsDeRequetes:
    def _base(self):
        ledger = {
            "soccer": [_ligne(i, "WIN" if i % 3 else "LOSS") for i in range(1, 41)],
            "tennis": [_ligne(i, "WIN" if i % 2 else "LOSS", sport="tennis")
                       for i in range(41, 71)],
            "hockey": [_ligne(i, "LOSS", sport="hockey") for i in range(71, 96)],
        }
        # Un refus de justesse dans chaque sport, et des signaux introuvables
        # (non datés) : les deux chemins de _dater_par_signal servent.
        ids = [i for i in range(1, 96) if i not in (5, 45, 75)]
        return ledger, _signaux(ids, refus=(7, 47, 77))

    def test_datation_groupee_egale_datation_par_sport(self):
        ledger, signaux = self._base()
        import copy
        par_sport = {s: ll._dater_par_signal(_SB(signals=signaux), copy.deepcopy(l))
                     for s, l in ledger.items()}
        tout = copy.deepcopy(ledger)
        datees = {id(r) for r in ll._dater_par_signal(
            _SB(signals=signaux), [r for l in tout.values() for r in l])}
        groupe = {s: [r for r in l if id(r) in datees] for s, l in tout.items()}
        assert groupe == par_sport

    def test_une_seule_passe_de_datation_et_une_seule_lecture_des_seuils(self):
        ledger, signaux = self._base()
        sb = _SB(ledger, signaux)
        ll.compute_and_save(sb)
        lectures_signals = [a for a in sb.appels if a[0] == "signals"]
        assert len(lectures_signals) == 1                     # 95 ids < _DATATION_LOT
        assert len([a for a in sb.appels if a[0] == "signals_archive"]) == 1
        seuils = [a for a in sb.appels
                  if a[0] == "meta" and a[2].get("like") == "threshold_%"]
        assert len(seuils) == 1

    def test_compute_and_save_rend_la_meme_chose_qu_avant(self, monkeypatch):
        """Rejoue l'ancienne datation PAR SPORT (une passe par sport) et
        compare tout ce que compute_and_save écrit et rend."""
        ledger, signaux = self._base()
        import copy
        sb_neuf = _SB(copy.deepcopy(ledger), signaux)
        rendu_neuf = ll.compute_and_save(sb_neuf)

        vrai = ll._dater_par_signal

        def _par_sport(sb, lignes):
            sortie = []
            for sport in ll.SPORT_DEFAULTS:
                sortie += vrai(sb, [r for r in lignes if r.get("sport") == sport])
            return sortie
        monkeypatch.setattr(ll, "_dater_par_signal", _par_sport)
        sb_ancien = _SB(copy.deepcopy(ledger), signaux)
        rendu_ancien = ll.compute_and_save(sb_ancien)

        assert rendu_neuf == rendu_ancien
        assert sb_neuf.ecritures == sb_ancien.ecritures
        assert sb_neuf.brier == sb_ancien.brier
