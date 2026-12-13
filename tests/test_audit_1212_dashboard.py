"""
tests/test_audit_1212_dashboard.py — gardiens des correctifs de la relecture
du dashboard et de Wiz du 2026-12-12.

Tests PURS : aucune base, aucun réseau, aucun gabarit rendu. Les routes sont
appelées avec une base factice et `render_template` remplacé par un
enregistreur : on lit ce que la route PASSE au gabarit, jamais le HTML.
Ailleurs, la source des gabarits est lue comme du texte.
"""
from __future__ import annotations

import ast
import pathlib
import re
from datetime import datetime, timedelta, timezone

import pytest

import api.index as dash
from core import wiz_view as V

RACINE = pathlib.Path(__file__).resolve().parent.parent
GABARITS = RACINE / "templates"
INDEX_HTML = (GABARITS / "index.html").read_text(encoding="utf-8")
LEDGER_HTML = (GABARITS / "ledger.html").read_text(encoding="utf-8")
AUDIT_HTML = (GABARITS / "audit.html").read_text(encoding="utf-8")
INDEX_PY = (RACINE / "api" / "index.py").read_text(encoding="utf-8")
CSS = (RACINE / "api" / "static" / "css" / "predator.css").read_text(encoding="utf-8")
SYSTEM_JSX = (RACINE / "assets" / "system.jsx").read_text(encoding="utf-8")


# ── Outils ───────────────────────────────────────────────────────────────

class _Requete:
    """Constructeur PostgREST factice : toute méthode chaîne, `execute` rend
    les lignes de la table."""

    def __init__(self, lignes):
        self._lignes = lignes

    def __getattr__(self, nom):
        if nom == "not_":
            return self
        return lambda *a, **k: self

    def execute(self):
        return type("R", (), {"data": list(self._lignes)})()


class _Base:
    def __init__(self, **tables):
        self._tables = tables

    def table(self, nom):
        return _Requete(self._tables.get(nom, []))


@pytest.fixture
def client():
    dash.app.config["TESTING"] = True
    with dash.app.test_client() as c:
        yield c


@pytest.fixture
def rendus(monkeypatch):
    """Remplace `render_template` : {gabarit: arguments passés}."""
    vus: dict = {}

    def _enregistre(nom, **kw):
        vus[nom] = kw
        return ""
    monkeypatch.setattr(dash, "render_template", _enregistre)
    return vus


def _corps_js(source: str, nom: str) -> str:
    """Le corps d'une fonction JS `function nom(...){ ... }` (accolades
    équilibrées)."""
    debut = source.index(f"function {nom}(")
    i = source.index("{", debut)
    profondeur = 0
    for j in range(i, len(source)):
        profondeur += {"{": 1, "}": -1}.get(source[j], 0)
        if profondeur == 0:
            return source[i:j + 1]
    raise AssertionError(f"fonction {nom} non fermée")


def _a_venir(heures: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=heures)).isoformat()


# ── (1) La fiche de pari explique le VRAI type de marché ─────────────────

class TestFicheParTypeDeMarche:
    def test_le_type_se_decide_sur_market_key(self):
        corps = _corps_js(INDEX_HTML, "_kind")
        assert "market_key" in corps
        # Aucune décision par le sport avant la clé : « TEN Over 22.5 »
        # était expliqué « Moneyline : victoire directe du joueur ».
        assert "sp==='tennis'" not in INDEX_HTML and "sp==='basketball'" not in INDEX_HTML

    def test_mlb_nest_pas_un_moneyline(self):
        """`includes('ML')` attrapait « MLB Over 8.5 »."""
        assert "includes('ML')" not in INDEX_HTML
        assert r"/\bML$/" in _corps_js(INDEX_HTML, "_kind")

    def test_la_fiche_passe_le_signal_entier(self):
        assert "_exp(s)" in INDEX_HTML and "_mkt(s)" in INDEX_HTML
        assert "_exp(s.market" not in INDEX_HTML and "_mkt(s.market" not in INDEX_HTML


# ── (2) Un jeton non ASCII rend 401, pas 500 ─────────────────────────────

