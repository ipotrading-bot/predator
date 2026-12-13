"""
tests/test_vague2_moteur.py — gardiens de la seconde vague (2026-12-13) sur
run_engine.py : fantôme figé suivi par Telegram, alerte de disjoncteur par
sport, signal sans identifiant refusé, mesures closes retirées, poids mort.

Tests purs : ni réseau, ni base, ni rendu de gabarit.
"""
import importlib.util
import inspect
import logging
import pytest
from datetime import datetime, timedelta, timezone

import run_engine as eng


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class _Log:
    def __init__(self):
        self.lignes = []

    def info(self, fmt, *a):
        self.lignes.append(fmt % a)

    warning = error = info


# ── Base factice minimale (meta + signals) ────────────────────────────────

class _R:
    def __init__(self, data):
        self.data = data


class _Q:
    def __init__(self, sb):
        self.sb, self._filtres, self._maj, self._ins = sb, {}, None, None

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self._filtres[col] = val
        return self

    def in_(self, col, vals):
        self._filtres[col] = ("in", tuple(vals))
        return self

    def maybe_single(self):
        return self

    def update(self, payload):
        self._maj = dict(payload)
        self.sb.ecritures.append(("update", dict(payload)))
        return self

    def insert(self, payload):
        self._ins = dict(payload)
        self.sb.ecritures.append(("insert", dict(payload)))
        return self

    def upsert(self, payload, **_k):
        self.sb.meta[payload["key"]] = payload["value"]
        self._ins = {}
        return self

    def _garde(self, r):
        for c, v in self._filtres.items():
            if isinstance(v, tuple) and v and v[0] == "in":
                if r.get(c) not in v[1]:
                    return False
            elif r.get(c) != v:
                return False
        return True

    def execute(self):
        if self._ins is not None:
            if self._ins:
                if any(r.get("status") == "active"
                       and r.get("match_id") == self._ins.get("match_id")
                       and r.get("market_key") == self._ins.get("market_key")
                       for r in self.sb.rows):
                    raise RuntimeError('{"code":"23505","message":"duplicate key value '
                                       'violates unique constraint"}')
                self.sb.rows.append(dict(self._ins))
            return _R([self._ins])
        if "key" in self._filtres:
            v = self.sb.meta.get(self._filtres["key"])
            return _R({"value": v} if v is not None else None)
        lignes = [r for r in self.sb.rows if self._garde(r)]
        if self._maj is not None:
            for r in lignes:
                r.update(self._maj)
        return _R(lignes)


class _SB:
    def __init__(self, rows=None):
        self.rows, self.meta, self.ecritures = rows or [], {}, []

    def table(self, _nom):
        return _Q(self)


# ── A1 : un fantôme non promouvable n'est plus envoyé ─────────────────────

def _signal_dans_la_bande(**over):
    """Pari à T-1h, cote 1,70 (dans la bande 1,50-1,75) : sans ligne en base,
    il est recommandé (exception BANDE_COTE_PROPOSEE)."""
    s = {"match": "Lyon vs Nice", "sport": "soccer", "league": "Ligue 1",
         "match_id": "m1", "market_key": "totals_over", "selection_name": "Over 2.5",
         "market": "Over 2.5", "executable_odd": 1.70, "edge_pct": 2.0,
         "sharp_prob": 0.62, "status": "active",
         "scanned_at": NOW.isoformat(),
         "match_time": (NOW + timedelta(minutes=60)).isoformat()}
    s.update(over)
    return s


class TestFantomeFigeEnObservation:
    def test_par_defaut_rien_ne_change_a_l_envoi(self):
        """Observation (2026-12-13) : le pari part comme avant, le cas est
        journalisé."""
        assert eng.FANTOMES_FIGES_APPLIQUES is False
        s = _signal_dans_la_bande()
        actifs = [{"match_id": "m1", "market_key": "totals_over",
                   "shadow_reason": "t_minus_2h"}]
        log = _Log()
        rec, sh = eng._fantomes_figes_en_base([s], [], actifs, log)
        assert rec == [s] and sh == [] and "is_shadow" not in s
        assert any("OBSERVATION" in l for l in log.lignes)


