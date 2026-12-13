#!/usr/bin/env python3
"""Règle à partir d'un score retrouvé À LA MAIN les lignes restées sans score.

POURQUOI CE SCRIPT EXISTE. Le règlement automatique (core/settlement.py,
chaîne déterministe de core/score_sources : MLB statsapi, ESPN, LiveScore,
365scores, TheSportsDB) et sa relance (core/relance_expires.py) ne trouvent
pas tout : ligue qu'aucune source ne couvre, nom introuvable. Ce script est
le seul chemin pour un score établi à la main (deux sources concordantes).

CE QU'IL NE FAIT PAS. Il ne devine RIEN. Il consomme un fichier de scores
établi à la main (`reports/backfill_scores_*.json`), et pour chaque ligne il
calcule l'issue avec `core.settlement.determine_outcome` — la fonction du
moteur, jamais une copie. Une affiche absente du fichier reste en l'état.

LE FICHIER. `{"Domicile vs Extérieur": [buts_dom, buts_ext, "AAAA-MM-JJ",
"provenance"]}`. La date est le jour UTC du coup d'envoi (`match_time[:10]`)
et elle est EXIGÉE : la même affiche revient dans une série ou un match
retour, le nom seul réglerait le mauvais match. Une ligne dont le coup
d'envoi est inconnu (ledger dont le signal est introuvable, y compris dans
`signals_archive`) n'est pas réglée.

COMMENT IL ÉCRIT.
  - Signaux encore présents : il appelle `core.settlement.settle_signal`,
    donc le VRAI chemin (patch de la ligne + insert au ledger + idempotence).
    Seule la SOURCE du score est substituée, par le fichier — sa logique
    d'issue, elle, n'est pas dupliquée (CLAUDE.md §6).
  - Lignes de ledger `expired`/`closed` : simple UPDATE de `outcome`, la
    colonne que `log_to_ledger` écrit et que `learning_layer` relit.

IDEMPOTENT : une ligne déjà réglée est sautée. Rejouable sans dommage.

    python scripts/backfill_expired_results.py                  # à blanc
    python scripts/backfill_expired_results.py --write          # applique
    python scripts/backfill_expired_results.py --statut active \
        --scores reports/backfill_scores_2026-09-24.json --write  # signaux restés actifs

`--statut` choisit les signaux repris : `expired` (défaut), `closed` (clos
sur sa seule clôture, même fait : pas de score) ou `active` (un signal
qu'aucune source ne trouve reste `active` jusqu'à expirer).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

from core import settlement                       # noqa: E402
from core.db import get_db                        # noqa: E402
from core.relance_expires import ETATS_SANS_SCORE, coups_d_envoi  # noqa: E402
from core.settlement import determine_outcome     # noqa: E402

SCORES = ROOT / "reports" / "backfill_scores_2026-08.json"


def _issue(match: str, sport: str, market_key: str, selection: str, sc: list):
    """L'issue selon le moteur. None si le marché n'est pas décidable."""
    if " vs " not in match:
        return None
    home, away = (p.strip() for p in match.split(" vs ", 1))
    out = determine_outcome(sport or "soccer", market_key or "h2h",
                            selection or "", home, away, int(sc[0]), int(sc[1]))
    return None if out == "UNKNOWN" else out


def _score_du_jour(scores: dict, match: str, match_time) -> tuple[list | None, str]:
    """(score, motif) : le score du fichier pour cette affiche s'il est daté
    du jour UTC du coup d'envoi ; sinon None et le motif du refus."""
    sc = scores.get(match)
    if not sc:
        return None, "sans_score"
    jour = str(match_time or "")[:10]
    if not jour:
        return None, "sans_date"
    if len(sc) < 3 or sc[2] != jour:
        return None, "autre_date"
    return sc, ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true",
                    help="applique réellement (sinon : simulation)")
    ap.add_argument("--scores", default=str(SCORES))
    ap.add_argument("--statut", default="expired", choices=("expired", "closed", "active"),
                    help="statut des signaux à rattraper (défaut : expired)")
    args = ap.parse_args(argv)

    scores = json.load(open(args.scores, encoding="utf-8"))
    sb = get_db(write=True)
    if sb is None:
        print("ERREUR : pas de client Supabase en écriture", file=sys.stderr)
        return 1

    now_iso = datetime.now(timezone.utc).isoformat()
    faits = {"signal": 0, "ledger": 0, "indecidable": 0, "sans_score": 0,
             "sans_date": 0, "autre_date": 0}

    # ── 1. Signaux encore présents ────────────────────────────────────
    sigs = (sb.table("signals").select("*").eq("status", args.statut).execute()).data or []
    for sig in sigs:
        sc, motif = _score_du_jour(scores, sig["match"], sig.get("match_time"))
        if not sc:
            faits[motif] += 1
            if motif == "autre_date":
                print(f"  ⚠ signal {sig['id']} | {sig['match'][:48]} : date du fichier "
                      f"≠ coup d'envoi {str(sig.get('match_time'))[:10]} — sauté")
            continue
        out = _issue(sig["match"], sig.get("sport"), sig.get("market_key"),
                     sig.get("selection_name"), sc)
        if out is None:
            faits["indecidable"] += 1
            continue
        print(f"  signal {sig['id']:>6} | {sig['match'][:48]:48s} | {sc[0]}-{sc[1]} -> {out}")
        if args.write:
            # On substitue la SOURCE du score, pas la logique de règlement :
            # settle_signal reste seul maître du patch, du ledger et de
            # l'idempotence. Restauré juste après, le processus étant partagé.
            vrai = settlement.fetch_match_result
            settlement.fetch_match_result = (
                lambda m, s, d="", _sc=sc, **_kw: {"home_score": int(_sc[0]),
                                            "away_score": int(_sc[1]),
                                            "completed": True,
                                            "source": "backfill_manuel"})
            try:
                if settle_ok := settlement.settle_signal(sb, sig, now_iso):
                    faits["signal"] += 1
                if not settle_ok:
                    print(f"    ⚠ écriture refusée pour {sig['id']}")
            finally:
                settlement.fetch_match_result = vrai
        else:
            faits["signal"] += 1

    # ── 2. Lignes de ledger orphelines ────────────────────────────────
    led = (sb.table("ai_learning_ledger").select(
        "id,signal_id,match,sport,market_type,selection,outcome")
        .in_("outcome", list(ETATS_SANS_SCORE)).execute()).data or []
    heures = coups_d_envoi(sb, [r.get("signal_id") for r in led
                                if r.get("match") in scores])
    for row in led:
        sc, motif = _score_du_jour(scores, row["match"], heures.get(row.get("signal_id")))
        if not sc:
            faits[motif] += 1
            if motif == "autre_date":
                print(f"  ⚠ ledger {str(row['id'])[:8]} | {row['match'][:48]} : date du "
                      f"fichier ≠ coup d'envoi — sauté")
            continue
        out = _issue(row["match"], row.get("sport"), row.get("market_type"),
                     row.get("selection"), sc)
        if out is None:
            faits["indecidable"] += 1
            continue
        print(f"  ledger {str(row['id'])[:8]} | {row['match'][:48]:48s} | {sc[0]}-{sc[1]} -> {out}")
        if args.write:
            try:
                (sb.table("ai_learning_ledger").update({"outcome": out})
                   .eq("id", row["id"]).execute())
                faits["ledger"] += 1
            except Exception as e:  # noqa: BLE001
                print(f"    ⚠ {row['id']} : {e}")
        else:
            faits["ledger"] += 1

    mode = "ÉCRIT" if args.write else "SIMULATION"
    print(f"\n[{mode}] signaux réglés {faits['signal']} | lignes ledger {faits['ledger']} | "
          f"sans score {faits['sans_score']} | marché indécidable {faits['indecidable']} | "
          f"sans date {faits['sans_date']} | autre date {faits['autre_date']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