class TestJetonNonAscii:
    def test_audit_run_refuse_proprement(self, client, monkeypatch):
        monkeypatch.setenv(dash.ADMIN_TOKEN_ENV, "jeton-de-test-0123456789")
        monkeypatch.setenv("GITHUB_PAT", "pat-bidon")
        r = client.post("/api/audit/run", headers={"X-Predator-Token": "é"})
        assert r.status_code == 401

    def test_scan_ne_tombe_pas(self, client, monkeypatch):
        monkeypatch.setenv(dash.ADMIN_TOKEN_ENV, "jeton-de-test-0123456789")
        monkeypatch.setattr(dash, "_scan_hits", {})
        monkeypatch.setattr(dash, "_db", lambda write=False: None)
        r = client.post("/api/scan", headers={"X-Predator-Token": "é"})
        assert r.status_code == 503

    def test_le_bon_jeton_passe_toujours(self, monkeypatch):
        monkeypatch.setenv(dash.ADMIN_TOKEN_ENV, "jeton-ascii-0123")
        with dash.app.test_request_context(headers={"X-Predator-Token": "jeton-ascii-0123"}):
            assert dash._admin_autorise() is True


# ── (3)(4) Le bouton Scanner dit le vrai ─────────────────────────────────

class TestBoutonScanner:
    def test_un_refus_montre_son_message(self):
        """Les 429 portent `message`, pas `error`."""
        assert "data.error||data.message||" in INDEX_HTML

    def test_le_delai_annonce_est_celui_des_ticks(self):
        assert "sous 30 min" not in INDEX_HTML
        assert "résultats sous 1 h" in INDEX_HTML


# ── (5) Une cote ou un edge NULL ne fait pas tomber la page ──────────────

class TestValeursNulles:
    @pytest.mark.parametrize("source,champ", [(INDEX_HTML, "s.xbet_odd"), (INDEX_HTML, "edge"),
                                              (LEDGER_HTML, "s.edge_pct")])
    def test_chaque_format_est_garde(self, source, champ):
        motif = f"|format({champ})"
        positions = [m.start() for m in re.finditer(re.escape(motif), source)]
        assert positions, motif
        for p in positions:
            assert f"{champ} is not none" in source[max(0, p - 200):p], source[p - 200:p + 40]

    def test_le_meilleur_edge_ignore_les_nuls(self):
        assert "map(attribute='edge_pct') | select('number')" in INDEX_HTML


# ── (6) /performance : état vide ENTIER si le calcul s'interrompt ────────

class TestPerformanceEtatVide:
    def test_une_exception_vide_tout(self, client, rendus, monkeypatch):
        appels = []

        def _leve(rows):
            appels.append(len(rows))
            raise RuntimeError("panne simulée")
        maintenant = datetime.now(timezone.utc).isoformat()
        ligne = {"id": 1, "signal_id": 1, "sport": "soccer", "league": "L", "outcome": "WIN",
                 "odds": 2.0, "created_at": maintenant, "is_shadow": False, "market_type": "h2h"}
        monkeypatch.setattr(dash, "_db", lambda write=False: _Base())
        monkeypatch.setattr(dash, "_lecture_ledger", lambda sb, depuis: ([ligne], {}))
        monkeypatch.setattr(dash, "_resolution_rate", _leve)
        assert client.get("/performance").status_code == 200
        assert appels, "le calcul doit avoir atteint _resolution_rate"
        kw = rendus["performance.html"]
        assert kw["global_s"] == {} and kw["une"] == {}
        assert kw["monthly"] == [] and kw["leagues"] == [] and kw["markets"] == []


# ── (7) Les pastilles sharps sont celles que le moteur écrit ─────────────

class TestPastillesSharps:
    def test_pastilles_parmi_les_sources_du_moteur(self):
        from core.paim_engine import _CONSENSUS_SOURCES
        bloc = INDEX_HTML[INDEX_HTML.index('id="m-srcs-dots"'):]
        bloc = bloc[:bloc.index("</span>\n    <span class=\"cscore\"")]
        pastilles = re.findall(r'data-s="([^"]+)"', bloc)
        assert set(pastilles) <= set(_CONSENSUS_SOURCES)
        assert "pinnacle" in pastilles and "exchange" in pastilles
        assert not {"circa", "cris", "isn"} & set(pastilles)


