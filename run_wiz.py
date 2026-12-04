"""
run_wiz.py — Wiz : étudie les paris ENVOYÉS et écrit leur couleur dans `wiz_avis`.

Lancé par le job `wiz` de .github/workflows/closing_line.yml (toutes les
20 min, hors du verrou d'écriture des paris, `continue-on-error`). À la main :

    python run_wiz.py             # étudie et écrit
    python run_wiz.py --a-blanc   # étudie, affiche, n'écrit AUCUN avis

CE QU'IL LIT : les paris actifs, envoyés (pas les fantômes), d'un sport de
`constants.WIZ_SPORTS`, dont le match n'a pas commencé — par les colonnes de
`COLONNES_SIGNAL`, celles du coupon. Ni l'avantage calculé par le pipeline ni
sa probabilité de référence ne sont demandés à la base : l'avis ne peut pas
les répéter (gardien : tests/test_wiz_run.py).

CE QU'IL ÉCRIT : la table `wiz_avis`, et elle seule (plus les compteurs de
requêtes de `daily_quota`). Jamais `signals`, jamais le ledger.

  - un match est étudié UNE fois par run, ses paris partagent les faits ;
  - une couleur posée est FIGÉE (on ne récrit que les lignes sans couleur) :
    l'avis se mesure contre le résultat, pas un avis retouché après coup ;
  - elle n'est PAS posée tant qu'une source qui pèse a été muette ce run et
    qu'il reste un essai avant le coup d'envoi (`a_figer`) : une panne d'un
    soir ne fige pas un avis rendu sur des faits incomplets ;
  - un pari resté sans couleur est réétudié après WIZ_REESSAI_H, une dernière
    fois dans l'heure qui précède le match (WIZ_FINAL_MIN), et à chaque run
    de cette heure si une source qui pèse était muette (`essai_du`) ;
  - au plus WIZ_MATCHS_PAR_RUN matchs et WIZ_BUDGET_S secondes par run, les
    coups d'envoi les plus proches d'abord.

FIN DE RUN (esprit de core/run_contract.py) : des paris étudiés, des sources
qui ont répondu, et pas UNE ligne écrite = échec, pas un run vert.
"""
from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timedelta, timezone

from core import constants as C
from core import wiz_engine, wiz_sources, wiz_view

log = logging.getLogger("PREDATOR.wiz")

# Le coupon, rien d'autre. Ajouter ici une colonne de jugement du pipeline
# ferait de Wiz un écho du signal.
COLONNES_SIGNAL = "id, match, sport, league, market_key, selection_name, xbet_odd, match_time"
TABLE = "wiz_avis"
MIGRATION = "sql/migrate_v10_27_wiz_avis.sql"
# Les sources dont les faits PÈSENT (absents recoupés, modèle tiers). ESPN ne
# donne que des faits neutres : sa panne ne retarde pas un avis.
SOURCES_QUI_PESENT = ("365scores", "livescore", "bsd")


# ── briques pures ─────────────────────────────────────────────────────────

def heure_utc(texte) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(texte).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def cle_du_match(sig: dict) -> tuple:
    """Deux paris du même match partagent leurs faits : même affiche, même
    jour de coup d'envoi."""
    return (str(sig.get("sport") or "").lower(), str(sig.get("match") or "").strip().lower(),
            str(sig.get("match_time") or "")[:10])


def candidats(signaux: list, maintenant: datetime) -> list:
    """Les paris que Wiz PEUT étudier : sport couvert, match à venir. C'est
    pour eux seuls qu'on lit `wiz_avis` (avant le 2026-12-04, la lecture
    partait avec les identifiants de tous les paris actifs, tous sports)."""
    return [sig for sig in signaux
            if str(sig.get("sport") or "").lower() in C.WIZ_SPORTS
            and (heure_utc(sig.get("match_time")) or maintenant) > maintenant]


