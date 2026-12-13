"""
tests/test_vague2_dashboard.py — gardiens de la seconde vague du dashboard
(2026-12-13) : filtre `risk_flag` qui ne filtrait rien, handicap nul « -0.0 »,
tailles de /system par rôles, pannes muettes, colonnes lues, poids mort.

Tests PURS : aucune base, aucun réseau, aucun gabarit rendu. Les routes sont
appelées avec une base factice et `render_template` remplacé par un
enregistreur ; les gabarits et la source JSX sont lus comme du texte.
"""
from __future__ import annotations

import logging
import pathlib
import re
from datetime import datetime, timedelta, timezone

import pytest

import api.index as dash
from core import perf_view

RACINE = pathlib.Path(__file__).resolve().parent.parent
GABARITS = RACINE / "templates"
INDEX_PY = (RACINE / "api" / "index.py").read_text(encoding="utf-8")
CSS = (RACINE / "api" / "static" / "css" / "predator.css").read_text(encoding="utf-8")
SYSTEM_JSX = (RACINE / "assets" / "system.jsx").read_text(encoding="utf-8")


def _gabarit(nom: str) -> str:
    return (GABARITS / nom).read_text(encoding="utf-8")


# ── Base factice : enregistre les colonnes demandées, peut tomber en panne ──

class _Requete:
    def __init__(self, base, table):
        self._base, self._table = base, table

    def select(self, colonnes="*", *a, **k):
        self._base.selects.append((self._table, colonnes))
        return self

    def __getattr__(self, nom):
        if nom == "not_":
            return self
        return lambda *a, **k: self

    def execute(self):
        lignes = self._base.tables.get(self._table, [])
        if isinstance(lignes, Exception):
            raise lignes
        return type("R", (), {"data": list(lignes)})()


class _Base:
    def __init__(self, **tables):
        self.tables = tables
        self.selects: list = []

    def table(self, nom):
        return _Requete(self, nom)


@pytest.fixture
def client():
    dash.app.config["TESTING"] = True
    with dash.app.test_client() as c:
        yield c


@pytest.fixture
def rendus(monkeypatch):
    vus: dict = {}

    def _enregistre(nom, **kw):
        vus[nom] = kw
        return ""
    monkeypatch.setattr(dash, "render_template", _enregistre)
    return vus


def _signal(i, **kw):
    futur = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
    s = {"id": i, "match_id": f"m{i}", "match": f"A{i} vs B{i}", "sport": "soccer",
         "league": "L", "match_time": futur, "market": "AH 0.0", "market_key": "h2h",
         "selection_name": f"A{i}", "risk_flag": "VALUE", "edge_pct": 2.0,
         "xbet_odd": 1.9, "pinnacle_price": 2.0, "soft_book": "1xbet"}
    s.update(kw)
    return s


# ── A1. Le filtre `risk_flag` de l'accueil ne filtrait rien ───────────────

# L'ensemble que l'accueil admettait jusqu'au 2026-12-13 (`_HIGH_QUALITY`).
_ANCIEN_FILTRE = {"HIGH_VALUE", "VALUE", "LOW_VALUE", "SUSPECT_DATA"}


class TestFiltreRiskFlagRetire:
    def test_le_moteur_n_ecrit_que_des_drapeaux_que_l_ancien_filtre_admettait(self):
        from core.constants import risk_flag
        ecrits = {risk_flag(e, elite) for e in (-1.0, 0.0, 1.0, 1.6, 2.4, 3.0, 5.0, 9.0, 40.0)
                  for elite in (1.5, 2.0, 2.5)}
        ecrits |= {"VALUE"}             # surclassement AH0 de run_engine._emit
        assert ecrits <= _ANCIEN_FILTRE

    def test_l_accueil_montre_chaque_drapeau_comme_avant(self, client, rendus, monkeypatch):
        lignes = [_signal(i, risk_flag=f) for i, f in enumerate(sorted(_ANCIEN_FILTRE))]
        monkeypatch.setattr(dash, "_db", lambda: _Base(signals=lignes))
        assert client.get("/").status_code == 200
        montres = {s["risk_flag"] for s in rendus["index.html"]["signals"]}
        assert montres == _ANCIEN_FILTRE

    def test_la_constante_est_retiree(self):
        assert not hasattr(dash, "_HIGH_QUALITY")
        assert "_HIGH_QUALITY" not in INDEX_PY
        assert "haute valeur" not in _gabarit("index.html")


