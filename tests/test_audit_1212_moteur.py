"""
tests/test_audit_1212_moteur.py — gardiens des correctifs de run_engine.py
issus de la relecture générale du 2026-12-12 (zone MOTEUR).

Chaque test échoue sans son correctif. Tests purs : ni réseau, ni base, ni
rendu de gabarit.
"""
import ast
import inspect
import logging
from datetime import datetime, timezone

import run_engine as eng


NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


# ── Base factice minimale (chaîne PostgREST) ──────────────────────────────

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

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def maybe_single(self):
        return self

    def update(self, payload):
        self._maj = dict(payload)
        return self

    def insert(self, payload):
        self._ins = dict(payload)
        return self

    def upsert(self, payload, **_k):
        self.sb.meta[payload["key"]] = payload["value"]
        self._ins = {}
        return self

    def execute(self):
        if self._ins is not None:
            if self._ins:
                self.sb.rows.append(dict(self._ins))
            return _R([self._ins])
        lignes = [r for r in self.sb.rows
                  if all(r.get(c) == v for c, v in self._filtres.items())]
        if self._maj is not None:
            for r in lignes:
                r.update(self._maj)
            return _R(lignes)
        if "key" in self._filtres:
            v = self.sb.meta.get(self._filtres["key"])
            return _R({"value": v} if v is not None else None)
        return _R(lignes)


class _SB:
    def __init__(self, rows=None):
        self.rows, self.meta = rows or [], {}

    def table(self, _nom):
        return _Q(self)


def _source_run() -> str:
    return inspect.getsource(eng.run)


# ── #7 : alertes de disjoncteur et de sources dédoublonnées ───────────────

class TestAlertesDedoublonnees:
    def test_run_ne_journalise_plus_d_alerte_sans_dedup(self):
        """Disjoncteur collant = un Telegram par tick, reprice compris : toute
        alerte de run() passe par `_alert_once` (ALERT_TTL_H)."""
        assert "_journaliser_alerte(" not in _source_run()

    def test_le_texte_inexact_a_disparu(self):
        assert "toutes les sources de cotes sont épuisées" not in inspect.getsource(eng)

    def test_la_meme_alerte_ne_repart_pas_dans_le_ttl(self, monkeypatch):
        envoyes = []
        monkeypatch.setattr(eng, "_telegram", envoyes.append)
        sb = _SB()
        assert eng._alert_once(sb, "alert_disjoncteur", "pause") is True
        assert eng._alert_once(sb, "alert_disjoncteur", "pause") is False
        assert envoyes == ["pause"]


# ── #8 : chaque sortie de run() vide les causes de non-capture ────────────

class TestCausesClosingASortie:
    def test_chaque_return_de_run_est_precede_de_la_vidange(self):
        """Les sorties anticipées perdaient le décompte de capture_from_scan /
        capture_from_exchange déjà tournés : cumul du jour sous-compté.
        Plus strict que tests/test_closing_causes.py, qui ne regarde que les
        sorties par `_terminer_run`."""
        arbre = ast.parse(inspect.getsource(eng.run).lstrip())
        fonction = arbre.body[0]

        def appelle_vidange(noeud) -> bool:
            return any(isinstance(n, ast.Call) and getattr(n.func, "id", None) == "_persister_causes_closing"
                       for n in ast.walk(noeud))

        orphelins = []

        def parcourir(instructions):
            for i, st in enumerate(instructions):
                if isinstance(st, ast.Return):
                    if not any(appelle_vidange(p) for p in instructions[:i]):
                        orphelins.append(st.lineno)
                for champ in ("body", "orelse", "finalbody"):
                    sous = getattr(st, champ, None)
                    if isinstance(sous, list) and not isinstance(st, (ast.FunctionDef, ast.Lambda)):
                        parcourir(sous)
                for h in getattr(st, "handlers", []) or []:
                    parcourir(h.body)

        parcourir(fonction.body)
        assert not orphelins, f"return sans vidange aux lignes relatives {orphelins}"


