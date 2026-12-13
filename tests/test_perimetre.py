"""
tests/test_perimetre.py — périmètre d'émission (2026-09-03, décision opérateur).

« Ligues sans sources fiables, artefacts et marchés morts à bannir ; garder
prix sharps réels avec liquidité et ligues réglables avec nos outils. »
Deux gardes DÉRIVÉES, aucune liste de ligues à la main :
  - MARCHÉ VIVANT : un match du Tier 2 n'entre que si un exchange confirme
    son prix sharp (`odds_exchange` ou `_exchange`) — la liquidité mesurée
    par core/matchbook.py ; le Tier 1 OddsAPI passe (Pinnacle réel) ;
  - RÉGLABLE : MLB statsapi (baseball), ou ESPN qui LISTE le match (à venir compris) ; sinon refus, ESPN muet
    compris (panne = refus, le tick suivant réessaie).
Chaque refus est loggé (tests/test_tier2_toujours.py).
"""
import logging

import run_engine as eng
from core import score_sources as ss


def _m(match="A FC vs B FC", sport="soccer", soft="odds-api.io", **extra):
    d = {"match": match, "home": match.split(" vs ")[0], "away": match.split(" vs ")[1],
         "sport": sport, "league": "L", "commence_time": "2026-09-04T18:00:00Z",
         "odds_pinnacle": {"1": 2.0, "X": 3.4, "2": 3.6}}
    if soft:
        d["_soft_source"] = soft
    d.update(extra)
    return d


def _ev(home, away, home_away=True):
    if home_away:
        comps = [{"homeAway": "home", "team": {"displayName": home}},
                 {"homeAway": "away", "team": {"displayName": away}}]
    else:
        comps = [{"athlete": {"displayName": home}}, {"athlete": {"displayName": away}}]
    return {"competitions": [{"competitors": comps, "status": {"type": {"state": "pre", "completed": False}}}]}


class TestMarcheVivant:
    def test_tier_1_passe(self):
        assert eng._marche_vivant(_m(soft=None)) is True

    def test_copie_pinnacle_sans_exchange_est_un_marche_mort(self):
        assert eng._marche_vivant(_m(soft="odds-api.io")) is False
        assert eng._marche_vivant(_m(soft="titan007")) is False

    def test_exchange_confirme_ou_bouche_trou_passe(self):
        assert eng._marche_vivant(_m(odds_exchange={"1": 2.0, "X": 3.4, "2": 3.6})) is True
        assert eng._marche_vivant(_m(_exchange="matchbook")) is True


class TestReglable:
    def test_le_baseball_est_reglable_par_construction(self):
        assert eng._reglable(_m(sport="baseball", soft="titan007"), {}) is True

    def test_plus_de_passe_droit_api_sports(self):
        # 2026-09-03 : api-sports retirée — un match qu'ESPN ne liste pas est
        # refusé, quelle que soit sa source soft.
        assert eng._reglable(_m(soft="api-sports/soccer"), {}) is False

    def test_espn_doit_lister_le_match(self):
        fx = {"soccer": [_ev("A FC", "B FC")]}
        assert eng._reglable(_m(), fx) is True
        assert eng._reglable(_m(match="C FC vs D FC"), fx) is False

    def test_espn_muet_ou_sport_sans_source_refuse(self):
        assert eng._reglable(_m(), {"soccer": []}) is False        # panne ESPN
        assert eng._reglable(_m(sport="tennis"), {"tennis": None}) is False
        assert eng._reglable(_m(sport="boxing"), {}) is False

    def test_mma_sapparie_sur_les_athletes_dans_les_deux_ordres(self):
        fx = {"mma": [_ev("Cam Nelson", "Ding Meng", home_away=False)]}
        assert eng._reglable(_m(match="Ding Meng vs Cam Nelson", sport="mma"), fx) is True