# ── (8)(9) /ledger et /audit : tables injectées, textes justes ───────────

class TestLedgerEtAudit:
    @pytest.mark.parametrize("source", [LEDGER_HTML, AUDIT_HTML])
    def test_aucune_table_de_sport_recopiee(self, source):
        assert "s.sport == '" not in source
        assert "sport_cfg_audit" not in source
        assert "sport_emoji.get(" in source

    def test_audit_une_carte_par_sport_present(self, client, rendus, monkeypatch):
        actifs = [{"sport": sp, "edge_pct": 2.0, "risk_flag": "VALUE"}
                  for sp in ("euroleague_basketball", "aussierules", "soccer", "basketball")]
        monkeypatch.setattr(dash, "_db", lambda write=False: _Base(signals=actifs))
        assert client.get("/audit").status_code == 200
        kw = rendus["audit.html"]
        assert set(kw["audit_sports"]) == set(kw["audit_data"]) >= {"euroleague_basketball", "aussierules"}
        assert kw["audit_sports"][0] == "basketball" and kw["audit_sports"][-1] == "soccer"
        assert kw["sport_emoji"] is dash._SPORT_EMOJI and kw["sport_label"] is dash._SPORT_LABEL

    def test_ledger_recoit_les_tables(self, client, rendus, monkeypatch):
        monkeypatch.setattr(dash, "_db", lambda write=False: _Base())
        assert client.get("/ledger").status_code == 200
        kw = rendus["ledger.html"]
        assert kw["sport_emoji"] is dash._SPORT_EMOJI and kw["sport_label"] is dash._SPORT_LABEL

    @pytest.mark.parametrize("phrase", ["v8.5", "Seuils auto-ajustés", "3h après chaque scan",
                                        "toutes les 6h", "3x/jour", "impl&eacute;mentation du settlement",
                                        "1XBet", "getUTCHours", "toISOString().slice(11,16)"])
    def test_plus_de_texte_perime(self, phrase):
        assert phrase not in LEDGER_HTML and phrase not in AUDIT_HTML

    @pytest.mark.parametrize("source", [LEDGER_HTML, AUDIT_HTML])
    def test_la_version_est_injectee(self, source):
        assert "v{{ version }}" in source


# ── (10) Un seul ordre de sports ─────────────────────────────────────────

class TestUnSeulOrdreDeSports:
    def test_la_seconde_table_a_disparu(self):
        assert "_DASH_SPORT_ORDER" not in INDEX_PY
        assert "_mk_dash_sort" not in INDEX_PY

    def test_repli_en_fin_de_liste_cote_js(self):
        assert "??15" not in INDEX_HTML
        assert INDEX_HTML.count(f"??{dash._SPORT_ORDER_REPLI}") == 4
        assert dash._SPORT_ORDER_REPLI > max(dash._SPORT_ORDER.values())

    def test_laccueil_trie_par_sport_puis_edge(self, client, rendus, monkeypatch):
        sig = lambda i, sp, edge, h: {"id": i, "match_id": str(i), "match": f"A{i} vs B{i}",  # noqa: E731
                                      "sport": sp, "market_key": "h2h", "edge_pct": edge,
                                      "xbet_odd": 2.0, "risk_flag": "VALUE", "match_time": _a_venir(h)}
        lignes = [sig(1, "soccer", 5.0, 1), sig(2, "curling", 9.0, 30),
                  sig(3, "basketball", 1.0, 20), sig(4, "basketball", 3.0, 22)]
        monkeypatch.setattr(dash, "_db", lambda write=False: _Base(signals=lignes))
        assert client.get("/").status_code == 200
        assert [s["id"] for s in rendus["index.html"]["signals"]] == [4, 3, 1, 2]


# ── (11)(19) /wiz : ordre et camp ────────────────────────────────────────