# ── #9 : une purge en échec se voit au journal ────────────────────────────

def test_les_pannes_de_purge_sont_en_warning(caplog):
    class _Panne:
        def table(self, _nom):
            return self

        def __getattr__(self, _nom):
            return lambda *a, **k: self

        def execute(self):
            raise RuntimeError("42501 permission denied")

    with caplog.at_level(logging.WARNING, logger=eng.log.name):
        eng._purge_old_signals(_Panne())
    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING and "PURGE" in r.getMessage()]
    assert len(warnings) >= 5, [r.getMessage() for r in caplog.records]


# ── #12 : chemin sans identifiant — drapeau fantôme figé ──────────────────

def _payload(**over):
    base = {"match": "A vs B", "market": "Over 2.5", "match_id": "", "market_key": "",
            "xbet_odd": 1.95, "edge_pct": 3.0, "sharp_prob": 0.55, "status": "active"}
    base.update(over)
    return base


class TestCheminSansIdentifiant:
    def test_un_recommande_ne_devient_pas_fantome(self):
        sb = _SB([{"id": 1, "match": "A vs B", "market": "Over 2.5", "status": "active",
                   "is_shadow": False, "shadow_reason": None}])
        assert eng._save(sb, _payload(is_shadow=True, shadow_reason="t_minus_2h")) is True
        assert sb.rows[0]["is_shadow"] is False
        assert sb.rows[0]["shadow_reason"] is None
        assert sb.rows[0]["edge_pct"] == 3.0          # le prix, lui, est rafraîchi

    def test_un_fantome_reversible_est_promu(self):
        sb = _SB([{"id": 1, "match": "A vs B", "market": "Over 2.5", "status": "active",
                   "is_shadow": True, "shadow_reason": "basket_avant_effectifs"}])
        assert eng._save(sb, _payload(is_shadow=False, shadow_reason=None)) is True
        assert sb.rows[0]["is_shadow"] is False and sb.rows[0]["shadow_reason"] is None

    def test_un_fantome_non_reversible_reste_fantome(self):
        sb = _SB([{"id": 1, "match": "A vs B", "market": "Over 2.5", "status": "active",
                   "is_shadow": True, "shadow_reason": "t_minus_2h"}])
        assert eng._save(sb, _payload(is_shadow=False, shadow_reason=None)) is True
        assert sb.rows[0]["is_shadow"] is True
        assert sb.rows[0]["shadow_reason"] == "t_minus_2h"


# ── #13 / #17 : jambes à None, handicap nul sans signe ────────────────────

def _neutraliser_lignes(monkeypatch, point):
    monkeypatch.setattr(eng, "_sans_temps_reglementaire", lambda x, *a, **k: x)
    monkeypatch.setattr(eng, "_aligner_sur_meme_ligne", lambda x, p, *a, **k: (x, p))
    monkeypatch.setattr(eng, "_meme_ligne", lambda *a, **k: point)
    appels = []
    monkeypatch.setattr(eng, "_emit_book_prefere",
                        lambda *a, **k: appels.append((a, k)))
    return appels


def test_une_jambe_de_total_a_none_ne_fait_pas_tomber_le_match(monkeypatch):
    appels = _neutraliser_lignes(monkeypatch, 2.5)
    m = {"totals_1xbet": {"over": None, "under": 1.95, "point": 2.5},
         "totals_pinnacle": {"over": 1.90, "under": None, "point": 2.5}}
    eng._process_totals(m, "A vs B", "hockey", "NHL", "🏒", [], None, NOW, eng.log)
    assert appels == []          # aucune jambe complète : rien, mais pas de TypeError


def test_une_jambe_de_handicap_a_none_ne_fait_pas_tomber_le_match(monkeypatch):
    appels = _neutraliser_lignes(monkeypatch, -1.5)
    m = {"spreads_1xbet": {"home": None, "away": 1.95},
         "spreads_pinnacle": {"home": 1.90, "away": None}}
    eng._process_spreads(m, "A vs B", "hockey", "NHL", "A", "B", "🏒", [], None, NOW, eng.log)
    assert appels == []