class TestFiltre:
    def test_une_requete_espn_par_sport_sur_la_fenetre_du_run(self, monkeypatch, caplog):
        appels = []
        def fake(sport, a, b):
            appels.append((sport, a, b)); return [_ev("A FC", "B FC")]
        monkeypatch.setattr(eng, "_fixtures_espn", fake)
        matches = [_m(_exchange="matchbook", commence_time="2026-09-04T18:00:00Z"),
                   _m(match="C FC vs D FC", _exchange="matchbook", commence_time="2026-09-05T10:00:00Z"),
                   _m(match="E FC vs F FC", soft="titan007"),                 # marché mort
                   _m(match="G vs H", sport="tennis", soft=None)]            # tier 1 mais irréglable
        with caplog.at_level(logging.INFO, logger="PREDATOR"):
            gardes = eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"))
        assert [g["match"] for g in gardes] == ["A FC vs B FC"]
        assert appels == [("soccer", "2026-09-04", "2026-09-05")] or ("tennis", "2026-09-04", "2026-09-04") in appels
        texte = caplog.text
        assert "MARCHÉ MORT | E FC vs F FC" in texte
        assert "NON RÉGLABLE | C FC vs D FC" in texte and "NON RÉGLABLE | G vs H" in texte
        assert "PÉRIMÈTRE | 4 matchs → 3 marchés vivants → 1 réglables" in texte

    def test_une_panne_espn_ne_fait_pas_tomber_le_run(self, monkeypatch, caplog):
        def boom(sport, a, b):
            raise RuntimeError("réseau")
        monkeypatch.setattr(eng, "_fixtures_espn", boom)
        with caplog.at_level(logging.INFO, logger="PREDATOR"):
            assert eng._filtrer_perimetre([_m(_exchange="matchbook")], logging.getLogger("PREDATOR")) == []
        assert "ESPN muet" in caplog.text

    def test_le_filtre_precede_la_photographie_du_slate(self):
        import inspect
        src = inspect.getsource(eng.run)
        assert src.index("_filtrer_perimetre(matches, log, _ligues_exclues(sb), sb=sb)") < src.index('_set_cached(sb, "cache_soft_slate"')