class TestFantomeFigeSuiviParTelegram:
    """Le correctif, drapeau levé (décision opérateur attendue)."""

    @pytest.fixture(autouse=True)
    def _applique(self, monkeypatch):
        monkeypatch.setattr(eng, "FANTOMES_FIGES_APPLIQUES", True)

    def test_le_scenario_existe_sans_le_correctif(self):
        """Revu sous T-2h dans la bande, le signal n'a plus de raison de
        fantôme : c'est ce qui le faisait partir sur Telegram."""
        assert eng._shadow_reason(_signal_dans_la_bande()) is None

    def test_ligne_active_t_moins_2h_reste_fantome_et_n_est_pas_envoyee(self):
        s = _signal_dans_la_bande()
        recommandes, shadowed = eng._shadow_partition([s])
        assert recommandes == [s]
        actifs = [{"match_id": "m1", "market_key": "totals_over",
                   "selection_name": "Over 2.5", "shadow_reason": "t_minus_2h"}]
        log = _Log()
        recommandes, shadowed = eng._fantomes_figes_en_base(recommandes, shadowed, actifs, log)
        assert recommandes == []
        assert shadowed == [s]
        assert s["is_shadow"] is True and s["shadow_reason"] == "t_minus_2h"
        assert any(l.startswith("FIGÉ") for l in log.lignes)

    def test_hors_zone_haute_revue_dans_la_zone_reste_fantome(self):
        s = _signal_dans_la_bande(match_time=(NOW + timedelta(hours=5)).isoformat())
        actifs = [{"match_id": "m1", "market_key": "totals_over",
                   "shadow_reason": "hors_zone_haute"}]
        rec, sh = eng._fantomes_figes_en_base([s], [], actifs, _Log())
        assert rec == [] and sh == [s]

    def test_une_raison_promouvable_laisse_le_pari_partir(self):
        """`_save` promeut ces lignes : la base et Telegram s'accordent déjà."""
        for raison in eng._RAISONS_PROMOUVABLES:
            s = _signal_dans_la_bande()
            actifs = [{"match_id": "m1", "market_key": "totals_over", "shadow_reason": raison}]
            rec, sh = eng._fantomes_figes_en_base([s], [], actifs, _Log())
            assert rec == [s] and sh == [], raison
            assert "is_shadow" not in s

    def test_une_ligne_recommandee_ou_un_autre_marche_ne_change_rien(self):
        s = _signal_dans_la_bande()
        actifs = [{"match_id": "m1", "market_key": "totals_over", "shadow_reason": None},
                  {"match_id": "m1", "market_key": "spreads_home", "shadow_reason": "t_minus_2h"},
                  {"match_id": "m2", "market_key": "totals_over", "shadow_reason": "t_minus_2h"}]
        rec, sh = eng._fantomes_figes_en_base([s], [], actifs, _Log())
        assert rec == [s] and sh == []

    def test_la_base_garde_la_ligne_fantome(self):
        """De bout en bout avec `_save` : la ligne `t_minus_2h` reste fantôme
        (drapeau figé), et le signal qui la rafraîchit est compté fantôme."""
        sb = _SB([{"id": 1, "match_id": "m1", "market_key": "totals_over",
                   "status": "active", "is_shadow": True, "shadow_reason": "t_minus_2h"}])
        s = _signal_dans_la_bande()
        rec, sh = eng._shadow_partition([s])
        rec, sh = eng._fantomes_figes_en_base(rec, sh, sb.rows, _Log())
        assert rec == []
        assert eng._save(sb, s) is True
        assert len(sb.rows) == 1
        assert sb.rows[0]["is_shadow"] is True and sb.rows[0]["shadow_reason"] == "t_minus_2h"

    def test_run_reclasse_avant_la_persistance_et_l_envoi(self):
        src = inspect.getsource(eng.run)
        i_part = src.index("_shadow_partition(signals)")
        i_fige = src.index("_fantomes_figes_en_base(recommandes, shadowed, actifs, log)")
        i_save = src.index("if _save(sb, s):")
        i_tg = src.index("emit_signals = recommandes")
        assert i_part < i_fige < i_save < i_tg


# ── A4 : une alerte de disjoncteur par sport ──────────────────────────────

class TestDisjoncteurParSport:
    def test_une_alerte_par_sport_quel_que_soit_l_ensemble_present(self, monkeypatch):
        """{soccer}, puis {soccer, hockey}, puis {hockey} : deux alertes, pas trois."""
        envoyes = []
        monkeypatch.setattr(eng, "_telegram", lambda t: envoyes.append(t) or True)
        sb = _SB()
        eng._alerter_pauses_par_sport(sb, {"soccer"})
        eng._alerter_pauses_par_sport(sb, {"soccer", "hockey"})
        eng._alerter_pauses_par_sport(sb, {"hockey"})
        assert len(envoyes) == 2
        assert "PAUSE de soccer —" in envoyes[0] and "PAUSE de hockey —" in envoyes[1]
        assert set(sb.meta) == {"alert_disjoncteur_sport_soccer", "alert_disjoncteur_sport_hockey"}

    def test_le_texte_ne_gagne_rien(self, monkeypatch):
        envoyes = []
        monkeypatch.setattr(eng, "_telegram", lambda t: envoyes.append(t) or True)
        eng._alerter_pauses_par_sport(None, {"tennis"})
        assert envoyes == [
            f"🟠 PREDATOR : PAUSE de tennis — drawdown roulant > "
            f"{eng._risk_manager.DRAWDOWN_LIMIT_PCT*100:.0f}%. Autres sports "
            f"non affectés — reprise manuelle uniquement."]

    def test_run_passe_par_la_cle_par_sport(self):
        src = inspect.getsource(eng.run)
        assert "_alerter_pauses_par_sport(sb, paused_sports)" in src
        assert '"_".join(sorted(paused_sports))' not in src


