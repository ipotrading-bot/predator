"""
tests/test_refus_de_justesse.py — les paris refusés JUSTE sous la barre sont
mesurés en fantômes (2026-12-01, core.constants.REFUS_DE_JUSTESSE).

Le moteur gagne plus qu'il n'annonce (599 pour 564,5 sur 959 recommandés,
z +2,23) : est-il trop sévère ? Un refus partait en DISCARD sans trace.
Gardés ici — tout ce qui empêche la MESURE de coûter un vrai pari :
  1. `_emit` : deux refus notés À PART (`sous_seuil`, `pire_cas`), jamais dans
     la liste des vrais paris ; hors bande, EV ≤ 0, tick REPRICE, mesure
     éteinte → rien ;
  2. `_refus_a_persister` : hors zone écarté (il fausserait la mesure d'une
     autre raison), famille tenue écartée, un seul par (match, marché),
     plafond par scan ;
  3. `_save` : un refus ne touche QUE sa propre ligne ; revu au-dessus de la
     barre, il est promu ;
  4. `_arbitrer_familles` : une ligne de mesure ne tient aucune famille ;
  5. la couche d'apprentissage les écarte : aucun seuil ne bouge tout seul.
Tests purs : aucun réseau, aucune base.
"""
import logging
from datetime import datetime, timedelta, timezone

import pytest

import core.constants as c
import run_engine as eng
from core import learning_layer as ll

log = logging.getLogger("test")
NOW = datetime.now(timezone.utc)


def _dans(heures=5.0):
    return (NOW + timedelta(hours=heures)).isoformat()


def _emettre(cote, p, cons=None, sport="soccer", min_edge=1.0, heures=5.0, mid="m1",
             mkt="totals_over", sel="Over 2.5", match="A vs B"):
    """Rejoue `_emit` : (vrais paris, refus notés). Seuil foot effectif 1,5 %
    (EV_EDGE_FLOOR) : la bande mesurée va de 0,5 à 1,5 %."""
    eng._REFUS_DU_SCAN.clear()
    out: list = []
    eng._emit(out, None, NOW, log, match, sport, "Ligue Test", mkt, "SOC " + sel, cote, 1.70, p,
              "⚽", selection_name=sel, min_edge=min_edge, match_time=_dans(heures),
              match_id=mid, sharp_prob_cons=cons)
    return out, list(eng._REFUS_DU_SCAN)


@pytest.fixture(autouse=True)
def _propre(monkeypatch):
    monkeypatch.setattr(eng, "REPRICE", False)
    monkeypatch.setattr(eng, "_REFUS_DE_JUSTESSE", True)
    eng._REFUS_DU_SCAN.clear()
    yield
    eng._REFUS_DU_SCAN.clear()


