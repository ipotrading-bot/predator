# Le système de scan, en clair (opérateur)

Depuis le 3 septembre 2026, Predator n'a plus que **deux modes de scan**.
Tout le reste (golden, deep, guerrilla) a été supprimé — voir en bas.

## Ce qui tourne

| Mode | Ce qu'il fait | Coût |
|---|---|---|
| **standard** | Le VRAI scan : va chercher les cotes (OddsAPI payant + sources gratuites, dont Smarkets en comblement, lu par ce mode seulement), calcule les edges sur 24 h, émet les signaux, les persiste, annonce les paris à jouer sur Telegram, puis capte la ligne de clôture. | Crédits OddsAPI, bornés par le rythme mensuel (`core/scan_windows.py`) |
| **reprice** | Le tick horaire GRATUIT : reprend les cotes photographiées par le dernier standard (cache de 4 h), les recompare aux prix Matchbook du moment, capte la clôture d'exchange, et se tait s'il n'y a rien de neuf. Aucune clé payante dans son environnement, c'est mécanique. | Rien |

## Quand (UTC)

| Quoi | Heures | Par jour |
|---|---|---|
| Scan **standard** | 06:03 · 09:03 · 11:03 · 13:03 · 16:03 · 19:03 · 21:03 · 23:03 | 8 |
| Tick **reprice** | toutes les heures à H+25 | 24 |
| Ligne de clôture (`closing_line.yml`) | H+14 · H+34 · H+54 | 72 |
| Wiz (`closing_line.yml`, job `wiz`, avis sans IA) | à chaque run de `closing_line.yml` | 72 |
| Audit : règlement des paris, apprentissage (`audit.yml`) | 00:45 · 03:45 · 06:45 · 09:45 · 12:45 · 15:45 · 18:45 · 21:45 | 8 |
| Alertes techniques (`reports.yml`, job `rapport`) | toutes les 2 h à H+35 | 12 |
| Rapport hebdomadaire | lundi 07:00 | 1/semaine |

Chaque heure de scan standard est placée **2 h 30 à 6 h avant** un bloc de
coups d'envoi (06 → Asie/Australie ; 09 et 11 → Big 5 du week-end ; 13 et
16 → soirée européenne 16:45–19:30 ; 19 → Amérique du Sud et MLB ; 21 et 23
→ NFL/NBA/NHL et fin de soirée US). Un scan à moins de 2 h d'un coup d'envoi
ne produit que des fantômes : c'est ce que faisaient 02:03, 17:03, 19:03 et
21:03 sur leurs ligues avant le recalage du 3 septembre. Le pré-vol OddsAPI
(gratuit) saute en plus toute ligue dont plus aucun match n'est à 2 h 30 —
un crédit n'est jamais dépensé pour un fantôme, quelle que soit l'heure.

Trois ticks reprice par jour sont muets par construction, à **03:25**,
**04:25** et **05:25** : le cache du dernier standard (23:03) a plus de 4 h.
C'est normal, ils rafraîchissent le heartbeat et s'arrêtent.

Les heures ci-dessus sont les heures PLANIFIÉES. GitHub n'en livre qu'une
fraction (mesuré du 6 au 11 octobre 2026 : ~6 reprice sur 24 et 5 ticks de
clôture sur 72 par jour). C'est le chien de garde Cloudflare, qui passe
toutes les 10 minutes, qui tient l'horloge :

- un tick **reprice** dès que plus rien n'a tourné depuis une heure, et une
  capture de **clôture** dès 20 minutes de silence. Jusqu'au 11 octobre il
  attendait 75 et 25 minutes : le reprice tournait en réalité toutes les
  80 min et la clôture toutes les 30. Les minutes réelles ne sont donc pas
  H+25 ni H+14/34/54 mais celles du passage du Worker (H+10, H+30, H+50) ;
- un scan **standard** si son créneau est passé depuis plus de 5 min sans
  qu'un standard ait démarré — donc à H+7 au plus tard (le tick du Worker
  suivant l'heure due). Depuis le 5 septembre 2026 c'est le Worker qui sert
  le créneau en premier ; le cron GitHub, livré de +65 à +115 min ce jour-là,
  n'est plus que la roue de secours. Un scan à T-2h30 parti deux heures en
  retard n'émettait plus que des fantômes (< T-2h) : 137 lignes sur 198
  depuis le 27 août.