# ── A5 : signal sans identifiant refusé ───────────────────────────────────

class TestSansIdentifiant:
    def test_save_refuse_et_n_ecrit_rien(self):
        sb = _SB([{"id": 1, "match": "A vs B", "market": "Over 2.5", "status": "active",
                   "match_id": "", "market_key": "", "is_shadow": False}])
        payload = {"match": "A vs B", "market": "Over 2.5", "match_id": "",
                   "market_key": "", "edge_pct": 3.0, "status": "active"}
        assert eng._save(sb, payload) is False
        assert sb.ecritures == []
        assert eng._save(sb, dict(payload, match_id="m1")) is False   # market_key vide
        assert sb.ecritures == []

    def test_le_repli_par_libelle_a_disparu(self):
        assert "_rafraichir_sans_contrainte" not in inspect.getsource(eng._save)

    def test_un_match_sans_id_n_est_pas_evalue(self, monkeypatch):
        appels = []
        monkeypatch.setattr(eng, "_process_h2h", lambda *a, **k: appels.append(a))
        log = _Log()
        m = {"match": "A vs B", "sport": "soccer", "home": "A", "away": "B"}
        eng._evaluer_match(m, [], None, NOW, log, {}, {})
        assert appels == []
        assert any(l.startswith("SANS ID") for l in log.lignes)
        eng._evaluer_match(dict(m, id="oai_1"), [], None, NOW, log, {}, {})
        assert len(appels) == 1


# ── B : mesures closes retirées, sans effet sur l'émission ────────────────

class TestMesuresClosesRetirees:
    def test_plus_aucune_mesure_close_dans_le_moteur(self):
        for nom in ("_diagnostic_sans_sharp", "SANS_SHARP_ECHANTILLON",
                    "_mesurer_outsider", "_mesurer_books_candidats"):
            assert not hasattr(eng, nom), nom
        src = inspect.getsource(eng)
        assert "mesure_books" not in src
        assert "ecartes_sans_sharp" not in src

    def test_le_module_mesure_books_est_retire(self):
        assert importlib.util.find_spec("core.mesure_books") is None

    def test_une_moneyline_n_ecrit_plus_de_ligne_outsider(self, caplog):
        par_book = {"1xbet": {"1": 1.45, "2": 2.60}, "bet365": {"1": 1.44, "2": 3.40}}
        m = {"id": "f1", "commence_time": (NOW + timedelta(hours=6)).isoformat(),
             "odds_1xbet": par_book["1xbet"], "h2h_par_book": par_book,
             "odds_pinnacle": {"1": 1.50, "2": 2.70}}
        with caplog.at_level(logging.INFO):
            eng._process_h2h(m, "A vs B", "mma", "UFC", "A", "B", "🥋", [], None, NOW,
                             logging.getLogger("t"), min_edge=2.0)
        assert not any("OUTSIDER" in r.getMessage() for r in caplog.records)


# ── C : poids mort ────────────────────────────────────────────────────────

class TestPoidsMort:
    def test_telegram_signals_sans_parametres_morts(self):
        params = inspect.signature(eng._telegram_signals).parameters
        assert "no_pin_count" not in params and "shadowed" not in params
        assert "no_pin_count" not in inspect.getsource(eng)

    def test_plus_de_garde_estimated(self):
        """Aucun producteur de `_estimated` depuis le 2026-09-02."""
        assert "_estimated" not in inspect.getsource(eng)

    def test_plus_d_import_de_mesure_retiree(self):
        src = inspect.getsource(eng)
        for nom in ("_candidat_proche", "_nom_probable", "_preparer_candidats",
                    "_prix_executable"):
            assert nom not in src, nom


# ── A3 : la règle AH0 dit ce qu'elle fait ─────────────────────────────────

def test_le_0_8_de_la_regle_ah0_est_remonte_au_plancher():
    """`_emit` remonte le 0,8 % demandé par la règle AH0 à EV_EDGE_FLOOR :
    une EV entre les deux est refusée (constat de l'audit, commentaire
    corrigé, aucune valeur changée)."""
    def emis(cote):
        out = []
        eng._emit(out, None, NOW, logging.getLogger("t"), "A vs B", "soccer", "L1",
                  "h2h", "AH 0.0", cote, 1.70, 0.60, "⚽", selection_name="A",
                  min_edge=0.8, match_id="m1", ah0_value=True,
                  match_time=(NOW + timedelta(hours=5)).isoformat())
        return out
    assert eng._EV_EDGE_FLOOR > 0.8
    try:
        assert emis(1.69) == []          # EV +1,4 % : sous le plancher, refusé
        assert len(emis(1.72)) == 1      # EV +3,2 % : passe
    finally:
        eng._REFUS_DU_SCAN.clear()       # le refus de justesse noté en mesure