# ── A3. Handicap nul « -0.0 » rendu « 0.0 », à l'affichage seulement ─────

class TestHandicapNul:
    @pytest.mark.parametrize("brut,affiche", [
        ("Trabzonspor -0.0", "Trabzonspor 0.0"),
        ("SOC PS -0.0", "SOC PS 0.0"),
        ("Équipe 0.0", "Équipe 0.0"),
        ("Équipe -0.5", "Équipe -0.5"),
        ("Équipe -0.05", "Équipe -0.05"),
        ("Équipe -10.0", "Équipe -10.0"),
        ("Over 2.5", "Over 2.5"),
        ("", ""),
        (None, None),
    ])
    def test_seul_le_zero_negatif_change(self, brut, affiche):
        assert dash._ligne_affichee(brut) == affiche

    def test_un_seul_filtre_partage_par_les_gabarits(self):
        assert dash.app.jinja_env.filters["ligne"] is dash._ligne_affichee
        assert "|ligne" in _gabarit("ledger.html")
        assert "(s.selection_name or s.market or '—')|ligne" in _gabarit("audit.html")
        perf = _gabarit("performance.html")
        assert "(r.selection or '—')|ligne" in perf and "(r.market_type or r.market)|ligne" in perf
        assert "(p.selection or '—')|ligne" in _gabarit("wiz.html")

    def test_l_accueil_carte_et_fiche(self, client, rendus, monkeypatch):
        lignes = [_signal(1, market="SOC PS -0.0", market_key="spreads_away",
                          selection_name="B1 -0.0")]
        monkeypatch.setattr(dash, "_db", lambda: _Base(signals=lignes))
        client.get("/")
        s = rendus["index.html"]["signals"][0]
        assert (s["selection_name"], s["market"]) == ("B1 0.0", "SOC PS 0.0")

    def test_l_api_rend_la_donnee_telle_quelle(self, client, monkeypatch):
        """/api/signals n'est pas lue par l'accueil : la donnée n'y est pas
        retouchée (aucune clé de dédup ne bouge)."""
        lignes = [_signal(1, selection_name="B1 -0.0")]
        monkeypatch.setattr(dash, "_db", lambda: _Base(signals=lignes))
        assert client.get("/api/signals").get_json()[0]["selection_name"] == "B1 -0.0"
        assert "/api/signals" not in _gabarit("index.html")


# ── A2. /system : tailles par rôles `--fs-*` ─────────────────────────────

_ROLES_PX = {"cap": 11, "sub": 12, "tit": 14, "cle": 16}


class TestTaillesSystemParRoles:
    def test_plus_aucune_taille_tailwind_sauf_18px(self):
        restantes = set(re.findall(r'(?<![\w-])text-(xs|sm|base|xl|\d?xl|\[\d+px\])(?![\w-])',
                                   SYSTEM_JSX))
        assert restantes == set(), restantes
        assert SYSTEM_JSX.count("text-lg") == 1     # 18 px : aucun rôle ne la porte

    def test_les_roles_valent_les_tailles_remplacees(self):
        for role, px in _ROLES_PX.items():
            assert re.search(rf"--fs-{role}:\s*{px}px;", CSS), role

    def test_l_interligne_tailwind_est_conserve(self):
        for role, interligne in (("sub", "leading-4"), ("tit", "leading-5"), ("cle", "leading-6")):
            classe = f"text-[length:var(--fs-{role})]"
            n = SYSTEM_JSX.count(classe)
            assert n and SYSTEM_JSX.count(f"{classe} {interligne}") == n, role
        assert "text-[length:var(--fs-cap)] leading" not in SYSTEM_JSX   # [11px] n'en posait pas


# ── A4. Aucune route ne lit le résumé d'apprentissage ni le classement ───

def test_aucune_route_ne_lit_le_resume_ni_le_classement():
    for cle in ("learning_summary", "sport_ranking"):
        assert cle not in INDEX_PY


# ── B. Pannes muettes ────────────────────────────────────────────────────