class TestMesureLiveScore:
    """LiveScore est passé de MESURE à DÉCISION le 2026-09-21.

    Du 09-10 au 09-21 on COMPTAIT ce qu'ESPN refusait et que LiveScore
    réglerait, sans rien émettre de plus — décision opérateur en attente.
    Mesuré le 21/09 sur 8 scans standard : 23 des 54 marchés vivants écartés
    « ligue non couverte » (43 %), LiveScore en connaissait 21 sur 21 — la
    TOTALITÉ. Ces matchs étaient jetés AVANT d'être valorisés. L'opérateur a
    tranché : élargir. Coût en requêtes : ZÉRO, l'appel avait déjà lieu pour
    la mesure. Revue le 2026-10-19 sur le taux de résolution des ligues
    admises — « LiveScore connaît » n'est PAS « LiveScore règle »."""

    def test_un_match_connu_de_livescore_est_desormais_ADMIS(self, monkeypatch, caplog):
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [_ev("X", "Y")])
        vus = []
        monkeypatch.setattr(eng, "_livescore_connait",
                            lambda m, s, d: vus.append((m, s, d)) or m.startswith("A FC"))
        matches = [_m(_exchange="matchbook"), _m(match="C FC vs D FC", _exchange="matchbook")]
        with caplog.at_level(logging.INFO, logger="PREDATOR"):
            gardes = eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"))
        assert [g["match"] for g in gardes] == ["A FC vs B FC"]
        assert vus == [("A FC vs B FC", "soccer", "2026-09-04"), ("C FC vs D FC", "soccer", "2026-09-04")]
        assert "RÉGLABLE VIA LIVESCORE | A FC vs B FC" in caplog.text
        assert "NON RÉGLABLE | C FC vs D FC" in caplog.text
        assert "1 match(s) admis GRÂCE à LiveScore" in caplog.text

    def test_l_interrupteur_meta_coupe_l_elargissement(self, monkeypatch, caplog):
        """Précédent `meta.betfair_suspendu` : l'opérateur doit pouvoir couper
        sans déploiement, et on revient EXACTEMENT au comportement de mesure."""
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [_ev("X", "Y")])
        monkeypatch.setattr(eng, "_livescore_connait", lambda m, s, d: m.startswith("A FC"))
        monkeypatch.setattr(eng, "_meta_get",
                            lambda sb, key: "off" if key == eng.PERIMETRE_LIVESCORE_META_KEY else None)
        matches = [_m(_exchange="matchbook"), _m(match="C FC vs D FC", _exchange="matchbook")]
        with caplog.at_level(logging.INFO, logger="PREDATOR"):
            gardes = eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), sb=object())
        assert gardes == [], "coupé, l'élargissement ne doit rien laisser passer"
        assert "LiveScore le connaît" in caplog.text
        assert "coupé par l'opérateur" in caplog.text

    def test_le_suffixe_livescore_ne_scinde_pas_la_categorie(self, monkeypatch, caplog):
        """Bug attrapé le 2026-09-21 en écrivant l'élargissement : le suffixe
        « — LiveScore le connaît » était ajouté à `raison` AVANT le comptage,
        donc `_RAISON_NON_COUVERTE` se scindait en deux clés et `non_couverts`
        retombait à 0 — l'alerte repartait désigner ESPN, exactement le défaut
        qu'on venait de corriger. Le suffixe est un libellé de LOG, jamais une
        catégorie."""
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [_ev("X", "Y")])
        monkeypatch.setattr(eng, "_livescore_connait", lambda m, s, d: m.startswith("A FC"))
        monkeypatch.setattr(eng, "_meta_get", lambda sb, key: "off")
        matches = [_m(_exchange="matchbook"), _m(match="C FC vs D FC", _exchange="matchbook")]
        with caplog.at_level(logging.INFO, logger="PREDATOR"):
            eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), sb=object())
        # 2 écartés dans UNE seule catégorie, pas deux
        assert "LiveScore connaît 1 des 2 matchs écartés" in caplog.text
        assert "LiveScore le connaît" in caplog.text        # le libellé survit au log

    def test_actif_par_defaut_et_sur_panne_de_lecture(self, monkeypatch):
        """On ne restreint pas le périmètre sur une panne de lecture meta : on
        le restreint sur une DÉCISION."""
        assert eng._perimetre_livescore_actif(None) is True
        monkeypatch.setattr(eng, "_meta_get", lambda sb, key: None)
        assert eng._perimetre_livescore_actif(object()) is True
        for valeur in ("off", "OFF", " 0 ", "false", "non"):
            monkeypatch.setattr(eng, "_meta_get", lambda sb, key, v=valeur: v)
            assert eng._perimetre_livescore_actif(object()) is False
        monkeypatch.setattr(eng, "_meta_get", lambda sb, key: "on")
        assert eng._perimetre_livescore_actif(object()) is True

    def test_le_budget_et_le_critere_de_retrait_sont_dates(self):
        """Règle 13 : un élargissement de périmètre porte son budget chiffré et
        sa date de retrait, dans le MÊME commit."""
        import inspect
        src = inspect.getsource(eng)
        bloc = src[src.index("Périmètre élargi à LiveScore"):][:2600]
        assert "ZÉRO requête supplémentaire" in bloc
        assert "2026-10-19" in bloc
        assert "resolution_rate" in bloc

    def test_livescore_connait_apparie_les_deux_camps(self, monkeypatch):
        rows = [{"home": ["A FC"], "away": ["B FC"], "status": "ns"},
                {"home": ["A FC"], "away": ["Z FC"], "status": "ft"}]
        monkeypatch.setattr(ss, "_livescore_du_jour", lambda seg, jour: rows)
        assert ss.livescore_connait("A FC vs B FC", "soccer", "2026-09-10T18:00:00Z")
        assert not ss.livescore_connait("A FC vs C FC", "soccer", "2026-09-10")
        assert not ss.livescore_connait("A FC vs B FC", "basketball", "2026-09-10")   # hors LiveScore
        assert not ss.livescore_connait("A FC vs B FC", "soccer", "")