Le chien de garde peut lui-même se taire : le 11 septembre 2026, Cloudflare
(« Workers Cron Triggers degraded ») n'a plus invoqué le Worker de 07:30 à
l'après-midi — 0 invocation, 0 erreur, rien à voir dans le dépôt. Le créneau
11:03 n'a pas été servi, 14 ticks de closing line sur 15 ont sauté, et tous
les runs livrés étaient verts. Deux gardes depuis ce jour :

- le job `rapport` (`run_rapport.py`, toutes les 2 h à H+35) compare le
  dernier créneau `standard` DÛ à la marque `meta.scan_standard_slot` et
  alerte « créneau non servi » au-delà de 20 min — pas la fraîcheur d'un
  fichier, le créneau (règle dure n°12) ;
- `python scripts/ops.py watchdog` tranche la cause en un écran : PAT du
  Worker (expiration), cron et secret posés, invocations sur 24 h, incident
  Cloudflare ouvert, dernier dispatch vu par GitHub, créneau dû servi ou non.

Rattrapage à la main pendant que Cloudflare est muet : `gh workflow run
closing_line.yml`, `gh workflow run scan.yml -f mode=reprice`, et `gh workflow
run scan.yml -f mode=standard` seulement si le créneau dû n'est pas servi (il
paie des crédits).

Jusqu'au 4 septembre 2026 un standard manqué était perdu, et pire : il était
INVISIBLE. Le chien de garde regardait l'âge du dernier run de `scan.yml`
tous modes confondus, et les ticks reprice horaires le maintenaient toujours
« frais ». Mesuré ce jour-là : sur 4 créneaux dus, 19:03 livré avec 40 min de
retard, 21:03 jamais livré, 23:03 livré avec 1 h 47 de retard, 06:03 jamais
livré — pendant que le chien de garde dispatchait une dizaine de reprice tous
déclarés sains. Le mode figure désormais dans le NOM du run (`Scan standard` /
`Scan reprice`), visible dans `gh run list` comme dans l'API.