class TestPannesJournalisees:
    def test_meta_en_panne_journalisee(self, caplog):
        caplog.set_level(logging.WARNING, logger="PREDATOR.api")
        assert dash._get_meta(_Base(meta=RuntimeError("panne")), "last_scan") is None
        assert "meta.last_scan" in caplog.text

    def test_meta_illisible_journalisee(self, caplog):
        caplog.set_level(logging.WARNING, logger="PREDATOR.api")
        assert dash._get_meta(_Base(meta=[{"value": None}]), "last_scan") is None
        assert "meta.last_scan" in caplog.text

    def test_un_seuil_nul_saute_sa_ligne_pas_la_page(self, caplog):
        caplog.set_level(logging.WARNING, logger="PREDATOR.api")
        sb = _Base(meta=[{"key": "threshold_soccer", "value": "1.5"},
                         {"key": "threshold_tennis", "value": None},
                         {"key": "threshold_hockey", "value": "x"}])
        assert dash._seuils_poses(sb, "/ledger") == {"soccer": 1.5}
        assert "threshold_tennis" in caplog.text and "threshold_hockey" in caplog.text

    def test_seuils_en_panne_rendent_vide_et_journalisent(self, caplog):
        caplog.set_level(logging.WARNING, logger="PREDATOR.api")
        assert dash._seuils_poses(_Base(meta=RuntimeError("panne")), "/audit") == {}
        assert "/audit" in caplog.text

    def test_ledger_garde_ses_lignes_malgre_un_seuil_nul(self, client, rendus, monkeypatch):
        """Avant : `float(None)` levait, l'except de la route vidait TOUTE la page."""
        lignes = [{"sport": "soccer", "match": "A vs B", "clv_pct": 1.0, "status": "settled"}]
        sb = _Base(signals=lignes, meta=[{"key": "threshold_soccer", "value": None}])
        monkeypatch.setattr(dash, "_db", lambda: sb)
        assert client.get("/ledger").status_code == 200
        kw = rendus["ledger.html"]
        assert kw["signals"] == lignes and kw["stats"]["sports"]["soccer"]["count"] == 1

    def test_audit_clv_en_panne_journalise(self, client, rendus, monkeypatch, caplog):
        caplog.set_level(logging.WARNING, logger="PREDATOR.api")

        class _BaseClvEnPanne(_Base):
            def table(self, nom):
                req = super().table(nom)
                if nom == "signals" and len([t for t, _ in self.selects if t == "signals"]) >= 1:
                    req.execute = lambda: (_ for _ in ()).throw(RuntimeError("clv"))
                return req
        monkeypatch.setattr(dash, "_db", lambda: _BaseClvEnPanne(signals=[_signal(1)]))
        assert client.get("/audit").status_code == 200
        assert "Audit CLV query" in caplog.text
        assert rendus["audit.html"]["recent_signals"]          # la partie saine reste

    def test_base_non_configuree_journalisee(self, monkeypatch, caplog):
        caplog.set_level(logging.WARNING, logger="PREDATOR.api")
        monkeypatch.setattr(dash, "_get_db_client", lambda write=False: None)
        assert dash._db() is None
        assert "base non configurée" in caplog.text


# ── C. Colonnes lues = colonnes affichées ────────────────────────────────

def _champs(source: str, var: str) -> set:
    return set(re.findall(rf"\b{var}\.([a-z_]+)", source))


def _colonnes(spec: str) -> set:
    return {c.strip() for c in spec.split(",")}