class TestAlertePerimetre:
    """Le chien de garde voit la cadence, pas le contenu : 27 h de scans
    verts à 0-4 réglables le 09-10. Un run qui écarte plus de la moitié de
    ses marchés vivants prévient Telegram, une fois par TTL."""

    def _capture(self, monkeypatch):
        envois = []
        monkeypatch.setattr(eng, "_alert_once", lambda sb, key, text, **k: envois.append((key, text)) or True)
        return envois

    def test_espn_muet_declenche_l_alerte(self, monkeypatch, caplog):
        envois = self._capture(monkeypatch)
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [])
        matches = [_m(match=f"T{i} FC vs U{i} FC", _exchange="matchbook") for i in range(6)]
        with caplog.at_level(logging.WARNING, logger="PREDATOR"):
            assert eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), sb=object()) == []
        assert [k for k, _ in envois] == ["alert_perimetre"]
        assert "0/6" in envois[0][1] and "ESPN muet" in envois[0][1]
        assert "alerte Telegram" in caplog.text

    def test_pas_d_alerte_quand_la_majorite_passe(self, monkeypatch):
        envois = self._capture(monkeypatch)
        monkeypatch.setattr(eng, "_fixtures_espn",
                            lambda s, a, b: [_ev(f"T{i} FC", f"U{i} FC") for i in range(4)])
        matches = [_m(match=f"T{i} FC vs U{i} FC", _exchange="matchbook") for i in range(6)]
        gardes = eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), sb=object())
        assert len(gardes) == 4 and envois == []

    def test_muet_sans_supabase_et_sous_le_plancher(self, monkeypatch):
        envois = self._capture(monkeypatch)
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [])
        eng._filtrer_perimetre([_m(_exchange="matchbook")] * 6, logging.getLogger("PREDATOR"))
        eng._filtrer_perimetre([_m(_exchange="matchbook")] * 3, logging.getLogger("PREDATOR"), sb=object())
        assert envois == []

    def test_l_alerte_ne_designe_pas_espn_quand_livescore_couvre_tout(self, monkeypatch):
        """2026-09-21 — le texte envoyait vérifier ESPN dans TOUS les cas, y
        compris quand le log juste au-dessus disait « LiveScore connaît 5 des
        5 ». Mesuré sur 8 scans standard ce jour-là : 23 marchés écartés sur
        54 vivants, LiveScore en connaissait 21 sur 21. Ce n'est pas une panne
        ESPN, c'est `_reglable` (« ESPN liste-t-il ce match ? ») plus strict
        que le règlement, qui lit LiveScore depuis le 2026-09-05. L'alerte a
        coûté un aller-retour de diagnostic vers le mauvais endroit."""
        envois = self._capture(monkeypatch)
        # ESPN RÉPOND (il liste un match) : pas de panne. Les autres sont
        # simplement hors de sa couverture, et LiveScore les connaît tous.
        # Depuis l'élargissement du 21/09 ce cas ne se produit plus qu'avec
        # l'interrupteur COUPÉ — sinon ces matchs sont admis, pas écartés.
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [_ev("T0 FC", "U0 FC")])
        monkeypatch.setattr(eng, "_livescore_connait", lambda *a, **k: True)
        monkeypatch.setattr(eng, "_meta_get", lambda sb, key: "off")
        matches = [_m(match=f"T{i} FC vs U{i} FC", _exchange="matchbook") for i in range(6)]
        eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), sb=object())
        assert len(envois) == 1
        texte = envois[0][1]
        assert "1/6" in texte
        assert "PAS une panne ESPN" in texte
        assert "décision opérateur" in texte
        assert "relais resté posé" not in texte, "ne plus envoyer vers le mauvais incident"

    def test_les_jeunes_ne_comptent_pas_dans_le_ratio(self, monkeypatch, caplog):
        """2026-11-10 21:15 — qualifs Euro U19 : 44/90 réglables, alerte
        Telegram, dont 16 U19 écartées PAR DÉCISION OPÉRATEUR (09-08). Une
        exclusion volontaire n'est pas un trou de couverture : sans elles,
        44/74, sous le seuil. Elles restent loggées NON RÉGLABLE."""
        envois = self._capture(monkeypatch)
        monkeypatch.setattr(eng, "_fixtures_espn",
                            lambda s, a, b: [_ev(f"T{i} FC", f"U{i} FC") for i in range(3)])
        monkeypatch.setattr(eng, "_livescore_connait", lambda *a, **k: False)
        reglables = [_m(match=f"T{i} FC vs U{i} FC", _exchange="matchbook") for i in range(3)]
        trous = [_m(match=f"X{i} FC vs Y{i} FC", _exchange="matchbook") for i in range(2)]
        jeunes = [_m(match=f"J{i} U19 vs K{i} U19", league="International Youth - U19 Euro",
                     _exchange="matchbook") for i in range(5)]
        with caplog.at_level(logging.INFO, logger="PREDATOR"):
            gardes = eng._filtrer_perimetre(reglables + trous + jeunes,
                                            logging.getLogger("PREDATOR"), sb=object())
        assert len(gardes) == 3
        assert envois == [], "3/5 hors jeunes : pas d'alerte (5/10 écartés avec elles)"
        assert caplog.text.count("ligue de jeunes") == 5, "chaque refus reste loggé"
        # Un vrai trou de couverture alerte toujours, et sans citer les jeunes
        trous = [_m(match=f"X{i} FC vs Y{i} FC", _exchange="matchbook") for i in range(4)]
        eng._filtrer_perimetre(reglables + trous + jeunes, logging.getLogger("PREDATOR"), sb=object())
        assert len(envois) == 1
        assert "3/7" in envois[0][1] and "jeunes" not in envois[0][1]

    def test_l_elargissement_actif_eteint_l_alerte(self, monkeypatch):
        """Conséquence directe de l'élargissement : ce qui déclenchait l'alerte
        le 21/09 (5/8 écartés, tous connus de LiveScore) devient une journée
        normale — les matchs sont admis au lieu d'être jetés."""
        envois = self._capture(monkeypatch)
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [_ev("T0 FC", "U0 FC")])
        monkeypatch.setattr(eng, "_livescore_connait", lambda *a, **k: True)
        matches = [_m(match=f"T{i} FC vs U{i} FC", _exchange="matchbook") for i in range(6)]
        gardes = eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), sb=object())
        assert len(gardes) == 6, "tous admis : 1 par ESPN, 5 par LiveScore"
        assert envois == [], "plus rien à signaler"

    def test_l_alerte_designe_espn_quand_livescore_ne_couvre_pas(self, monkeypatch):
        """L'inverse doit rester vrai : si LiveScore ne connaît pas les
        écartés, c'est bien vers ESPN qu'il faut envoyer."""
        envois = self._capture(monkeypatch)
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [_ev("T0 FC", "U0 FC")])
        monkeypatch.setattr(eng, "_livescore_connait", lambda *a, **k: False)
        matches = [_m(match=f"T{i} FC vs U{i} FC", _exchange="matchbook") for i in range(6)]
        eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), sb=object())
        texte = envois[0][1]
        assert "relais resté posé" in texte and "n'en connaît que 0 sur 5" in texte

    def test_le_texte_ne_change_pas_la_condition_de_declenchement(self, monkeypatch):
        """La correction du 2026-09-21 touche le TEXTE, jamais le seuil : une
        majorité qui passe ne doit toujours rien envoyer, LiveScore ou pas."""
        envois = self._capture(monkeypatch)
        monkeypatch.setattr(eng, "_livescore_connait", lambda *a, **k: True)
        monkeypatch.setattr(eng, "_meta_get", lambda sb, key: "off")   # élargissement coupé
        monkeypatch.setattr(eng, "_fixtures_espn",
                            lambda s, a, b: [_ev(f"T{i} FC", f"U{i} FC") for i in range(4)])
        matches = [_m(match=f"T{i} FC vs U{i} FC", _exchange="matchbook") for i in range(6)]
        assert len(eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), sb=object())) == 4
        assert envois == []