def test_un_handicap_nul_ne_s_ecrit_jamais_moins_zero(monkeypatch):
    appels = _neutraliser_lignes(monkeypatch, 0.0)
    m = {"spreads_1xbet": {"home": 2.40, "away": 1.70},
         "spreads_pinnacle": {"home": 2.50, "away": 1.60}}
    eng._process_spreads(m, "A vs B", "hockey", "NHL", "A", "B", "🏒", [], None, NOW, eng.log)
    selections = [k["selection_name"] for _a, k in appels]
    assert "B 0.0" in selections, selections
    assert not any("-0.0" in s for s in selections)


# ── #14 : date sans fuseau ────────────────────────────────────────────────

def test_le_tri_d_urgence_tolere_une_date_sans_fuseau():
    assert eng._urgency_sort({"match_time": "2026-12-12T13:00:00", "edge_pct": 2.0}, NOW) \
        == (1, 9999.0, -2.0)


def test_une_date_sans_fuseau_passee_est_refusee_par_l_emission(monkeypatch, caplog):
    """Sans fuseau, la date se lit en UTC (comme `_kickoff`) : le garde
    « MATCH PASSÉ » s'applique, au lieu d'un TypeError qui jetait le match."""
    monkeypatch.setattr(eng, "_EDGE_CEILINGS", {})
    monkeypatch.setattr(eng, "_ODDS_CEILINGS", {})
    signaux = []
    with caplog.at_level(logging.WARNING, logger=eng.log.name):
        eng._emit(signaux, None, NOW, eng.log, "A vs B", "hockey", "NHL",
                  "totals_over", "Over 5.5", 2.0, 1.85, 0.53, "🏒",
                  selection_name="Over 5.5", match_time="2026-12-11T20:00:00")
    assert signaux == []
    assert any("MATCH PASSÉ" in r.getMessage() for r in caplog.records)


# ── #15 / #16 : textes périmés ────────────────────────────────────────────

class TestTextesPerimes:
    SRC = inspect.getsource(eng)

    def test_log_livescore_porte_la_prochaine_revue(self):
        src = inspect.getsource(eng._filtrer_perimetre)
        assert "revue le 2026-10-19" not in src
        assert "2027-03-01" in src

    def test_plus_de_version_figee(self):
        assert "v8.8" not in self.SRC

    def test_plus_de_combine_ni_de_jitter(self):
        assert "combo-only" not in self.SRC
        assert "random.uniform" not in self.SRC

    def test_le_filtre_j3_dit_son_vrai_seuil(self):
        assert "< 6%%" not in self.SRC

    def test_plus_de_scan_standard_qui_parle_toujours(self):
        assert "parle toujours" not in _source_run()


# ── Heure sans fuseau : une seule lecture, celle de _emit ─────────

class TestHeureSansFuseauLueEnUtc:
    """_emit lit un `match_time` sans fuseau en UTC et laisse passer le
    signal ; `_minutes_avant_coup_denvoi` levait sur la soustraction, rendait
    None, et le pari sortait RECOMMANDÉ à T-30 min (relecture indépendante
    du 2026-12-13)."""

    def test_le_delai_se_calcule_sans_fuseau(self):
        s = {"match_time": "2026-12-12T12:30:00",
             "scanned_at": "2026-12-12T12:00:00+00:00"}
        assert eng._minutes_avant_coup_denvoi(s) == 30.0

    def test_un_pari_a_t_moins_30_reste_fantome(self):
        s = {"sport": "soccer", "match_time": "2026-12-12T12:30:00",
             "scanned_at": "2026-12-12T12:00:00+00:00", "xbet_odd": 2.4}
        assert eng._raison_de_zone(s) == "t_minus_2h"

    def test_l_illisible_reste_inconnu(self):
        s = {"match_time": "demain", "scanned_at": "2026-12-12T12:00:00+00:00"}
        assert eng._minutes_avant_coup_denvoi(s) is None