class TestColonnesLues:
    def test_plus_de_select_etoile_sauf_l_api(self):
        assert INDEX_PY.count('.select("*")') == 1
        assert '.select("*")' in INDEX_PY.split("def api_signals")[1].split("\ndef ")[0]

    def test_accueil_lit_ce_que_carte_et_fiche_affichent(self):
        calcules = {"bande_cote", "hors_ref", "wiz", "wiz_titre"}
        lus = _champs(_gabarit("index.html"), "s") - calcules
        assert lus <= _colonnes(dash._COLONNES_ACCUEIL), lus - _colonnes(dash._COLONNES_ACCUEIL)
        # dédup, regroupement par match, pastille Wiz
        assert {"id", "match_id", "match_time", "sport", "match"} <= _colonnes(dash._COLONNES_ACCUEIL)

    def test_accueil_demande_ses_colonnes(self, client, rendus, monkeypatch):
        sb = _Base(signals=[_signal(1)])
        monkeypatch.setattr(dash, "_db", lambda: sb)
        client.get("/")
        assert ("signals", dash._COLONNES_ACCUEIL) in sb.selects

    def test_ledger_lit_ce_qu_il_affiche(self, client, rendus, monkeypatch):
        sb = _Base(signals=[])
        monkeypatch.setattr(dash, "_db", lambda: sb)
        client.get("/ledger")
        cols = _colonnes(next(c for t, c in sb.selects if t == "signals"))
        lus = _champs(_gabarit("ledger.html"), "s") & {
            "sport", "match", "league", "market", "market_key", "edge_pct", "pinnacle_price",
            "closing_line", "clv_pct", "status", "closed_at", "scanned_at", "xbet_odd",
            "selection_name", "match_time", "risk_flag", "advice"}
        assert lus <= cols, lus - cols

    def test_performance_lit_ce_que_perf_view_et_le_gabarit_lisent(self):
        lus = set(re.findall(r'r\.get\("([a-z_]+)"\)|r\["([a-z_]+)"\]',
                             (RACINE / "core" / "perf_view.py").read_text(encoding="utf-8")))
        lus = {a or b for a, b in lus} - {"match_time"}      # posé par avec_date_du_match
        lus |= _champs(_gabarit("performance.html"), "r") - {"match_time", "denom",
                                                              "rate_pct", "sans_score", "settled"}
        cols = _colonnes(dash._COLONNES_PERF)
        assert lus <= cols, lus - cols
        assert {"id", "created_at", "signal_id"} <= cols         # tri, borne, coups d'envoi

    def test_performance_demande_ses_colonnes(self):
        sb = _Base(ai_learning_ledger=[])
        dash._ledger_par_pages(sb, "2026-08-01")
        assert sb.selects == [("ai_learning_ledger", dash._COLONNES_PERF)]

    def test_par_ligue_un_seul_calcul_meme_resultat(self, client, rendus, monkeypatch):
        maintenant = datetime.now(timezone.utc).isoformat()
        lignes = [{"id": i, "signal_id": i, "sport": "soccer", "league": lg,
                   "outcome": "WIN" if i % 3 else "LOSS", "odds": 1.9,
                   "created_at": maintenant, "is_shadow": False, "market_type": "h2h"}
                  for i, lg in enumerate(["Grosse"] * 7 + ["Petite"] * 2)]
        appels = []
        vrai = dash._league_breakdown

        def _compte(*a, **k):
            appels.append(k.get("min_n"))
            return vrai(*a, **k)
        monkeypatch.setattr(dash, "_league_breakdown", _compte)
        monkeypatch.setattr(dash, "_db", lambda: _Base())
        monkeypatch.setattr(dash, "_lecture_ledger", lambda sb, depuis: (lignes, {}))
        client.get("/performance")
        kw = rendus["performance.html"]
        assert len(appels) == 1
        rows = perf_view.recommended_rows(perf_view.filter_rows(
            perf_view.avec_date_du_match(lignes, {})))
        attendu = vrai(rows, dash._TAX_RATE, min_n=dash._LEAGUE_MIN_N)
        assert kw["leagues"] == attendu and kw["leagues_hidden"] == 1


# ── D. Poids mort ────────────────────────────────────────────────────────

def test_chaque_variable_passee_au_gabarit_y_est_lue():
    """Une variable passée et jamais lue est du travail pour rien à chaque
    requête (`execution_books`, `rows`, `monthly` jusqu'au 2026-12-13)."""
    import ast
    morts = []
    for noeud in ast.walk(ast.parse(INDEX_PY)):
        if not (isinstance(noeud, ast.Call) and getattr(noeud.func, "id", "") == "render_template"):
            continue
        nom = noeud.args[0].value
        gabarit = _gabarit(nom)
        for kw in noeud.keywords:
            if not re.search(rf"(?<![\w.]){kw.arg}(?!\w)", gabarit):
                morts.append(f"{nom}:{kw.arg}")
    assert morts == [], morts


def test_bloc_decisif_sans_ventilation_par_zone():
    """`zones` / `losses_out_of_zone` n'avaient aucun lecteur hors tests."""
    d = perf_view._bloc_decisif([{"outcome": "WIN", "odds": 2.0}], 0.0)
    assert "zones" not in d and "losses_out_of_zone" not in d


def test_regles_css_sans_porteur_retirees():
    assert ".audit-note" not in _gabarit("audit.html")
    for nom in ("audit.html", "ledger.html"):        # pages hors menus : aucun lien « on »
        assert "a.on" not in _gabarit(nom)


# ── E. Version ───────────────────────────────────────────────────────────

def test_version_du_dashboard():
    assert dash.DASHBOARD_VERSION == "10.14"
    assert INDEX_PY.count('DASHBOARD_VERSION = "') == 1