class TestESPNFixtures:
    def test_fixtures_espn_un_jour_par_requete_sans_doublon(self, monkeypatch):
        """Un jour par requête (la plage est refusée depuis le 2026-09-15) et
        le même événement rendu par deux jours ne compte qu'une fois."""
        appels = []
        def fake(url, bucket, budget, source=None):
            # ESPN date au fuseau américain : le même événement (même id)
            # ressort sur deux jours voisins.
            appels.append(url); return {"events": [dict(_ev("A FC", "B FC"), id="e1")]}
        monkeypatch.setattr(ss, "_get_json", fake)
        ss.reset_cache()
        evs = ss.fixtures_espn("soccer", "2026-09-04", "2026-09-05")
        assert [u.split("dates=")[1] for u in appels] == [
            "20260903&limit=1000", "20260904&limit=1000",
            "20260905&limit=1000", "20260906&limit=1000"]
        assert len(evs) == 1                          # dédoublonné par id
        assert ss.fixtures_espn("boxing", "2026-09-04", "2026-09-05") is None
        assert ss.fixture_connue("A FC vs B FC", evs) and not ss.fixture_connue("X vs Y", evs)

    def test_les_fixtures_dun_sport_regle_hors_espn_ne_sont_pas_payees(self):
        """Le baseball se règle par MLB statsapi : le périmètre l'accepte sans
        fixtures ESPN, et le scan ne dépense rien pour lui."""
        assert eng._reglable({"sport": "baseball", "match": "Cubs vs Mets"}, {}) is True
        assert "baseball" in ss.SPORTS_SANS_ESPN

    def test_combat_mma_regle_par_le_vainqueur(self, monkeypatch):
        ev = {"id": "card", "competitions": [
            {"status": {"type": {"state": "post", "completed": True, "name": "STATUS_FINAL"}},
             "competitors": [{"athlete": {"displayName": "Ding Meng"}, "winner": False},
                             {"athlete": {"displayName": "Cam Nelson"}, "winner": True}]},
            {"status": {"type": {"state": "post", "completed": True, "name": "STATUS_FINAL"}},
             "competitors": [{"athlete": {"displayName": "A B"}, "winner": True},
                             {"athlete": {"displayName": "C D"}, "winner": False}]}]}
        monkeypatch.setattr(ss, "_get_json", lambda *a, **k: {"events": [ev]})
        ss.reset_cache()
        r = ss.result_from_espn("Ding Meng vs Cam Nelson", "mma", "2026-08-30")
        assert (r["home_score"], r["away_score"]) == (0, 1)
        ss.reset_cache()
        r = ss.result_from_espn("Cam Nelson vs Ding Meng", "mma", "2026-08-30")
        assert (r["home_score"], r["away_score"]) == (1, 0)

    def test_combat_sans_vainqueur_ne_regle_pas(self, monkeypatch):
        ev = {"id": "card", "competitions": [
            {"status": {"type": {"state": "post", "completed": True, "name": "STATUS_FINAL"}},
             "competitors": [{"athlete": {"displayName": "Ding Meng"}, "winner": False},
                             {"athlete": {"displayName": "Cam Nelson"}, "winner": False}]}]}
        monkeypatch.setattr(ss, "_get_json", lambda *a, **k: {"events": [ev]})
        ss.reset_cache()
        assert ss.result_from_espn("Ding Meng vs Cam Nelson", "mma", "2026-08-30") is None