class TestEmit:
    def test_juste_sous_le_seuil_est_note_a_part(self, caplog):
        with caplog.at_level(logging.INFO):
            out, refus = _emettre(1.685, 0.60)                     # EV +1,10 %
        assert out == [], "jamais dans la liste des vrais paris"
        (r,) = refus
        assert r[eng._CLE_REFUS] == c.RAISON_SOUS_SEUIL and r["edge_pct"] == pytest.approx(1.10)
        assert r["match_id"] == "m1" and r["market_key"] == "totals_over"
        lignes = [x.getMessage() for x in caplog.records]
        assert any(m.startswith("DISCARD") for m in lignes), "le refus reste loggé comme avant"
        assert sum("JUSTESSE" in m for m in lignes) == 1
        assert not any("SIGNAL" in m for m in lignes), "l'appel de mesure est muet"

    def test_la_borne_basse_est_stricte(self):
        """La purge retire une ligne active dont l'edge vaut 0,5 % ou moins
        (PURGE_EDGE_FLOOR) : un refus à 0,50 % pile disparaîtrait avant règlement."""
        assert c.PURGE_EDGE_FLOOR == c.EV_EDGE_FLOOR - c.REFUS_MARGE_PTS
        assert _emettre(1.675, 0.60)[1] == []                      # +0,50 % pile

    def test_les_bornes_de_la_bande(self):
        assert _emettre(1.676, 0.60)[1] != []                      # +0,56 % : dedans
        assert _emettre(1.674, 0.60)[1] == []                      # +0,44 % : trop loin
        assert _emettre(1.660, 0.60)[1] == []                      # −0,40 % : EV négatif
        out, refus = _emettre(1.692, 0.60)                         # +1,52 % : au-dessus → vrai pari
        assert len(out) == 1 and refus == []

    def test_le_pire_cas_negatif_est_note_a_part(self):
        out, refus = _emettre(1.71, 0.60, cons=0.58)               # médiane +2,6 %, pire cas −0,8 %
        assert out == []
        assert [r[eng._CLE_REFUS] for r in refus] == [c.RAISON_PIRE_CAS]

    def test_un_pari_robuste_nest_pas_un_refus(self):
        out, refus = _emettre(1.71, 0.60, cons=0.59)
        assert len(out) == 1 and refus == []
        assert eng._CLE_REFUS not in out[0]

    def test_le_seuil_du_sport_deplace_la_bande(self):
        """Seuil 6 % (Euroleague) : la bande mesurée va de 5 à 6 %."""
        assert _emettre(1.76, 0.60, sport="tennis", min_edge=6.0)[1] != []     # +5,6 %
        assert _emettre(1.74, 0.60, sport="tennis", min_edge=6.0)[1] == []     # +4,4 %

    def test_rien_en_reprice(self, monkeypatch):
        monkeypatch.setattr(eng, "REPRICE", True)
        assert _emettre(1.685, 0.60) == ([], [])

    def test_rien_si_la_mesure_est_eteinte(self, monkeypatch):
        monkeypatch.setattr(eng, "_REFUS_DE_JUSTESSE", False)
        assert _emettre(1.685, 0.60) == ([], [])

    def test_un_sport_retire_nest_jamais_mesure(self):
        sport = sorted(eng._RETIRED_SPORTS)[0]
        assert _emettre(1.685, 0.60, sport=sport) == ([], [])

    def test_le_filet_un_refus_nest_jamais_recommande(self):
        _, (r,) = _emettre(1.685, 0.60)
        assert eng._shadow_reason(r) == c.RAISON_SOUS_SEUIL