def essai_du(vu: datetime | None, debut: datetime | None, maintenant: datetime,
             muette: bool = False) -> bool:
    """Un pari resté sans couleur doit-il être réétudié ce run ?
      · oui après WIZ_REESSAI_H ;
      · dans la dernière heure avant le coup d'envoi (WIZ_FINAL_MIN) : UN
        dernier essai — la grille de 3 h seule le manquait (2026-12-04 :
        Galatasaray étudié à 13:51:16, run de 16:50 à 30 s des 3 h, suivant
        après le coup d'envoi) ;
      · et à chaque run de cette dernière heure si une source qui pèse était
        MUETTE au dernier essai (panne : elle peut revenir), sans jamais deux
        essais à moins de WIZ_FINAL_PAS_MIN.
    Pas plus : mesuré le même jour, des absents que LiveScore ne publie pas
    à T-3h ne viennent pas davantage avec la composition — relire trois
    fois la dernière heure ne coûtait que des requêtes."""
    if vu is None:
        return True
    depuis = maintenant - vu
    if depuis >= timedelta(hours=C.WIZ_REESSAI_H):
        return True
    if debut is None or debut - maintenant > timedelta(minutes=C.WIZ_FINAL_MIN):
        return False
    if muette:
        return depuis >= timedelta(minutes=C.WIZ_FINAL_PAS_MIN)
    return vu < debut - timedelta(minutes=C.WIZ_FINAL_MIN)


def reste_un_essai(debut: datetime | None, maintenant: datetime) -> bool:
    """Un autre run étudiera-t-il encore ce match avant son coup d'envoi ?
    Oui tant qu'il reste plus de deux pas (30 min) : la dernière heure est
    relue à chaque run, et un run passe toutes les 20 min."""
    return debut is not None and debut - maintenant > timedelta(minutes=2 * C.WIZ_FINAL_PAS_MIN)


def a_etudier(signaux: list, existants: dict, maintenant: datetime) -> list:
    """Les paris à étudier ce run : sport couvert, match À VENIR, et soit
    jamais étudiés, soit restés sans couleur et dus pour un essai
    (`essai_du`). Une couleur posée ne se réétudie jamais. Coups d'envoi
    proches d'abord."""
    retenus = []
    for sig in candidats(signaux, maintenant):
        debut = heure_utc(sig.get("match_time"))
        deja = existants.get(sig.get("id"))
        if deja:
            if deja.get("couleur"):
                continue
            etats = deja.get("sources") if isinstance(deja.get("sources"), dict) else {}
            muette = any(etats.get(s) == wiz_sources.MUETTE for s in SOURCES_QUI_PESENT)
            if not essai_du(heure_utc(deja.get("etudie_at")), debut, maintenant, muette):
                continue
        retenus.append((debut, sig))
    return [sig for _, sig in sorted(retenus, key=lambda x: (x[0], x[1].get("id") or 0))]


def a_figer(avis: dict, etats: dict, debut: datetime | None, maintenant: datetime) -> bool:
    """La couleur de cet avis peut-elle être POSÉE (donc figée) ? Non si une
    source qui pèse a été muette ce run ET qu'il reste un essai avant le coup
    d'envoi (`reste_un_essai`) : le pari reste sans couleur et sera
    réétudié. Au dernier essai, l'avis sort avec ce qui a été lu — le
    moteur a déjà refusé toute couleur sans le minimum de faits."""
    if not avis.get("couleur"):
        return False
    muette = any(etats.get(s) == wiz_sources.MUETTE for s in SOURCES_QUI_PESENT)
    return not (muette and reste_un_essai(debut, maintenant))