class TestDepenseSurSportsReglables:
    def test_sports_reglables_derives_des_voies_de_reglement(self):
        r = ss.sports_reglables()
        assert {"soccer", "basketball", "baseball", "hockey", "mma", "americanfootball", "tennis"} <= r
        assert "boxing" not in r and "darts" not in r

    def test_la_politique_de_depense_ne_paie_pas_un_sport_non_reglable(self):
        from datetime import datetime, timezone
        from core.scan_windows import SpendPolicy
        p = SpendPolicy(lambda _k: None, lambda _k: None, allowance=240,
                        reglables={"soccer", "basketball"})
        now = datetime(2026, 9, 3, 16, 0, tzinfo=timezone.utc)
        ok, why = p.allow("tennis_atp_us_open", "tennis", now, 2000, cost=3)
        assert not ok and "non réglable" in why and p.engaged == 0
        assert p.skipped and p.skipped[0][0] == "tennis_atp_us_open"
        assert p.allow("soccer_epl", "soccer", now, 2000, cost=3)[0]

    def test_build_spend_policy_derive_les_non_reglables(self, monkeypatch):
        from datetime import datetime, timezone
        from tests.test_engine_circuit_breaker import FakeSB
        monkeypatch.setattr(eng, "_odds_pool_total_remaining", lambda: 2400)
        monkeypatch.setattr(eng, "_sports_with_imminent_signals", lambda _sb, _now: set())
        pol = eng._build_spend_policy(FakeSB(), datetime.now(timezone.utc))
        assert pol.reglables == set(ss.sports_reglables())
        assert "boxing" not in pol.reglables
        assert {"soccer", "mma", "tennis"} <= pol.reglables