Depuis le 5 septembre 2026, **un créneau ne vaut qu'un seul scan payant**.
Le rattrapage arrivait alors à H+28 ; le cron GitHub, lui, peut arriver deux heures
plus tard — et il repayait les mêmes ligues. Mesuré ce jour-là : le créneau
09:03, servi à 09:30 (16 crédits), a été repayé à 10:08 (27 crédits, 23 % de
l'allocation du jour) ; le plafond du jour est tombé à 13:30 et les QUATRE
créneaux suivants — 13:43, 16:30, 17:58, 19:30 — sont repartis sans acheter
une seule cote, ceux qui portent le Big 5 du soir et la NFL/NBA.

Le second run d'un même créneau se **dégrade en `reprice`** : il ne paie rien,
mais re-tarife quand même le slate en cache et capte la clôture. C'est écrit
dans le résumé du run (« DOUBLON dégradé »). Le créneau n'est marqué servi
qu'APRÈS un scan réussi : un scan tombé reste à rattraper.

Le bouton « Scanner » du dashboard reste le rattrapage manuel immédiat — il
n'est JAMAIS dégradé. Pour relancer un scan payant sur un créneau déjà servi,
lancer `scan.yml` à la main en cochant **« Payer même si le créneau a déjà été
servi »**.

Depuis le 11 septembre 2026, **chaque créneau a sa part de l'allocation du
jour** : 1/8 par créneau standard, cumulée au fil des créneaux dus (à 16:10,
5/8 ; à 23:10, tout). Ce que le matin n'engage pas reste au soir ; le matin ne
peut pas engager la part du soir. Avant, une droite ouvrait 55 % du budget à
11:10 : mesuré le samedi 6 septembre, les créneaux 06/09/11 engageaient 60 %,
puis le 16:03 n'achetait que 2 ligues du Big 5 et le 19:03 refusait Mexique,
Brésil et Argentine en pleine fenêtre. Un scan manuel de nuit obtient la part
du premier créneau, pas un crédit de plus. La ligne « RYTHME | allocation … —
encore engageables à cette heure » de chaque run montre le plafond du moment.

## Ce qui n'entre PAS (depuis le 3 septembre 2026, ta décision)

- Un match dont le prix sharp n'est qu'une copie d'une source soft, sans
  marché d'exchange derrière : **marché mort**, écarté.
- Un match qu'aucun de nos outils de règlement ne connaît : **non
  réglable**, écarté. Les sources de règlement, dans l'ordre : MLB statsapi
  → ESPN (dont l'Euroleague par l'API officielle de la ligue) → LiveScore →
  365scores → TheSportsDB (`core/score_sources.fetch_score`). Les sports
  réglables sont ceux de `score_sources.sports_reglables()` : le tennis se
  règle (ESPN, LiveScore), le MMA via ESPN ; la boxe n'a pas de source de
  scores.
- Le log de chaque scan le dit en une ligne : `PÉRIMÈTRE | n matchs → vivants → réglables`.

## Ce que tu vois

- **Dashboard, « Dernier scan »** : rafraîchi par les deux modes. Le nombre de
  matchs et de signaux vient du dernier scan complet.
- **Dashboard, liste des paris** : uniquement les signaux RECOMMANDÉS. Un
  signal « fantôme » (colonne `is_shadow`) est mesuré, réglé, appris, mais
  jamais recommandé ni affiché. Le cas le plus courant : un signal à moins
  de 2 h du coup d'envoi — SAUF une cote dans la bande 1,50–1,75, qui reste
  recommandée (`BANDE_COTE_PROPOSEE`, ta décision du 27 septembre 2026).
  Les autres raisons (au-delà de 24 h, basket avant les effectifs, plafond
  d'edge, NBA suspendue, refus de justesse…) sont écrites dans
  `run_engine._raison_de_zone` et à l'émission.
- **Telegram**, simple (tes décisions du 29 octobre 2026) :
  - les **paris à jouer**, au scan : le match, l'heure, la sélection, la cote,
    le book — puis TOUJOURS le **nombre de paris encore jouables** (déjà
    annoncés, coup d'envoi devant nous), sans détail depuis le 31 octobre :
    « ⏳ Encore jouables : 12 ». Un scan standard sans nouveau pari les rappelle
    (« aucun nouveau pari ») ; rien du tout : silence. Le reprice ne parle que
    s'il a un pari neuf ;
  - les **résultats** après chaque audit : ✅ gagné, ❌ perdu, ↩️ remboursé,
    puis le nombre de paris encore jouables ;
  - le **bilan de la veille**, une fois par jour, au premier audit après
    06:00 UTC : « 📊 28/10 · 4 gagnés · 1 perdu · taux 80 % » ;
  - les **alertes de problème technique** (moteur muet, créneau non servi,
    base injoignable, sources épuisées, pool OddsAPI, audit stérile, pause
    automatique) ;
  - le **rapport du lundi**.
  Ne partent plus : le digest toutes les 2 h, le résumé d'apprentissage
  quotidien, « N matchs analysés · écartés ».
- **Bouton « Scanner »** : ramassé au tick suivant (≤ 1 h). Si c'est un tick
  reprice, il devient un scan standard complet. Il n'y a pas de poller dédié,
  et il ne faut pas en ajouter (incident du 2026-07-07 : 288 déclenchements
  par jour étouffaient tous les crons).

## Vérifier que ça tourne

```bash
gh run list --workflow scan.yml -L 12          # un run :03 « standard », un run :25 « reprice »
python scripts/ops.py status                   # dernier scan, pool OddsAPI
GITHUB_EVENT_NAME=schedule SCHEDULE="25 * * * *" python scripts/ci_scan_mode.py --dry-run
```

## Ce qui a été supprimé le 2026-09-03, et pourquoi

- **golden** (T-2h, 24 runs/jour) : 100 % fantôme par construction depuis le
  2026-08-04 (39 % de réussite mesurés sur cette tranche, pour 54,5 % requis),
  et il dépensait des crédits OddsAPI depuis le 2026-09-01. C'est lui qui a
  créé les fantômes affichés par erreur sur le dashboard.
- **deep** (2 runs/jour) : un standard avec 100 matchs au lieu de 50, jamais
  mesuré, tué deux fois par timeout.
- **guerrilla** (2 runs/jour) : horizon 48 h, alors que les paris à plus de
  24 h perdent (−62,8 % mesurés) et sortent de la zone jouable.

Le détail, les chiffres et les tests gardiens : INCIDENTS.md, « Cinq modes de
scan, deux qui servent ».