def ligne_avis(sig: dict, avis: dict, etats: dict, essais: int, maintenant: datetime) -> dict:
    """La ligne `wiz_avis` d'un pari : ce que Wiz en a vu, et ce qu'il en dit.

    `arguments` porte ce que le dashboard montre (famille, sens, poids,
    libellé chiffré) ; les faits BRUTS de chaque famille (noms des absents,
    décompte des votes) vont dans `faits`, colonne que la clé publique ne
    lit pas. Une couleur qui ne peut pas être figée (`a_figer`) n'est pas
    écrite : le score et les arguments restent, pour le run suivant."""
    fige = a_figer(avis, etats, heure_utc(sig.get("match_time")), maintenant)
    return {"signal_id": sig["id"], "match": sig.get("match"),
            "selection_name": sig.get("selection_name"), "market_key": sig.get("market_key"),
            "sport": sig.get("sport"), "league": sig.get("league"),
            "match_time": sig.get("match_time"), "cote_vue": sig.get("xbet_odd"),
            "couleur": avis["couleur"] if fige else None, "score": avis["score"],
            "arguments": [{k: v for k, v in a.items() if k != "valeur"} for a in avis["arguments"]],
            "faits": {a["famille"]: a.get("valeur") or {} for a in avis["arguments"]},
            "sources": etats, "version": avis["version"], "essais": essais,
            "etudie_at": maintenant.isoformat()}


def verdict(etudies: int, sources_lues: int, ecrits: int, a_blanc: bool) -> str | None:
    """Le motif d'échec du run, ou None. Une CONTRADICTION seulement : des
    paris étudiés, au moins une source qui a répondu, zéro ligne écrite."""
    if not a_blanc and etudies > 0 and sources_lues > 0 and ecrits == 0:
        return (f"{etudies} pari(s) étudié(s), {sources_lues} lecture(s) de source réussie(s), "
                f"0 avis écrit — la table {TABLE} existe-t-elle ? ({MIGRATION})")
    return None


# ── base ──────────────────────────────────────────────────────────────────

def _signaux_envoyes(sb) -> list:
    res = (sb.table("signals").select(COLONNES_SIGNAL)
           .eq("status", "active").eq("is_shadow", False).execute())
    return list(res.data or [])


def _avis_existants(sb, ids: list) -> dict:
    if not ids:
        return {}
    res = (sb.table(TABLE).select("signal_id, couleur, etudie_at, essais, sources")
           .in_("signal_id", ids).execute())
    return {r["signal_id"]: r for r in (res.data or [])}


def _ecrire(sb, ligne: dict, existe: bool) -> bool | None:
    """Insère, ou récrit une ligne SANS couleur. Une couleur posée entre-temps
    (deux runs qui se croisent) n'est jamais écrasée : le filtre est en base.
    True = écrit ; None = récriture qui n'a touché AUCUNE ligne (déjà colorée,
    rien de perdu, mais pas comptée écrite) ; False = l'écriture a échoué."""
    try:
        if existe:
            res = (sb.table(TABLE).update(ligne).eq("signal_id", ligne["signal_id"])
                   .is_("couleur", "null").execute())
            if not (getattr(res, "data", None) or []):
                log.info("WIZ ÉCRITURE | pari %s — déjà coloré par un autre run, laissé tel quel",
                         ligne.get("signal_id"))
                return None
        else:
            sb.table(TABLE).insert(ligne).execute()
        return True
    except Exception as e:                                        # noqa: BLE001
        log.error("WIZ ÉCRITURE | pari %s — %s (migration %s appliquée ?)",
                  ligne.get("signal_id"), e, MIGRATION)
        return False


# ── le run ────────────────────────────────────────────────────────────────