class TestCouvertureTolerante:
    """Faux négatif mesuré le 2026-09-03 : ESPN anglicise (« FC Cologne »)
    et accentue (« Tepatitlán ») ; le test de COUVERTURE accepte un seul nom
    strict, accents repliés — le RÈGLEMENT, lui, exige toujours les deux.

    L'exemple d'origine était « 1. FC Köln » vs « FC Cologne », un camp que
    le règlement ne savait PAS apparier — et qui a laissé Hamburger SV vs
    1. FC Köln sans règlement le 2026-09-19. Depuis, les exonymes de villes
    sont traduits (tests/test_exonymes.py) : la démonstration passe par un
    camp réellement absent, la règle testée ne change pas."""

    def test_un_seul_nom_suffit_a_la_couverture(self):
        evs = [_ev("VfB Stuttgart", "Bayer Leverkusen")]
        assert ss.fixture_connue("VfB Stuttgart vs Borussia Dortmund", evs) is True
        assert ss.fixture_connue("VfB Stuttgart vs Borussia Dortmund", evs, min_sides=2) is False
        assert ss.fixture_connue("Bayern vs Dortmund", evs) is False
        # L'exonyme, lui, compte bien pour DEUX camps désormais.
        assert ss.fixture_connue("VfB Stuttgart vs 1. FC Köln",
                                 [_ev("VfB Stuttgart", "FC Cologne")], min_sides=2) is True

    def test_les_accents_sont_replies(self):
        evs = [_ev("Tepatitlán FC", "Dorados de Sinaloa")]
        assert ss.fixture_connue("Tepatitlan de Morelos vs CSyD Dorados de Sinaloa", evs) is True
        assert ss._fold("Tepatitlán") == "tepatitlan"

    def test_le_reglement_exige_toujours_les_deux_noms(self, monkeypatch):
        ev = {"id": "e1", "competitions": [{"status": {"type": {"state": "post", "completed": True, "name": "STATUS_FINAL"}},
              "competitors": [{"homeAway": "home", "score": "2", "team": {"displayName": "VfB Stuttgart"}},
                              {"homeAway": "away", "score": "1", "team": {"displayName": "Bayer Leverkusen"}}]}]}
        monkeypatch.setattr(ss, "_get_json", lambda *a, **k: {"events": [ev]})
        ss.reset_cache()
        assert ss.result_from_espn("VfB Stuttgart vs Borussia Dortmund", "soccer", "2026-09-04") is None
        ss.reset_cache()
        r = ss.result_from_espn("VfB Stuttgart vs Bayer Leverkusen", "soccer", "2026-09-04")
        assert r and (r["home_score"], r["away_score"]) == (2, 1)

    def test_la_garde_reglable_utilise_la_couverture_tolerante(self):
        fx = {"soccer": [_ev("VfB Stuttgart", "FC Cologne")]}
        assert eng._reglable(_m(match="VfB Stuttgart vs 1. FC Köln"), fx) is True


class TestTennisESPN:
    """Le scoreboard tennis rend le TOURNOI entier (groupings) quelle que soit
    la date : seuls les matchs datés dans la fenêtre comptent, un match rendu
    par atp ET wta ne compte qu'une fois, et le vainqueur règle 1-0."""

    def _tournoi(self):
        def comp(cid, date, a, b, winner_a):
            return {"id": cid, "date": date, "status": {"type": {"state": "post", "completed": True, "name": "STATUS_FINAL"}},
                    "competitors": [{"athlete": {"displayName": a}, "winner": winner_a},
                                    {"athlete": {"displayName": b}, "winner": not winner_a}]}
        return {"id": "usopen", "date": "2026-08-24T04:00Z", "groupings": [
            {"grouping": {"displayName": "Men's Singles"}, "competitions": [
                comp("m1", "2026-09-02T15:00Z", "Botic van de Zandschulp", "Alex de Minaur", False),
                comp("m2", "2026-08-24T15:05Z", "Botic van de Zandschulp", "Jacob Fearnley", True)]},
            {"grouping": {"displayName": "Women's Singles"}, "competitions": [
                comp("w1", "2026-09-02T16:00Z", "Clara Burel", "Ma YeXin", True)]}]}

    def test_seuls_les_matchs_dans_la_fenetre_comptent(self, monkeypatch):
        monkeypatch.setattr(ss, "_get_json", lambda *a, **k: {"events": [self._tournoi()]})
        ss.reset_cache()
        r = ss.result_from_espn("Botic van de Zandschulp vs Alex de Minaur", "tennis", "2026-09-02")
        assert r and (r["home_score"], r["away_score"]) == (0, 1)
        # le match du 24 août (hors fenêtre) n'est pas vu : pas de second candidat
        ss.reset_cache()
        assert ss.result_from_espn("Botic van de Zandschulp vs Jacob Fearnley", "tennis", "2026-09-02") is None

    def test_atp_et_wta_rendent_le_meme_tournoi_sans_doublon(self, monkeypatch):
        appels = []
        def fake(url, bucket, budget, source=None):
            appels.append(url); return {"events": [self._tournoi()]}
        monkeypatch.setattr(ss, "_get_json", fake)
        ss.reset_cache()
        r = ss.result_from_espn("Clara Burel vs Ma YeXin", "tennis", "2026-09-02")
        assert r and (r["home_score"], r["away_score"]) == (1, 0)
        # atp + wta interrogés, UN JOUR À LA FOIS (3 jours de fenêtre — le
        # scoreboard tennis ne rend rien sur une plage, mesuré le 2026-09-05),
        # un seul candidat retenu malgré les six réponses identiques
        assert len(appels) == 6 and all("-" not in u.split("dates=")[1][:17] for u in appels)

    def test_le_tennis_est_reglable_et_paye(self):
        assert "tennis" in ss.sports_reglables()
        fx = {"tennis": [self._tournoi()]}
        # fixtures_espn borne déjà à la fenêtre ; ici on vérifie la couverture
        assert eng._reglable(_m(match="Clara Burel vs Ma YeXin", sport="tennis", soft=None), fx) is True