class TestAPersister:
    def _refus(self, **kw):
        return _emettre(1.685, 0.60, **kw)[1]

    def test_marque_fantome_avec_sa_raison(self):
        (g,) = eng._refus_a_persister(self._refus(), [], [])
        assert g["is_shadow"] is True and g["shadow_reason"] == c.RAISON_SOUS_SEUIL

    @pytest.mark.parametrize("heures", [1.0, 30.0])
    def test_hors_zone_jouable_ecarte(self, heures):
        """Sous T-2h il sortirait `t_minus_2h` : un pari sous la barre rangé
        là fausserait la contre-épreuve des fantômes de délai. Zone STRICTE :
        la cote 1,685 est dans la bande 1,50-1,75, que la règle de zone
        laisse recommander sous T-2h — un refus, lui, n'y est pas gardé."""
        assert eng._refus_a_persister(self._refus(heures=heures), [], []) == []

    def test_basket_davant_les_effectifs_ecarte(self):
        refus = _emettre(1.76, 0.60, sport="euroleague_basketball", min_edge=6.0, heures=10)[1]
        assert refus and eng._refus_a_persister(refus, [], []) == []

    def test_sans_identifiant_ecarte(self):
        assert eng._refus_a_persister(self._refus(mid=""), [], []) == []

    def test_un_seul_par_match_et_marche_le_plus_proche_de_la_barre(self):
        """`_emit` est rejoué au prix de référence puis au meilleur prix."""
        a = _emettre(1.680, 0.60)[1]
        b = _emettre(1.688, 0.60)[1]
        (g,) = eng._refus_a_persister(a + b, [], [])
        assert g["edge_pct"] == pytest.approx(1.28)

    def test_famille_tenue_par_un_vrai_pari_du_scan(self):
        vrai, _ = _emettre(1.71, 0.60, cons=0.59, mkt="totals_under", sel="Under 2.5")
        assert eng._refus_a_persister(self._refus(), vrai, []) == []

    def test_famille_tenue_par_un_actif(self):
        actif = {"id": 9, "match_id": "m1", "market_key": "totals_under", "selection_name": "Under 2.5",
                 "match": "A vs B", "sport": "soccer", "match_time": _dans(), "shadow_reason": None}
        assert eng._refus_a_persister(self._refus(), [], [actif]) == []

    def test_lemplacement_dun_vrai_pari_ne_prend_aucune_place(self):
        """Cas courant : un pari recommandé dont l'EV glisse juste sous la
        barre au scan suivant. Il ne serait pas écrit (`_save`) : il ne doit
        pas non plus occuper une des places du scan."""
        for raison in (None, "t_minus_2h", "plafond_edge"):
            actif = {"id": 9, "match_id": "m1", "market_key": "totals_over", "selection_name": "Over 2.5",
                     "match": "A vs B", "sport": "soccer", "match_time": _dans(), "shadow_reason": raison}
            assert eng._refus_a_persister(self._refus(), [], [actif]) == [], raison

    def test_sa_propre_ligne_se_rafraichit(self):
        actif = {"id": 9, "match_id": "m1", "market_key": "totals_over", "selection_name": "Over 2.5",
                 "match": "A vs B", "sport": "soccer", "match_time": _dans(),
                 "shadow_reason": c.RAISON_SOUS_SEUIL}
        assert len(eng._refus_a_persister(self._refus(), [], [actif])) == 1

    def test_le_classement_est_la_distance_a_la_barre_pas_ledge(self):
        """Un `pire_cas` a toujours un edge plus gros qu'un `sous_seuil` : au
        plafond par scan, il passerait toujours devant."""
        proche = _emettre(1.690, 0.60, mid="a", match="Arsenal vs Chelsea")[1]            # à 0,10 pt
        loin = _emettre(1.74, 0.60, cons=0.55, mid="b", match="Lyon vs Nantes")[1]        # pire cas −4,3 %
        assert loin[0]["edge_pct"] > proche[0]["edge_pct"]
        gardes = eng._refus_a_persister(loin + proche, [], [])
        assert [g["match_id"] for g in gardes] == ["a", "b"]

    def test_plafond_par_scan_les_plus_proches_dabord(self):
        affiches = ("Arsenal vs Chelsea", "Lyon vs Nantes", "Sevilla vs Getafe", "Torino vs Lecce",
                    "Mainz vs Augsburg", "Porto vs Braga", "Ajax vs Utrecht", "Celtic vs Hibernian",
                    "Genk vs Anderlecht", "Lens vs Rennes", "Bologna vs Udinese", "Osasuna vs Alaves")
        affiches = affiches[:c.REFUS_MAX_PAR_SCAN + 4]
        refus = []
        for i, affiche in enumerate(affiches):
            refus += _emettre(1.676 + i * 0.001, 0.60, mid=f"m{i}", match=affiche)[1]
        gardes = eng._refus_a_persister(refus, [], [])
        assert len(gardes) == c.REFUS_MAX_PAR_SCAN
        assert gardes[0]["edge_pct"] == max(r["edge_pct"] for r in refus)