def run(a_blanc: bool = False) -> int:
    if not C.WIZ_ACTIF:
        log.info("WIZ | inactif (constants.WIZ_ACTIF) — rien à faire")
        return 0
    from core.db import get_db
    sb = get_db(write=True)
    if sb is None:
        log.error("WIZ | pas de base (SUPABASE_URL / SUPABASE_SERVICE_KEY) — rien d'étudié")
        return 1
    maintenant = datetime.now(timezone.utc)
    try:
        signaux = _signaux_envoyes(sb)
    except Exception as e:                                        # noqa: BLE001
        log.error("WIZ | lecture des paris impossible — %s", e)
        return 1
    try:
        existants = _avis_existants(sb, [s["id"] for s in candidats(signaux, maintenant)])
    except Exception as e:                                        # noqa: BLE001
        if not a_blanc:
            log.error("WIZ | lecture de %s impossible — %s (migration %s appliquée ?)",
                      TABLE, e, MIGRATION)
            return 1
        log.warning("WIZ | %s illisible (%s) — à blanc : tous les paris sont étudiés", TABLE, e)
        existants = {}
    paris = a_etudier(signaux, existants, maintenant)
    if not paris:
        log.info("WIZ | %d pari(s) envoyé(s), aucun à étudier", len(signaux))
        return 0

    par_match: dict = {}
    for sig in paris:
        par_match.setdefault(cle_du_match(sig), []).append(sig)
    wiz_sources.reset(C.WIZ_BUDGET_S)         # passé le budget, plus aucune requête ne part
    debut = time.monotonic()
    etudies = ecrits = inchanges = sources_lues = matchs = 0
    couleurs: dict = {}
    for groupe in list(par_match.values())[:C.WIZ_MATCHS_PAR_RUN]:
        if time.monotonic() - debut > C.WIZ_BUDGET_S:
            log.warning("WIZ | budget de %d s atteint — le reste au prochain run", C.WIZ_BUDGET_S)
            break
        # Le premier pari LISIBLE du match donne l'affiche : un pari
        # illisible en tête ne fait plus sauter les autres.
        premier = next((s for s in groupe if wiz_engine.vue_du_signal(s) is not None), None)
        if premier is None:
            log.info("WIZ | %s — aucun pari lisible, non étudié", groupe[0].get("match"))
            continue
        vue0 = wiz_engine.vue_du_signal(premier)
        faits, etats = wiz_sources.faits_du_match(vue0["sport"], vue0["home"], vue0["away"],
                                                  premier.get("match_time"))
        matchs += 1
        sources_lues += sum(1 for e in etats.values() if e == wiz_sources.LU)
        for sig in groupe:
            vue = wiz_engine.vue_du_signal(sig)
            if vue is None:
                continue
            avis = wiz_engine.avis(vue, faits)
            etudies += 1
            deja = existants.get(sig["id"])
            ligne = ligne_avis(sig, avis, etats, int((deja or {}).get("essais") or 0) + 1, maintenant)
            # Ce qui est ÉCRIT, pas ce que le moteur a calculé : une couleur
            # retenue faute de source se lit « en attente » dans le journal.
            ecrite = ligne["couleur"] or ("en attente" if avis["couleur"] else "sans couleur")
            couleurs[ecrite] = couleurs.get(ecrite, 0) + 1
            log.info("WIZ AVIS | %s | %s %s @ %s | %s (%+d) | %s | sources %s",
                     sig.get("match"), sig.get("market_key"), sig.get("selection_name"),
                     sig.get("xbet_odd"), ecrite, avis["score"],
                     wiz_view.titre_court(avis["arguments"]) or "aucun fait", etats)
            if not a_blanc:
                issue = _ecrire(sb, ligne, existe=bool(deja))
                ecrits += issue is True
                inchanges += issue is None
    log.info("WIZ BILAN | %d match(s), %d pari(s) étudié(s), %d avis écrit(s)%s | %s | sources coupées : %s",
             matchs, etudies, ecrits, " (à blanc)" if a_blanc else "", couleurs or "—",
             sorted(wiz_sources.coupees()) or "aucune")
    motif = verdict(etudies, sources_lues, ecrits + inchanges, a_blanc)
    if motif:
        log.error("WIZ ÉCHEC | %s", motif)
        return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)sZ %(levelname)s %(name)s | %(message)s",
                        datefmt="%Y-%m-%dT%H:%M:%S")
    logging.Formatter.converter = time.gmtime
    raise SystemExit(run(a_blanc="--a-blanc" in sys.argv[1:]))