class TestWiz:
    def _avis(self, i, jour, couleur="jaune", score=0):
        return {"signal_id": i, "match": f"A{i} vs B{i}", "selection_name": f"A{i}",
                "market_key": "h2h", "match_time": f"2026-12-{jour:02d}T19:00:00+00:00",
                "couleur": couleur, "score": score, "arguments": []}

    def test_a_egalite_le_coup_denvoi_le_plus_proche_dabord(self):
        lignes = V.lignes([self._avis(1, 20), self._avis(2, 14), self._avis(3, 17)])
        assert [l["signal_id"] for l in lignes] == [2, 3, 1]

    def test_le_plafond_garde_les_plus_proches(self):
        lignes = V.lignes([self._avis(1, 20), self._avis(2, 14), self._avis(3, 17)], limite=2)
        assert [l["signal_id"] for l in lignes] == [2, 3]

    def test_un_nom_prefixe_de_lautre_ne_trompe_pas_le_camp(self):
        """« Inter » est le début de « Inter Miami » : `startswith` lisait le
        pari sur l'extérieur comme un pari sur le domicile."""
        avis = {"match": "Inter vs Inter Miami", "selection_name": "Inter Miami", "market_key": "h2h"}
        e = V.expliquer({"libelle": "Absents titulaires 1 · adverse 3", "sens": "neutre", "poids": 0}, avis)
        assert e["texte"].startswith("Inter Miami : 1 · Inter : 3.")


# ── (13) /system : une seule lecture des signaux ─────────────────────────

class TestSystemeUneLecture:
    def test_un_seul_fetch(self):
        assert SYSTEM_JSX.count('fetch("/api/signals")') == 1

    def test_le_libelle_dit_la_regle(self):
        assert "≥ 1.80" not in SYSTEM_JSX
        assert "odds > 1.8" in SYSTEM_JSX

    # `comboMaxFactor` reste : il est dans le bloc MATH « moteur inchangé »
    # (tests/test_system_page.py), seuls ses appelants morts partent.
    @pytest.mark.parametrize("mort", ["maxRSystem", "maxR", "accent:", "faint:"])
    def test_plus_de_code_mort(self, mort):
        assert mort not in SYSTEM_JSX


# ── (14) En-têtes de sécurité ────────────────────────────────────────────

class TestEnTetesDeSecurite:
    ATTENDUS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                "Referrer-Policy": "strict-origin-when-cross-origin"}

    @pytest.mark.parametrize("chemin", ["/api/health", "/manifest.json", "/route-inexistante"])
    def test_sur_toute_reponse(self, client, chemin):
        r = client.get(chemin)
        for nom, valeur in self.ATTENDUS.items():
            assert r.headers.get(nom) == valeur, (chemin, nom)

    def test_pas_de_csp(self, client):
        assert "Content-Security-Policy" not in client.get("/api/health").headers


# ── (16)(17) CSS ─────────────────────────────────────────────────────────

class TestCss:
    def test_dvh_apres_vh(self):
        """La dernière déclaration l'emporte : `92vh` écrasait `92dvh`."""
        assert "max-height: 92vh; max-height: 92dvh;" in CSS
        assert "max-height: 92dvh; max-height: 92vh;" not in CSS

    @pytest.mark.parametrize("selecteur", ["#auditBtn", ".clv-zero", ".kv-red", ".st-closed",
                                           ".st-other", "#toast.warn", ".sig-r1-bot .sig-srcs"])
    def test_plus_de_regle_morte(self, selecteur):
        assert selecteur not in CSS

    def test_plus_de_tri_par_edge_sans_bouton(self):
        assert "_sort==='edge'" not in INDEX_HTML
        assert "_sigDay(ts)!==_day" not in INDEX_HTML


# ── (20) Commentaires et textes faux ─────────────────────────────────────

class TestCommentairesJustes:
    def test_perf_view_ne_parle_plus_de_repli_sur_ledge(self):
        source = (RACINE / "core" / "perf_view.py").read_text(encoding="utf-8")
        assert "n'est qu'un repli" not in source

    def test_le_manifest_ne_nomme_pas_un_book(self):
        assert "1XBet" not in (RACINE / "api" / "static" / "manifest.json").read_text(encoding="utf-8")

    def test_len_tete_liste_wiz_et_plus_api_sports(self):
        doc = ast.get_docstring(ast.parse(INDEX_PY))
        assert "/wiz" in doc
        assert "api-sports" not in INDEX_PY
        assert "/bilan" not in INDEX_PY