class _SB:
    """Faux client : l'INSERT est refusé (une ligne active existe), chaque
    UPDATE est noté avec ses filtres ; il ne matche que si la raison stockée
    passe le filtre `.in_("shadow_reason", […])` quand il y en a un."""

    def __init__(self, raison_en_base=None, insert_ok=False):
        self.inserts, self.updates, self.raison, self.insert_ok = [], [], raison_en_base, insert_ok

    def table(self, _t):
        sb = self

        class _Q:
            def __init__(self):
                self.op, self.champs, self.filtres = None, None, {}

            def insert(self, payload):
                self.op, self.champs = "insert", payload
                return self

            def update(self, champs):
                self.op, self.champs = "update", champs
                return self

            def eq(self, col, val):
                self.filtres[col] = val
                return self

            def in_(self, col, vals):
                self.filtres[col] = tuple(vals)
                return self

            def execute(self):
                if self.op == "insert":
                    if sb.insert_ok:
                        sb.inserts.append(self.champs)
                        return type("R", (), {"data": [{"id": 1}]})()
                    raise RuntimeError('duplicate key value violates unique constraint "signals_active_uniq"')
                voulues = self.filtres.get("shadow_reason")
                touche = voulues is None or sb.raison in voulues
                if touche:
                    sb.updates.append((self.champs, dict(self.filtres)))
                return type("R", (), {"data": [{"id": 1}] if touche else []})()
        return _Q()


def _pret():
    (g,) = eng._refus_a_persister(_emettre(1.685, 0.60)[1], [], [])
    return g


class TestSave:
    def test_linsert_porte_la_raison_pas_le_marqueur(self):
        sb = _SB(insert_ok=True)
        assert eng._save(sb, _pret()) is True
        (ins,) = sb.inserts
        assert ins["is_shadow"] is True and ins["shadow_reason"] == c.RAISON_SOUS_SEUIL
        assert eng._CLE_REFUS not in ins and ins["ouverture_cote"] == 1.685

    @pytest.mark.parametrize("raison_en_base", [None, "t_minus_2h", "plafond_edge",
                                                "basket_avant_effectifs"])
    def test_un_refus_ne_touche_jamais_une_ligne_dune_autre_nature(self, raison_en_base):
        """`None` = un vrai pari annoncé : son prix ne se réécrit pas avec un
        EV sous la barre. L'observation est abandonnée, sans erreur."""
        sb = _SB(raison_en_base=raison_en_base)
        assert eng._save(sb, _pret()) is True
        assert sb.updates == [] and sb.inserts == []

    @pytest.mark.parametrize("raison_en_base", c.RAISONS_REFUS_DE_JUSTESSE)
    def test_il_rafraichit_sa_propre_ligne_sans_la_promouvoir(self, raison_en_base):
        sb = _SB(raison_en_base=raison_en_base)
        assert eng._save(sb, _pret()) is True
        ((champs, filtres),) = sb.updates
        assert filtres["shadow_reason"] == tuple(c.RAISONS_REFUS_DE_JUSTESSE)
        assert "is_shadow" not in champs and "ouverture_cote" not in champs

    def test_un_autre_fantome_qui_arrive_sur_un_refus_le_reclasse(self):
        """Sinon la ligne resterait `sous_seuil` avec un prix au-dessus de la
        barre : comptée à tort par `ops.py justesse`, perdue pour la mesure
        de l'autre raison."""
        (vrai,), _ = _emettre(1.71, 0.60, cons=0.59)
        vrai["is_shadow"], vrai["shadow_reason"] = True, "t_minus_2h"

        class _SBRaison(_SB):
            """Rend la raison stockée, comme PostgREST."""
            def table(self, t):
                q = super().table(t)
                execute = q.execute

                def _execute():
                    r = execute()
                    if q.op == "update" and r.data:
                        r.data[0]["shadow_reason"] = self.raison
                    return r
                q.execute = _execute
                return q
        sb = _SBRaison(raison_en_base=c.RAISON_SOUS_SEUIL)
        assert eng._save(sb, vrai) is True
        reclasse = [(ch, f) for ch, f in sb.updates if ch == {"shadow_reason": "t_minus_2h"}]
        assert len(reclasse) == 1 and reclasse[0][1]["shadow_reason"] == tuple(c.RAISONS_REFUS_DE_JUSTESSE)

    def test_un_fantome_qui_rafraichit_sa_propre_ligne_ne_reclasse_rien(self):
        (vrai,), _ = _emettre(1.71, 0.60, cons=0.59)
        vrai["is_shadow"], vrai["shadow_reason"] = True, "t_minus_2h"
        sb = _SB(raison_en_base="t_minus_2h")
        assert eng._save(sb, vrai) is True
        assert len(sb.updates) == 1 and "shadow_reason" not in sb.updates[0][0]

    def test_revu_au_dessus_de_la_barre_il_est_promu(self):
        """Sinon l'index unique garderait fantôme un pari à envoyer : la
        mesure coûterait un vrai pari."""
        (vrai,), _ = _emettre(1.71, 0.60, cons=0.59)
        vrai["is_shadow"], vrai["shadow_reason"] = False, None
        sb = _SB(raison_en_base=c.RAISON_SOUS_SEUIL)
        assert eng._save(sb, vrai) is True
        promo = [ch for ch, f in sb.updates if f.get("shadow_reason")]
        assert promo == [{"is_shadow": False, "shadow_reason": None}]
        assert set(c.RAISONS_REFUS_DE_JUSTESSE) <= set(eng._RAISONS_PROMOUVABLES)