class TestLiguesExcluesParLOperateur:
    """`meta.perimetre_ligues_exclues` (2026-09-08) : des MOTIFS de libellé,
    parce que la même ligue arrive sous trois libellés selon la source et
    que `league_key` (exact) n'en reconnaît aucun."""
    MOTIFS = ("primera lpf", "liga profesional argentina", "primera division - argentina")

    def test_le_motif_replie_accents_et_phase(self):
        from core.source_adapter import ligue_exclue
        assert ligue_exclue("Primera División - Argentina", self.MOTIFS) == "primera division - argentina"
        assert ligue_exclue("Argentina - Primera LPF, Clausura", self.MOTIFS) == "primera lpf"
        assert ligue_exclue("Liga Profesional Argentina", self.MOTIFS) == "liga profesional argentina"
        # Une autre ligue argentine n'est PAS visée par ces motifs.
        assert ligue_exclue("Argentina - Primera B Metropolitana", self.MOTIFS) == ""
        assert ligue_exclue("Germany - Bundesliga", self.MOTIFS) == ""
        assert ligue_exclue("", self.MOTIFS) == "" and ligue_exclue("Argentina - Primera LPF", ()) == ""
        assert ligue_exclue("Argentina - Primera LPF", ("", "  ")) == ""

    def test_la_cle_meta_se_lit_en_motifs(self):
        class _Q:
            def __init__(self, v): self.v = v
            def select(self, *a): return self
            def eq(self, *a): return self
            def maybe_single(self): return self
            def execute(self):
                class R: data = {"value": self.v}
                return R()
        class _SB:
            def __init__(self, v): self.v = v
            def table(self, name): return _Q(self.v)
        assert eng._ligues_exclues(_SB("primera lpf; liga profesional argentina\nwnba")) == \
            ("primera lpf", "liga profesional argentina", "wnba")
        assert eng._ligues_exclues(_SB("")) == () and eng._ligues_exclues(None) == ()

    def test_le_filtre_ecarte_avant_toute_requete_et_loggue(self, monkeypatch, caplog):
        appels = []
        def fake(sport, a, b):
            appels.append(sport); return [_ev("A FC", "B FC")]
        monkeypatch.setattr(eng, "_fixtures_espn", fake)
        matches = [_m(_exchange="matchbook"),
                   _m(match="Boca Juniors vs River Plate", _exchange="matchbook",
                      league="Argentina - Primera LPF, Clausura")]
        with caplog.at_level(logging.INFO, logger="PREDATOR"):
            gardes = eng._filtrer_perimetre(matches, logging.getLogger("PREDATOR"), self.MOTIFS)
        assert [g["match"] for g in gardes] == ["A FC vs B FC"]
        assert "HORS PÉRIMÈTRE | Boca Juniors vs River Plate" in caplog.text
        assert "PÉRIMÈTRE | 1 match(s) en ligue exclue par l'opérateur" in caplog.text
        assert appels == ["soccer"]

    def test_sans_motif_rien_ne_change(self, monkeypatch):
        monkeypatch.setattr(eng, "_fixtures_espn", lambda s, a, b: [_ev("A FC", "B FC")])
        assert len(eng._filtrer_perimetre([_m(_exchange="matchbook")], logging.getLogger("PREDATOR"))) == 1

    def test_le_point_dappel_passe_la_cle_meta(self):
        import inspect
        src = inspect.getsource(eng)
        assert "_filtrer_perimetre(matches, log, _ligues_exclues(sb), sb=sb)" in src