class TestArbitrage:
    def test_une_ligne_de_mesure_ne_tient_aucune_famille(self):
        (vrai,), _ = _emettre(1.71, 0.60, cons=0.59)                # Over 2.5 à envoyer
        for raison in c.RAISONS_REFUS_DE_JUSTESSE:
            actif = {"id": 9, "match_id": "m1", "market_key": "totals_under",
                     "selection_name": "Under 2.5", "match": "A vs B", "sport": "soccer",
                     "match_time": _dans(), "shadow_reason": raison}
            assert eng._arbitrer_familles([vrai], [], [actif], log) == [vrai], raison

    def test_un_vrai_actif_tient_toujours(self):
        (vrai,), _ = _emettre(1.71, 0.60, cons=0.59)
        actif = {"id": 9, "match_id": "m1", "market_key": "totals_under", "selection_name": "Under 2.5",
                 "match": "A vs B", "sport": "soccer", "match_time": _dans(), "shadow_reason": None}
        assert eng._arbitrer_familles([vrai], [], [actif], log) == []


class TestApprentissage:
    class _FSB:
        def __init__(self, lignes):
            self.lignes, self.selects = lignes, []

        def table(self, t):
            sb = self

            class _Q:
                def select(self, cols):
                    sb.selects.append(cols)
                    return self

                def in_(self, _col, ids):
                    self.ids = set(ids)
                    return self

                def execute(self):
                    data = [r for r in sb.lignes.get(t, []) if r["id"] in self.ids]
                    return type("R", (), {"data": data})()
            return _Q()

    def test_les_refus_de_justesse_sont_ecartes_de_toute_lecture(self):
        sb = self._FSB({"signals": [
            {"id": 1, "created_at": "2026-12-02T10:00:00+00:00", "shadow_reason": None},
            {"id": 2, "created_at": "2026-12-02T10:00:00+00:00", "shadow_reason": "sous_seuil"},
            {"id": 3, "created_at": "2026-12-02T10:00:00+00:00", "shadow_reason": "pire_cas"},
            {"id": 4, "created_at": "2026-12-02T10:00:00+00:00", "shadow_reason": "t_minus_2h"},
            {"id": 5, "created_at": "2026-12-02T10:00:00+00:00", "shadow_reason": "plafond_edge"}]})
        rows = ll._dater_par_signal(sb, [{"signal_id": i, "outcome": "WIN"} for i in (1, 2, 3, 4, 5)])
        assert [r["signal_id"] for r in rows] == [1, 4, 5]
        assert all(r["signal_created_at"] for r in rows)
        assert "shadow_reason" in sb.selects[0]

    def test_un_refus_de_justesse_nentre_jamais_au_ledger(self):
        """La VRAIE garde. Le ledger a des lecteurs qui ne connaissent pas la
        raison d'un fantôme — disjoncteurs de `risk_manager` (les 20 dernières
        lignes réglées), `sport_truth_metrics` du rapport hebdo, /performance.
        `_dater_par_signal` ci-dessus n'est qu'un second filet."""
        from core import db as core_db

        class _SBLedger:
            def __init__(self):
                self.ecrits = []

            def table(self, t):
                sb = self

                class _Q:
                    def insert(self, payload):
                        sb.ecrits.append((t, payload))
                        return self

                    def execute(self):
                        return type("R", (), {"data": [{"id": 1}]})()
                return _Q()
        sig = {"id": 7, "match": "A vs B", "sport": "soccer", "league": "L", "market_key": "totals_over",
               "selection_name": "Over 2.5", "xbet_odd": 1.685, "edge_pct": 1.1, "sharp_prob": 0.60,
               "is_shadow": True, "created_at": "2026-12-02T10:00:00+00:00",
               "match_time": "2026-12-02T15:00:00+00:00"}
        for raison in c.RAISONS_REFUS_DE_JUSTESSE:
            sb = _SBLedger()
            core_db.log_to_ledger(sb, {**sig, "shadow_reason": raison}, None, "WIN")
            assert sb.ecrits == [], raison
        for raison in (None, "t_minus_2h", "plafond_edge"):
            sb = _SBLedger()
            core_db.log_to_ledger(sb, {**sig, "shadow_reason": raison,
                                       "is_shadow": raison is not None}, None, "WIN")
            assert [t for t, _ in sb.ecrits] == ["ai_learning_ledger"], raison


class TestDepense:
    def test_un_refus_nouvre_aucune_exemption_de_cloture(self):
        """`_sports_with_imminent_signals` exempte du rythme les ligues d'un
        sport qui a un signal actif à moins de 4 h : une ligne de MESURE ne
        doit pas faire dépenser un crédit de plus."""
        lignes = [{"sport": "tennis", "shadow_reason": "sous_seuil"},
                  {"sport": "hockey", "shadow_reason": "pire_cas"},
                  {"sport": "soccer", "shadow_reason": None},
                  {"sport": "basketball", "shadow_reason": "t_minus_2h"}]

        class _SBSig:
            def table(self, _t):
                class _Q:
                    def select(self, cols):
                        assert "shadow_reason" in cols
                        return self

                    def eq(self, *_a):
                        return self
                    gte = lte = eq

                    def limit(self, _n):
                        return self

                    def execute(self):
                        return type("R", (), {"data": lignes})()
                return _Q()
        assert eng._sports_with_imminent_signals(_SBSig(), NOW) == {"soccer", "basketball"}


class TestContrat:
    def test_pourquoi_critere_et_revue_sont_ecrits(self):
        import inspect
        src = inspect.getsource(c)
        bloc = src[src.index("Refus de JUSTESSE"):src.index("REFUS_DE_JUSTESSE = True")]
        assert "150 réglés" in bloc and "2027-01-31" in bloc and "règle 10" in bloc
        assert c.REFUS_MARGE_PTS == 1.0 and 0 < c.REFUS_MAX_PAR_SCAN <= 4

    def test_les_refus_sont_ecrits_apres_les_vrais_paris(self):
        import inspect
        src = inspect.getsource(eng.run)
        assert src.index("if _save(sb, s):") < src.index("_refus_a_persister(")
        assert src.index("_REFUS_DU_SCAN.clear()") < src.index("_refus_a_persister(")
