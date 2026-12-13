# INCIDENTS — ce qui a déjà cassé, et pourquoi

Ce fichier est la MÉMOIRE des pannes de PREDATOR PAIM. Il a été extrait de
`CLAUDE.md` le 2026-08-27 (phase D5) : ce dernier était devenu un fichier de
38 Ko chargé dans chaque session, dont 33 Ko de récit d'incidents. Un fichier
de consignes qu'on ne lit plus en entier ne donne plus de consignes.

Rien n'a été résumé ni raccourci dans le déplacement : ces textes sont chers,
chacun a été payé par une panne. Ils sont seulement regroupés par thème.

**À LIRE AVANT DE DIAGNOSTIQUER** quoi que ce soit dans ce dépôt, et avant de
toucher aux sources de cotes, à la couche IA, aux workflows ou aux seuils. Les
règles qui ne se discutent jamais sont rappelées en tête de `CLAUDE.md` ; leur
JUSTIFICATION est ici, et une règle dont on ignore la raison finit contournée.

La carte des invariants et de leurs tests gardiens vit dans `AUDIT.md`.

## Sommaire

- [Le moteur : prix, edge, seuils](#le-moteur--prix-edge-seuils)
- [Sources de cotes](#sources-de-cotes)
- [Règlement, CLV, apprentissage](#règlement-clv-apprentissage)
- [Couche IA](#couche-ia)
- [CI, secrets, déploiement](#ci-secrets-déploiement)
- [Dashboard et base](#dashboard-et-base)
- [La règle transverse](#la-règle-transverse)


## Le moteur : prix, edge, seuils

### Seconde vague de l'audit : deux correctifs d'envoi repassés en observation par la relecture (2026-12-13)

Contexte : l'opérateur demande d'« optimiser predator au maximum » et de
nettoyer « tout ce qui ne travaille pas réellement ». Cinq zones ont été
reprises : moteur, sources, règlement, apprentissage et dashboard. Un
relecteur indépendant a lu ensuite le diff de ce qui touche l'envoi.

Deux défauts réels ont été trouvés et corrigés, puis repassés en
OBSERVATION. La relecture a montré que chacun retirait des paris qui
partaient jusque-là, et l'un d'eux contredisait une décision de l'opérateur.

- **Un fantôme figé en base partait sur Telegram.** Le drapeau fantôme est
  figé à la première insertion. Une ligne `t_minus_2h`, revue dans la bande
  1,50-1,75, n'a plus de raison d'être fantôme au scan : elle part comme un
  pari, alors que la base la garde fantôme.
  - Correctif (`run_engine._fantomes_figes_en_base`) : suivre la base.
  - Mais un pari vu d'abord HORS de la bande puis revu DANS la bande ne
    serait alors plus jamais proposé, ce qui contredit BANDE_COTE_PROPOSEE.
  - `FANTOMES_FIGES_APPLIQUES = False` : seule une ligne de log « FIGÉ |
    OBSERVATION » est écrite.
  - L'autre voie : rendre `t_minus_2h` promouvable quand la cote entre dans
    la bande. Le choix revient à l'opérateur.
- **odds-api.io effaçait le nul hors football.** Un 1X2 de temps
  réglementaire passait donc pour une moneyline : c'est l'incident hockey du
  2026-10-01, corrigé à l'époque sur OddsAPI seulement.
  - Garder le nul ferait refuser ce bloc par `nul_cote`.
  - Mais une « ML » à trois issues de 1xbet en NFL ou en MMA (nul à ~21 ou
    ~51) ferait alors perdre tout le h2h de ces sports. Or la NFL passe
    précisément par odds-api.io.
  - Aucune donnée réelle dans le dépôt pour trancher : le nul reste effacé,
    et chaque cas sort en « OBSERVATION 1X2 » dans le log du scan.

Livré sans observation, parce que ces changements ne retirent aucun pari :

- une alerte de disjoncteur par sport ;
- un match sans identifiant refusé, ce qui n'en concerne aucun aujourd'hui ;
- un 422 d'OddsAPI sans code de quota n'écarte plus la clé, seulement la
  ligue. Effet : plus de crédits achetés après un 422 de paramètre, toujours
  sous le plafond par créneau ;
- `daily_quota.add` ne redescend plus sous sa propre écriture. Les budgets
  se ferment au plus tôt aussi tôt qu'avant, jamais plus tard ;
- la garde de date ±12 h au coup d'envoi sur ESPN et LiveScore : un match
  reporté ne se règle plus sur le match terminé de la veille entre les
  mêmes équipes.

Retirés, sans lecteur ou sans effet :

- `rank_sports.py` et `calibration_report.py`, qui n'imprimaient que dans
  le log Actions ;
- `core/mesure_books.py`, ainsi que les mesures SANS SHARP et OUTSIDER ;
- Polymarket (406 sur les runners) ;
- les écritures `meta.learning_summary` et `meta.sport_ranking` ;
- une vingtaine de fonctions qu'aucun code de production ne lit.

Règle : **un diff qui touche l'envoi passe par une relecture indépendante
AVANT le commit, et tout ce qui retire un pari parti jusque-là naît en
observation.** Cela vaut même pour un « bug » : un pari envoyé à tort reste
un pari que l'opérateur a peut-être pris l'habitude de recevoir, et la
décision de le couper lui appartient.

Gardiens : `tests/test_vague2_moteur.py::TestFantomeFigeEnObservation`,
`tests/test_vague2_sources.py::test_le_nul_hors_football_est_observe_sans_effet`,
`tests/test_odds_api_io.py::test_le_nul_hors_football_reste_efface_en_observation`.

### Le tampon Telegram était posé avant l'envoi : un pari ou une alerte refusés ne repartaient jamais (2026-12-13)

Symptôme : aucun que l'opérateur puisse voir, et c'est le défaut. Un pari
« déjà annoncé » en base alors que Telegram avait refusé le message (429,
5xx, délai dépassé) n'était jamais renvoyé : le scan suivant le lisait comme
annoncé et se taisait 24 h.

Cause : `run_engine._dedup_signals_for_telegram` posait le tampon
`alert_signal_*` AVANT l'envoi, et `_telegram_signals` ignorait le retour de
`_telegram`. Même défaut dans `_alert_once` : la clé `meta` de l'alerte était
posée même quand l'envoi avait échoué, donc une alerte refusée se taisait
pendant tout `_ALERT_TTL_H` (6 h) sans être partie. Ce second cas était déjà
écrit dans le code : le commentaire de `_telegram` rapporte l'alerte « pool
OddsAPI sous 20 % » refusée en HTTP 400 les 28 et 29/10, « horodatage de
dédup posé quand même ». La parade n'avait été posée que pour
`_demander_reactivation`.

NON MESURÉ : le nombre d'annonces de paris réellement perdues. Un envoi
refusé ne laisse aucune trace en base ; seuls les logs de scan (« Telegram
HTTP ») le diraient, ils n'ont pas été relus.

Fait (audit des 12 et 13/12) :
- `_telegram_signals` rend un booléen — False dès qu'UN morceau du message
  est refusé ; `run()` n'appelle `_marquer_annonces` qu'après un envoi
  accepté, sinon WARNING « N pari(s) NON annoncé(s) (envoi refusé) — pas de
  tampon, ils repartiront au prochain scan » ;
- `_journaliser_alerte` rend le résultat de `_telegram` ; `_alert_once` ne
  pose son tampon que si ce résultat n'est pas `False`, sinon WARNING
  « Alerte [clé] NON envoyée (Telegram a refusé) — pas de tampon, elle
  repartira au prochain run ».

Même lot, défaut inverse : les alertes `disjoncteur`, `disjoncteur_sport` et
`sources_epuisees` partaient par `_journaliser_alerte` nu, sans aucun
tampon — un disjoncteur resté ouvert aurait envoyé un Telegram à chaque
tick, reprice compris (pas vécu à notre connaissance : aucune clé de pause
n'est posée au 2026-12-13). Elles passent par `_alert_once` (clés
`alert_disjoncteur`, `alert_disjoncteur_sport_<sports triés>`,
`alert_sources_epuisees`) : au plus une par 6 h, et un NOUVEL ensemble de
sports en pause repart tout de suite. L'alerte sources dit désormais
« 0 match exploitable — N match(s) récolté(s), aucun au périmètre avec un
prix sharp réel » : on n'arrive sur ce chemin que si le Tier 2 a rendu des
matchs, et l'ancien texte accusait « toutes les sources de cotes » d'être
épuisées.

Conséquence assumée : un message en plusieurs morceaux dont un seul est
refusé ne marque RIEN — tout le lot repart au scan suivant, morceaux déjà
reçus compris. Un doublon vaut mieux qu'un silence.

⛔ Un tampon de dédup ne se pose qu'APRÈS un envoi accepté. Ne pas le
remettre dans `_dedup_signals_for_telegram`, qui ne fait plus que lire.
⚠️ Le passage des trois alertes par `_alert_once` n'est sûr QUE parce que le
tampon suit l'envoi : avec l'ancien ordre, une alerte de disjoncteur refusée
une fois se serait tue 6 h.

Gardiens : `tests/test_telegram_format.py::TestTamponApresEnvoiAccepte`,
`tests/test_engine_circuit_breaker.py::test_une_alerte_refusee_par_telegram_ne_pose_pas_son_tampon`,
`tests/test_audit_1212_moteur.py::TestAlertesDedoublonnees`.

### Corriger le libellé « -0.0 » aurait ré-annoncé des paris déjà envoyés : l'empreinte d'annonce contient la sélection (2026-12-13)

Symptôme évité, pas vécu. Le moteur écrivait le « nul remboursé » côté
extérieur « Équipe -0.0 » (`str(-0.0)`). L'audit l'a corrigé dans
`run_engine.py` : `home_point = home_point or 0.0`, `away_point =
-home_point or 0.0`, donc « Équipe 0.0 ».

Cause du piège : `_signal_fingerprint` — l'empreinte qui fait la clé de dédup
`alert_signal_*` (`_cle_annonce`) — est `match_id:market_key:selection_name`.
Changer le LIBELLÉ change la clé : chaque pari de ce type déjà annoncé aurait
été pris pour un pari neuf au premier scan après déploiement, et renvoyé sur
Telegram. Le compte rendu du correctif d'origine notait l'effet (« sera
ré-annoncé une fois ») ; la session principale a tenu l'empreinte stable.

MESURÉ le 2026-12-13 : 5 signaux actifs et 70 réglés portent « -0.0 » en
base.

Fait : `_signal_fingerprint` remet « -0.0 » dans l'empreinte quand
`market_key == "spreads_away"` et que la sélection finit par « 0.0 » ;
l'empreinte reste celle des lignes déjà en base, pour l'ancien libellé comme
pour le nouveau.

NON fait : aucune réécriture des libellés existants. Les deux formes
coexistent donc — « -0.0 » sur les lignes d'avant, « 0.0 » sur les neuves ;
toute requête par `selection_name` doit accepter les deux.

⚠️ Ne pas « simplifier » cette branche de `_signal_fingerprint` : elle n'est
pas cosmétique, elle tient la dédup des paris en cours.
⚠️ Tout champ qui entre dans une empreinte ou une clé de dédup est un
contrat : le reformater, c'est ré-annoncer. Lire `_signal_fingerprint` avant
de toucher à la forme de `selection_name`.

Gardiens : `tests/test_telegram_format.py::TestEmpreinteStableAuZeroNegatif`,
`tests/test_audit_1212_moteur.py::test_un_handicap_nul_ne_s_ecrit_jamais_moins_zero`.

### Les disjoncteurs comptaient les fantômes : des paris jamais annoncés pouvaient couper l'annonce, ou masquer des pertes réelles (2026-12-13)

Symptôme : aucun — aucun disjoncteur ne s'est ouvert. Le défaut est dans ce
que la fenêtre mesurait.

Cause : `core/risk_manager.check_circuit_breaker` et
`check_circuit_breaker_by_sport` lisaient les 20 dernières lignes WIN/LOSS
de `ai_learning_ledger` sans filtrer `is_shadow`. Un fantôme n'a jamais été
annoncé ni joué : vingt fantômes perdants pouvaient couper l'annonce
Telegram (reprise manuelle seulement), vingt fantômes gagnants pouvaient
masquer vingt pertes réelles.

MESURÉ le 2026-12-13, en lecture seule (fenêtre 20, limite 25 %), drawdown
roulant avec puis sans fantômes :
- global 3,2 % → 3,7 % (3 fantômes sur 20) ;
- americanfootball 5,2 → 7,6 ; basketball 1,9 → 3,8 (15 fantômes sur 20) ;
  euroleague 2,6 → 5,1 (8 sur 20) ; hockey 2,3 → 2,3 ; soccer 4,6 → 4,9 ;
  tennis 3,7 → 4,0.

Aucune clé de pause posée, aucun état ne change ce jour-là.

Fait : `.eq("is_shadow", False)` sur les deux requêtes (colonne `NOT NULL
DEFAULT false`, `sql/migrate_v10_12_signals_shadow.sql`).

NON fait : `DRAWDOWN_WINDOW_N` = 20 et `DRAWDOWN_LIMIT_PCT` = 25 % ne
bougent pas. Le plus haut drawdown mesuré est 7,6 % : le seuil reste hors
d'atteinte, et son calibrage (constat 2a de l'audit) n'a pas été traité.

⚠️ Sur un sport surtout fantôme (basket : 15 sur 20), la fenêtre de 20
RECOMMANDÉS remonte plus loin dans le temps qu'avant.
⚠️ Un faux client de test doit porter `is_shadow=False` sur ses lignes,
comme la vraie colonne : sans le champ, le filtre écarte tout (vécu sur la
fixture de `tests/test_risk_manager.py` pendant le correctif).

Gardien : `tests/test_audit_1212_maths.py::TestDisjoncteurSansFantomes`.

### Deux paris sur trois naissaient d'un prix soft non relu, et un pari refusé de justesse ne laissait aucune trace (2026-12-01)

Question de l'opérateur : « que peut-on améliorer de plus ? réfléchis en
ingénieur recherche et développement », puis « fais 1 et 2 ».

MESURÉ ce jour-là, recommandés, matchs du 24/10 au 30/11 (603 paris) :
- **397 paris sur 603 (66 %) naissent dans un tick REPRICE** — un prix soft
  gardé en cache jusqu'à `SOFT_SLATE_TTL_H` (4 h), recomparé à un prix sharp
  frais. Football : 209-122 (63,1 %) contre 106-63 (62,7 %) pour ceux nés
  d'un scan complet — aucun écart. Hors football : 34-32 (51,5 %, z −0,58)
  contre 24-13 — n=66, non démontré, mais le seul endroit qui décroche.
- **Le prix 1xbet entre la première vue et le dernier relevé** : baissé de
  0,5 % ou plus sur 100 paris → 69-31 (69 %) ; inchangé sur 485 → 295-190
  (60,8 %) ; monté sur 18 → 9-9. Une baisse du book confirme le signal. Au
  prix d'ouverture ces 603 paris font +56,5 u, au dernier prix +51,7 u :
  4,8 u (9 % du bénéfice) tiennent à la vitesse d'exécution.
- **Le moteur gagne plus qu'il n'annonce** : 599 gagnés pour 564,5 annoncés
  sur 959 recommandés de la zone jouable (z +2,23, `ops.py marche`). Trop
  sévère ? Un refus partait en `DISCARD`, sans trace : question sans réponse.
  Dans le scan standard du 28/11 13:10 : 5 signaux pour ~37 refus entre −1 %
  et le seuil.

Fait — **1. relecture du prix avant envoi** (`RELECTURE_AVANT_ENVOI`) :
- le scan complet garde, par sport, le calendrier odds-api.io qu'il vient
  de lister (`odds_api_io._calendrier`) et pose sur chaque match du slate
  son identifiant odds-api.io — directement s'il en vient, par
  `evenement_io` (même appariement que la garde inter-sources, zéro ou
  plusieurs candidats → rien) s'il vient d'OddsAPI ;
- en REPRICE, `_relire_avant_envoi` rejoue chaque pari NOUVEAU à recommander
  sur le prix soft relu (`odds_api_io.relire_prix`, `odds/multi` par
  identifiant, 1 requête par 10 matchs) avec les portes du scan elles-mêmes
  (`_evaluer_match`, corps de la boucle de `run()` sorti tel quel) :
  confirmé au prix relu, ou refusé à ce prix ;
- ⛔ **MODE OBSERVATION** (`RELECTURE_APPLIQUEE = False`, décision opérateur :
  « fais-le en mode observation », « aucune perturbation de mon état
  actuel »). Écrite d'abord comme un FILTRE, la relecture aurait retiré les
  paris dont le book a baissé le prix — ceux qui gagnent 69 %, ci-dessus :
  l'inverse de l'objectif. Elle NOTE donc ce qu'elle aurait fait
  (`meta.relecture_journal`, lu par `ops.py relecture`) et le moteur envoie
  exactement comme avant : ni pari retiré, ni prix remplacé. L'appliquer est
  une modification d'émission, sur instruction, après lecture du journal
  (100 paris relus ou le 2026-12-22) ;
- sans identifiant, sans réponse, hors budget ou sur exception, le pari est
  noté « parti sans relecture » ;
- ⚠️ **même SENS exigé entre les deux sources** (`evenement_io`) : la garde
  inter-sources accepte un match listé « B vs A », mais un prix relu est
  positionnel. Trouvé par la relecture indépendante du diff, en rejouant un
  match de tennis inversé : le pari était « retiré » alors que le prix
  n'avait pas bougé — la garantie « une panne ne coûte jamais un pari »
  était fausse. Un match inversé n'a plus d'identifiant ;
- budget : 16 relectures par jour au plus, aucune quand il reste moins de 80
  requêtes sur les 400 du plan gratuit (les scans passent avant). Revue le
  2026-12-22.

Fait — **2. refus de justesse en fantômes** (`REFUS_DE_JUSTESSE`) :
- `sous_seuil` (EV médian à moins d'un point sous le seuil, plancher
  compris : football 0,5 à 1,5 %) et `pire_cas` (EV médian au-dessus du
  seuil, EV ≤ 0 sous le dévig le plus défavorable). Toutes les autres portes
  sont passées (`_emit` rejoué en mode mesure, rien n'est recopié) ;
- ⚠️ **la mesure ne traverse JAMAIS le circuit des vrais paris** : notée à
  part (`_REFUS_DU_SCAN`), elle ne voit ni le quota, ni le choix du meilleur
  côté, ni l'ordre des books (`_emit_book_prefere` appelle `_emit` deux
  fois : un refus rangé dans la liste des candidats aurait fait croire que
  le prix de référence « émettait » et coupé l'essai au meilleur prix).
  Écrite APRÈS les vrais paris ; elle ne tient aucune famille, ne rafraîchit
  que sa propre ligne, et un scan qui la revoit au-dessus de la barre la
  promeut (sinon l'index unique garderait fantôme un pari à envoyer) ;
- ⚠️ **hors zone jouable, rien n'est gardé** : sous T-2h le refus serait
  rangé `t_minus_2h` et fausserait la contre-épreuve des fantômes de délai ;
- ⛔ **ils n'entrent PAS au ledger** (`core.db.log_to_ledger` les saute) :
  leur issue reste sur `signals`, où `ops.py justesse` la lit. Le premier
  jet se contentait de les écarter dans `_dater_par_signal` ; la relecture
  indépendante a montré que deux lecteurs du ledger n'y passent pas — les
  disjoncteurs de `risk_manager` (20 dernières lignes réglées, pause de
  l'annonce Telegram) et `sport_truth_metrics` du rapport hebdo. Des lignes
  de la zone jouable SOUS la barre y seraient entrées, et dans le verdict de
  seuil que le scan APPLIQUE : la mesure aurait bougé ce qu'elle mesure
  (règle 10). `_dater_par_signal` reste un second filet ;
- un AUTRE fantôme (délai, plafond) qui rafraîchit une ligne de refus lui
  donne sa raison (`_reclasser`) ; un refus sur l'emplacement d'un vrai
  pari n'est ni écrit ni compté dans les places du scan ; elles vont aux
  plus proches de LEUR barre, pas aux plus gros edges ; borne basse stricte
  (la purge retire une ligne active à 0,5 % d'edge) ;
- scans standard seulement, 4 par scan au plus (une ligne de mesure reste
  une ligne active à régler). Lecture : `ops.py justesse`.
  Critère fixé d'avance, par raison : à 150 réglés ou au 2027-01-31, z ≥ 0
  et unités > 0 → proposer d'abaisser cette barre ; z < −1 → la retirer.

PAS fait : aucun seuil, aucune porte d'émission n'a bougé.

Outils de suivi ajoutés le même soir (« fais 3 à 5 si pertinent », lecture
seule, rien sur Telegram ni le dashboard) :
- `ops.py baisse [jours]` — le signal « le book a baissé » : 69-32 (68,3 %,
  Wilson [58,7 ; 76,6], z +2,32) contre 298-194 (60,6 %) à prix inchangé sur
  45 jours. Critère fixé d'avance : à 200 paris « baissé », le Wilson bas
  reste-t-il au-dessus de la réussite des « inchangé » ?
- `ops.py revues` (`core/revues.py`) — les dates de contrôle écrites dans le
  code, DÉRIVÉES (règle 6) : 13 à venir, 4 dépassées dont UNE vraie — la
  revue du 2026-10-19 de l'élargissement du périmètre par LiveScore
  (`run_engine.py`, « CRITÈRE DE RETRAIT DATÉ »), jamais consignée comme
  faite. Faite le soir même : il reste (voir « La porte d'émission était
  plus stricte que le règlement »). Les trois autres sont des revues faites
  dont la date reste écrite.
- `scripts/etude_biais_cloture.py` — l'étude des biais de clôture, rejouable.
- Étude des biais au TENNIS : NON faite. La source gratuite de cotes de
  clôture (tennis-data.co.uk) refuse les lectures automatiques (HTTP 403,
  page de vérification) ; ce refus n'a pas été contourné. Faisable si
  l'opérateur dépose lui-même les fichiers annuels.
Gardiens : `tests/test_relecture_avant_envoi.py`,
`tests/test_refus_de_justesse.py`.

### « Le football Brésil perd trop » : dernière des ligues sur deux mesures, mais sur 20 paris — retirée par décision, et un motif de pays nu aurait emporté le tennis (2026-12-01)

Symptôme : l'opérateur — « le football Brésil perd trop à mon avis », puis
« retirer le Brésil ».

MESURÉ le 2026-12-01, Série A brésilienne (« Brazil Série A » d'OddsAPI,
« Brazil - Brasileiro Serie A » d'odds-api.io), recommandés, matchs depuis
le 2026-08-27, mise plate, hors taxe :
- 9-11, −4,79 u ; Wilson [25,8–65,8] pour un point mort à 59,1 % (cote
  moyenne 1,69) ; 9 gagnés pour 12,3 annoncés depuis l'ouverture (z −1,53).
- Dérive sharp depuis l'ouverture −1,59 %, 13 lignes sur 19 contre nous —
  tout le football : −0,22 % (n=751), 498-298, z +2,00.
- DERNIÈRE des 16 libellés de ligue à 15 recommandés ou plus, sur le z ET sur
  la dérive. La fin de mois fait l'impression : 2-6 du 21 au 29/11.
- Contre-épreuve : fantômes 6-3, ensemble 15-14. « EPL » perd plus d'unités
  (22-22, −7,45 u, z −1,43, n=44) et n'a pas été touchée.

Ce n'est PAS une preuve de perte (règle 7) : n=20, intervalle à cheval sur
le point mort, et la dernière de 16 lignes ressemble à cela par hasard
(z minimal attendu ≈ −1,8). Recommandation donnée : relire à 30. L'opérateur
a tranché le retrait — décision de périmètre (règle 11), comme l'Argentine
du 2026-09-08.

Fait, en DEUX gestes (leçon du 2026-10-09 : un motif meta ne coupe pas
l'achat) :
- `soccer_brazil_campeonato` sort de `core.odds_api.SPORT_KEYS` et entre dans
  `LIGUES_RETIREES` ; sa fenêtre de `scan_windows` est conservée.
- `meta.perimetre_ligues_exclues` reçoit `brazil - ;brazil serie;brasileir;
  copa do brasil;bra d1` à la suite des motifs existants : tout le football
  brésilien des autres sources (Série A, Série B, Copa do Brasil,
  championnats d'État). La Copa Libertadores reste.

⚠️ **Un motif de PAYS nu déborde sur les autres sports.** `ligue_exclue`
compare le libellé de TOUT match, pas du seul football : « brazil » aurait
écarté « Challenger - Florianopolis, Brazil » (tennis, libellé réel du
2026-11-24), sans log distinct d'un retrait voulu. Les motifs sont ceux du
FORMAT des libellés de football (« Brazil - … », « Brazil Série … »),
éprouvés sur les neuf libellés brésiliens vus en base.

PAS fait, et pourquoi :
- ~~odds-api.io peut encore PAYER des matchs brésiliens avant que le
  périmètre les écarte~~ — FAIT le même jour, sur instruction (« empêcher
  odds-api.io de payer les matchs brésiliens ») : voir ci-dessous.
- Deux défaites d'août (Santos–Atlético Paranaense, Bragantino–Corinthians)
  semblent comptées deux fois dans le ledger (4 lignes jumelles, même match,
  marché et cote, créées les 08-10 et 08-11). NON vérifié, non touché : une
  écriture sur des lignes de résultats exige une instruction qui les nomme
  (règle 9, archiver).

**odds-api.io payait les ligues exclues** (corrigé le 2026-12-01).
`meta.perimetre_ligues_exclues` n'était lu qu'à l'ÉMISSION
(`run_engine._filtrer_perimetre`) : chez odds-api.io, `league_rank` classait
toujours ces matchs (« brasileirao » et « argentina_primera » sont dans sa
liste de priorité), ils prenaient leur place dans le cap de 120 matchs de
football, étaient payés, puis jetés. État connu et laissé depuis l'Argentine
du 09-08 ; la leçon du 10-09 (« un motif meta ne coupe pas l'achat ») n'avait
été appliquée qu'à OddsAPI. Fait : `odds_api_io.declarer_ligues_exclues`,
posé par `run()` AVANT le Tier 2 avec les mêmes motifs et la même fonction
(`source_adapter.ligue_exclue`, règle 6) ; `fetch_sport` écarte ces matchs
avant la coupe et le dit (« N match(s) de ligue exclue par l'opérateur
écarté(s) avant paiement »). Vaut pour TOUT motif posé (Argentine, WNBA,
NCAA, Brésil). Sans motif lu (base muette), rien n'est écarté : le filtre
d'émission reste le dernier juge. `ops.py chaine` pose les mêmes motifs.
NON MESURÉ : le nombre de requêtes rendues par jour — à lire sur cette ligne
de log des scans standard.

Réouverture : remettre la clé dans `SPORT_KEYS` ET retirer les cinq motifs,
sur instruction opérateur.
Gardiens : `tests/test_ordre_de_depense.py::TestBresilRetire`,
`tests/test_tennis_odds_api_io.py::TestUneLigueExclueNeSePaiePas`.

### « La NBA perd toujours trop » : suspendue un mois par décision, alors que le juge du dépôt disait l'inverse (2026-12-04)

Une DÉCISION opérateur consignée avec sa mesure, pas une panne. Symptôme :
l'opérateur, le 2026-12-04, dans l'ordre — « je veux suspendre nba pour 1
mois car il perd toujours trop. mettre en suspend et demander réactivation
le 2 janvier 2027 », puis « ne plus utiliser les token oddsapi pour nba,
realouer aux autres sports », puis « déployer ».

MESURÉ le 2026-12-04, NBA par libellé de ligue hors présaison, matchs depuis
le 2026-10-20, `signals` + `signals_archive`, mise plate, hors taxe (décision
opérateur du 2026-09-17) :
- **Recommandés** : 31-32, −2,98 u, 49 % [Wilson 37–61] pour un point mort à
  52,2 % (annoncé 53,8 %). Par mois : octobre 8-5 (+2,80 u), novembre 16-18
  (−3,25 u), décembre 7-9 (−2,53 u — soit depuis la réouverture au-delà de
  T-6h du 2026-12-01). 14 derniers jours 11-16, −5,66 u ; 7 derniers jours
  8-11, −3,60 u.
- Par marché (recommandés) : spreads_home 1-7 (−6,11 u), spreads_away 8-5
  (+2,73 u), totals_over 10-7 (+2,52 u), totals_under 11-11 (−0,37 u), h2h
  1-2 (−1,75 u). Découpe lue APRÈS coup sur de petits effectifs : aucune
  conclusion tirée (voir « Le maximum sélectionné n'est pas une preuve »).
- **Fantômes NBA réglés, même période** : `basket_avant_effectifs` 54-38
  (+13,46 u), `t_minus_2h` 20-13 (+5,72 u), `plafond_edge` 1-5 (−3,95 u).
- **Le juge** (`python scripts/ops.py nba 30`, 150/150 paris mesurés contre
  la clôture DraftKings lue chez ESPN, 153 requêtes) : recommandés n=42,
  20-22, 47,6 % [33–62], +0,62 point pris sur la ligne de clôture (t +2,6) ;
  fantômes n=108, 62-46, +0,94 point (t +5,6) ; ensemble +0,85 point
  (t +6,1) ; « avance gardée » 63-35 contre « avance perdue » 19-33.

Ce n'est PAS une preuve de perte (règle 7) : l'intervalle de Wilson contient
le point mort, et le juge retenu le 2026-11-17 — les points pris sur la
clôture — est POSITIF, recommandés compris. Dit à l'opérateur AVANT le
déploiement ; il a maintenu la décision (« déployer »). Décision de
périmètre (règle 11), comme le Brésil du 2026-12-01 et la WNBA du 2026-09-24.

Fait (fusion `c0f0034` sur main, CI verte run 47328973052, déployé) :
- **UN registre** : `core.odds_api.LIGUES_SUSPENDUES["basketball_nba"]` =
  {libellé NBA, depuis 2026-12-04, revue 2027-01-02, motif}. SUSPENDUE ≠
  RETIRÉE : la clé reste dans `SPORT_KEYS` (Kelly, seuil, affichage,
  règlement inchangés), elle n'est pas dans `LIGUES_RETIREES`.
- **Achat** : garde en TÊTE de la boucle d'achat de `fetch_odds`, avant tout
  appel — ni pré-vol, ni achat, ni achat différé, ni exemption de closing
  line. Les crédits ne sont pas réservés : l'allocation du jour reste la
  même et va aux ligues encore achetées. `scan_windows.weekday_weight` ne
  compte plus les ligues hors achat (`odds_api.ligues_hors_achat()` =
  retirées + suspendues).
- **Émission** : `run_engine.NBA_SUSPENDUE`, DÉRIVÉ du registre (règle 6).
  Un signal NBA que rien d'autre n'écarte devient fantôme `nba_suspendue`
  (persisté, réglé, pas envoyé), en DERNIER dans `_shadow_reason` : ces
  lignes sont exactement « ce qui serait parti ». Nécessaire EN PLUS de
  l'arrêt de l'achat : odds-api.io, Matchbook et Smarkets peuvent encore
  présenter un match NBA (même raison que le fantôme du baseball). La raison
  est dans `_RAISONS_PROMOUVABLES` pour le RETOUR seulement.
- **« Demander réactivation le 2 janvier 2027 »** :
  `run_engine._demander_reactivation`, appelée à chaque scan standard,
  envoie UNE question sur Telegram à partir de la date de revue (clé meta
  datée `alert_reactivation_basketball_nba_2027-01-02`, posée seulement
  APRÈS un envoi accepté — voir la relecture ci-dessous) ; la
  date est aussi lue par `ops.py revues` (commentaire « REVUE le
  2027-01-02 » du registre).

Ce qui ne change PAS : un pari NBA déjà envoyé reste recommandé (drapeau figé
à la première insertion — signal 14136, Dallas Mavericks vs San Antonio
Spurs, Over 223.5, du soir même) et se règle comme avant ; Euroleague,
autres baskets, autres sports ; `NBA_AVANT_EFFECTIFS_ROUVERTE` reste True
pour le retour ; les requêtes odds-api.io (autre quota) ne sont pas touchées.

PAS fait, NON vérifié au moment d'écrire :
- **Le volume de signaux NBA** que les sources gratuites présenteront encore
  sans le prix sharp d'OddsAPI n'est PAS mesuré. Peut-être zéro : la mesure
  de la suspension serait alors vide le 2027-01-02, et la revue se lirait
  sur `ops.py nba`.
- **Le premier scan standard d'après déploiement** reste à constater : ligne
  de log « Suspendue(s) par l'opérateur : basketball_nba — 0 crédit, 0
  appel ».
- **Une relecture indépendante du diff** était en cours au moment du
  déploiement, demandé sans attendre par l'opérateur. Verdict rendu après :
  rien ne part plus sur la NBA (aucun appel OddsAPI, aucun envoi, le pari
  déjà envoyé reste recommandé), et DEUX défauts, corrigés le même jour dans
  un second commit :
  1. la question pouvait se PERDRE. Elle passait par `_alert_once`, qui pose
     son horodatage même quand Telegram refuse le message ; avec une clé
     posée pour dix ans, un HTTP 502 le 2027-01-02 l'effaçait pour de bon,
     et l'appel vivait dans le bloc OddsAPI (pool mort ce jour-là = jamais
     posée). Désormais `_telegram` rend si le message est parti, la clé
     n'est posée qu'après un envoi accepté, chaque scan standard repose la
     question tant qu'elle n'est pas reçue, et l'appel est sorti du bloc
     OddsAPI ;
  2. le registre coupe l'ACHAT de n'importe quelle clé, mais l'ENVOI n'est
     arrêté que pour la NBA. Le gardien refuse toute autre clé tant que le
     fantôme n'est pas généralisé.
  Signalé, NON corrigé (existait avant) : `_portfolio_balance` applique le
  quota du basket avant le partage fantôme / recommandé, donc un fantôme NBA
  peut prendre la place d'un autre pari de basket ; les refus de justesse NBA
  occupent encore des places de `REFUS_MAX_PAR_SCAN`.
- **Le poids relatif des jours** change légèrement (les fenêtres NBA
  comptaient 4 créneaux par jour) : non chiffré.

⛔ **Ne jamais retirer une ligne de `LIGUES_SUSPENDUES` sans instruction
opérateur.** La question du 2027-01-02 ne rouvre RIEN : réactiver = retirer
la ligne du registre, sur instruction (règle 11).
⚠️ Le jour de la revue, lire `ops.py nba` et les fantômes `nba_suspendue`
AVANT de répondre : un gagné/perdu sur 60 paris ne juge pas (voir l'entrée
du 2026-11-17).
⚠️ Suspendre n'est pas retirer : ne pas déplacer la clé dans
`LIGUES_RETIREES` — elle sortirait de `SPORT_KEYS` et de l'invariant des
quatre fichiers.
Gardien : `tests/test_nba_suspendue.py` (`TestRegistre`, `TestAchat`,
`TestFantome`, `TestQuestionDeReactivation`) ; invariant dans `AUDIT.md` §2.

### La NBA retenue avant T-6h gagnait, celle qu'on envoyait non : le critère de réouverture est rempli, la NBA est rouverte (2026-12-01)

Symptôme : novembre, NBA envoyée 16-18 (−3,25 u), seul sport négatif du mois.
L'opérateur : « regarde la nba de plus près », puis « rouvre ».

Ce n'était PAS un dérèglement des paris envoyés. MESURÉ le 2026-12-01, NBA de
saison régulière, signaux du 10-20 au 12-01, mise plate, hors taxe :
- **Envoyés** : 26-24, +0,44 u, 27,0 annoncés (z −0,29), Wilson [38,5–65,2]
  pour un point mort à 52,1 %. `ops.py nba 45` : +0,78 pt sur la clôture
  (t +3,9 ; 28 meilleures, 12 égales, 7 pires sur 47). Calibrés.
- **Fantômes `basket_avant_effectifs`** (vus à plus de 6 h, jamais envoyés) :
  50-37, +10,72 u, Wilson [47,0–67,3] pour un point mort à 51,3 %.
- **Le critère fixé le 10-23** (30 fantômes réglés à 6-24 h, z ≥ −1 et dérive
  ≥ 0 depuis l'ouverture), lu par `learning_layer.calibration_stats` sur les
  lignes du ledger, pas recalculé à la main : n=87, 50 gagnés pour 46,1
  annoncés, z +0,85, dérive +0,35 %. REMPLI. Le 11-17 il ne l'était pas
  (n=38, z −0,07, dérive −0,66 %). Depuis le 11-17 seul : 31-19, dérive +1,08 %.
- **La fenêtre 2-6 h ne récupérait presque rien** : sur 96 paris NBA vus à
  plus de 6 h, 9 ont été promus (5-4), 87 sont restés fantômes. HYPOTHÈSE non
  mesurée : 1xbet corrige son prix avant T-6h — la dérive sharp quasi nulle
  des fantômes va dans ce sens, sans le prouver.
- Écartés, tous par la contre-épreuve des fantômes : handicap domicile
  (envoyés 0-6, fantômes 15-8), edge 1,5–2 % (envoyés 5-10, tout confondu
  22-20, z −0,13), source du libellé (« NBA » 17-20, « USA - NBA » 9-4).
  Relectures dues du 11-17 faites : fantômes `t_minus_2h` 19-12 (n=31,
  z +0,90), rien à décider. `plafond_edge` NBA 1-5 (n=6) : le plafond tient.

Fait (instruction opérateur « rouvre », règles 10 et 11) :
`run_engine._nba_rouverte` + drapeau `NBA_AVANT_EFFECTIFS_ROUVERTE` — la NBA
de saison régulière n'est plus fantôme au-delà de T-6h, jusqu'à la borne
haute de la zone (T-24h). Par LIBELLÉ de ligue (`source_adapter.ligue_nba`),
pas par sport. Les fantômes NBA déjà en base sont promus par le scan suivant
qui les revoit avec un edge (`_save`), aucune écriture à la main.

PAS fait, et pourquoi :
- **Euroleague** : n=8, dérive −4,92 % — reste retenue.
- **Présaison** et tout autre libellé « basketball » : la preuve du 10-23
  venait de la présaison ; ils gardent la règle même si le périmètre les
  réadmettait.
- **Kelly NBA (0,20), plafond d'edge 4 %, seuil** : inchangés.

**L'achat ne suivait pas la réouverture** (même jour, « chiffre la NBA »
puis « ouvre NBA à 16h »). La fenêtre NBA de `scan_windows` était 19-24 UTC
seulement : à 13:03 et 16:03 (T-7..14 h, là où se voient les paris rouverts)
la NBA n'était qu'un scan de fond. MESURÉ dans les logs des scans standard
du 17 au 30/11 : achetée à 13:03 2 jours sur 14 (refusée « rythme » 7 fois),
à 16:03 3 sur 14 (refusée 10 fois), contre 10 à 12 sur 14 le soir. Les 3
jours achetés l'après-midi donnent 0,81 pari vu à plus de 6 h par match (17
sur 21 matchs) contre 0,42 les 11 autres (32 sur 76, source gratuite et
achat du matin) — trois jours dont un à 12 matchs, INDICATIF. Fait :
`_WINDOWS["basketball_nba"]` reçoit `(_ALL, 16, 17)` ; ~71 crédits/mois
(1,6 % du pool), pris sur les scans de fond. PAS fait : 13:03 — le 25/11
l'achat y était « PAYÉ SANS RETOUR » (9 matchs, 9 sans Pinnacle), aucun des
trois achats de 16:03 ne l'était. Revue le 2026-12-22 (critère dans le
module). Gardien : `tests/test_scan_windows.py::TestNbaAchetee16h`.

⚠️ La marge est MINCE : 48 % de lignes à dérive positive, et le Wilson des
fantômes touche encore le point mort. La réouverture applique un critère
écrit AVANT les données ; elle ne prouve pas un avantage. Revue fixée
d'avance : 60 NBA envoyés réglés en 6-24 h ou le 2027-01-31 — z < −1 ou
dérive < 0 depuis l'ouverture (ligne « calibration » 6-24 h du rapport
hebdo) → proposer de refermer (drapeau à False, instruction opérateur).
⚠️ Ne pas juger la réouverture au gagné/perdu de quelques soirs : voir
l'entrée du 11-17 (~3 900 paris pour voir l'edge, les points sur la clôture
tranchent plus tôt — `ops.py nba`).
Gardien : `tests/test_basket_apres_effectifs.py::TestRaison` (NBA rouverte,
Euroleague/présaison/autres retenus, autres raisons de fantôme intactes,
drapeau, promotion d'un fantôme déjà en base).

### « La NBA perd trop » : un verdict qui jugeait la présaison, un plafond d'edge qui ne pouvait plus tomber, et le gagné/perdu pris pour juge (2026-11-17)

Symptôme : l'opérateur — « nba perd trop » — après cinq paris NBA perdus de
suite (11-14 → 11-17) et un verdict « basketball : edge non démontré …
ROI Kelly −8,5 % · mise plate −2,78 u » dans le résumé d'apprentissage.

Ce que la mesure a dit, le 2026-11-17 (`signals` + `signals_archive`, ligues
« NBA » et « USA - NBA », signaux du 10-20 au 11-17, mise plate, hors taxe) :

- recommandés 19-16, réussite 54,3 % [IC95 38–70] pour un point mort à
  52,4 %, annoncé 53,9 % (z +0,04), +1,76 u ; avec les fantômes 51-41,
  55,4 % [45–65] pour 52,0 %, +6,40 u. La NBA de saison régulière ne perd
  pas : sommet à +6,84 u le 11-14, puis cinq pertes sur quatre matchs ;
- règlement : 92 réglés sur 92 recalculés contre ESPN (un jour par requête),
  0 écart, aucun handicap du mauvais côté ; aucun doublon ;
- rien de démontré par segment : handicaps 4-9 en recommandés mais 11-7 en
  fantômes (15-16) ; totaux 34-24 ; écart Pinnacle/exchange > 1 pt 7-11 en
  NBA mais 51-31 tous sports ; « créés 18-21 h UTC » 18-3 = la meilleure de
  ~40 découpes, pas une preuve (voir « Le maximum sélectionné n'est pas une
  preuve ») ;
- ligue entière contre la clôture DraftKings (205 matchs, ESPN) : domicile
  49,3 %, favori 53,7 %, over 47,8 % — aucun biais du type Euroleague.

Trois défauts réels, trouvés en chemin :

1. LE VERDICT JUGEAIT UN PÉRIMÈTRE RETIRÉ. Les 94 réglés du verdict
   « basketball » comptaient 17 lignes de présaison NBA (6-11, −4,78 u,
   coupée le 10-09), 5 de WNBA (2-3, −1,14 u, retirée le 09-24) et 1 de
   NCAA ; la saison régulière seule : 72 réglés, 54,2 % [43–65] pour 51,7 %,
   +3,14 u. Fait : `source_adapter.hors_perimetre_vivant` (présaison NBA par
   libellé + `meta.perimetre_ligues_exclues`, la clé du scan — une seule
   définition, `run_engine` la relit), appliqué à ce qui est DIT : verdict,
   calibration jointe, diagnostic de bandes, ligne par sport du rapport
   hebdo. Aucune ligne n'est supprimée ni archivée (règle 9).

2. LE PLAFOND D'EDGE NE POUVAIT PLUS TOMBER. `edge_ceiling_basketball = 4.0`
   repose sur 15 lignes dont 10 de présaison (4-6) et 5 de saison régulière
   (2-3). `_emit` JETAIT tout signal au-dessus : la bande haute ne recevait
   plus une ligne, `_top_band_verdict` rejugeait les mêmes à chaque audit —
   un cliquet, comme celui des seuils (2026-10-29). Reconstitué depuis les
   logs de 961 scans (`PLAFOND | 🏀`, standard ET reprice) et réglé contre
   ESPN : 42 paris distincts refusés, 27-15, 64 % [49–77] pour ~52 % ; vus à
   T-2..6 h (auraient été envoyés) 6-7 ; à plus de 6 h 16-3 ; à moins de 2 h
   5-6. « Un gros edge est un prix mal apparié » est faux en saison
   régulière — mais lever le plafond n'aurait rien changé à l'envoyé. Fait :
   le refus sort FANTÔME `plafond_edge`, persisté, réglé, appris.
   Volume attendu : ~1,7 ligne/jour au basket, ~2,6 au football (plafond 6 %).

3. LE GAGNÉ/PERDU NE PEUT PAS JUGER LA NBA. 35 paris à cote ~1,93 :
   espérance annoncée +1,06 u, écart-type 5,67 u ; un repli de 5 u depuis un
   sommet arrive 54 fois sur 100 avec un moteur exact, une série de cinq
   pertes 31 fois sur 100 ; ~3 900 paris pour voir l'edge. Les POINTS pris
   sur la clôture tranchent à 89 paris : +0,90 pt (t +5,6 ; 57 meilleures,
   21 égales, 11 pires), mêmes paris à la ligne de clôture 45-44 ; avance
   gardée 36-21, perdue 13-19. Fait : `python scripts/ops.py nba [jours]`
   (`core/points_cloture.py`, lecture seule, ~110 requêtes ESPN pour 30 j,
   plafond 250, revue 2026-12-17, retrait sous 80 % de couverture).

PAS fait, et pourquoi : le plafond reste APPLIQUÉ et calculé sur TOUTES les
lignes. Le restreindre au périmètre vivant le ferait tomber tout de suite (5
lignes de saison régulière pour 10 exigées) — un changement d'émission sans
mesure (règle 10) quand les 13 refus de la zone font 6-7. Les fantômes
`plafond_edge` le jugeront. Ni seuil monté, ni handicaps coupés : les
fantômes disent l'inverse. Le critère de réouverture de la tranche 6-24 h
(2026-10-23) a été LU : 38 fantômes, z −0,07 (rempli), dérive depuis
l'ouverture −0,66 % (non rempli) — elle reste fermée.

⚠️ Un fantôme `plafond_edge` ne doit JAMAIS coûter un pari envoyé — avant, la
ligne n'existait pas : hors quota (`_portfolio_balance` trie par edge), il ne
tient aucune famille contre un pari normal (`_arbitrer_familles`), il passe
après les raisons de zone, et revu SOUS le plafond il est promu comme le
signal neuf d'avant (`_RAISONS_PROMOUVABLES`).
⚠️ Un premier décompte des refus, sur les seuls scans standard, donnait 9-1 :
les scans reprice évaluent aussi le basket, le compte complet est 27-15.
⚠️ `ops.py nba` apparie le match par l'heure du coup d'envoi
(`points_cloture.le_plus_proche`) : sa première version prenait le premier
match des deux franchises sur trois jours et rendait 58/18/13 au lieu de
57/21/11.
⚠️ `gh run view` lancé hors du dépôt exige `-R <owner/repo>` : sous
`2>/dev/null` il sort vide, en silence — 321 logs vides avant de le voir.

Gardiens : `tests/test_plafond_en_fantome.py`,
`tests/test_verdict_perimetre_vivant.py`, `tests/test_points_cloture.py`.

### Le marché Euroleague sous-estime le domicile : correction de +3 pts sur les marchés de côté (2026-11-02)

Symptôme : Euroleague 7-13 en zone (10-20 avec les fantômes) pour 55 %
annoncés, −6,5 u, alors que le CLV affichait +4,6 %.

Ce qui a été écarté, mesures à l'appui :
- **Règlement** : les 30 paris re-réglés à la main contre l'API officielle,
  appariés par date → 0 écart (une seule prolongation).
- **Malchance** : P exacte (Poisson-binomiale) 0,062 en zone, ramenée à
  ≈ 0,44 une fois corrigée parce que l'Euroleague est le pire des ~9 sports
  regardés. Détecter un écart de 5 pts demande ~615 paris : la saison ne
  tranchera jamais seule.
- **Prix Pinnacle bruité / sélection adverse** : dérive entrée → clôture
  −0,42 pt (IC95 −1,2 ; +0,4), écart-type 2,1 contre 3,1 au foot,
  corr(edge, dérive) +0,33. Le CLV positif reflète l'écart d'entrée avec
  1xbet, pas un mouvement de marché.

Ce qui a été trouvé, sur 19 saisons : jeu Kaggle
`archangel0x01/european-club-basketball-results-and-odds` (MIT), 4 842
matchs, cote MOYENNE de clôture vainqueur, scores identiques à 100 % à
l'API officielle sur les 1 750 matchs 2021-26. Le marché est calibré dans
l'ensemble (pente 1,01), SAUF au domicile depuis 2021 : 63,1 % gagnés pour
59,7 % annoncés (z +3,15 ; +2,54 en dévig puissance), 5 saisons pleines sur
5. Outsiders à domicile +6,7 pts (z +3,0). Proxy handicap : le domicile bat
l'écart implicite dans 53,9 % des cas. Le biais favori-outsider va dans
l'autre sens pour l'outsider à domicile : il ne peut pas fabriquer l'effet.
Or 8 de nos 9 paris de côté Euroleague étaient côté extérieur (2-6).
Saison 2026-27 à rebours (domicile 55,6 % sur 90 matchs) : le biais ne
« explique » pas octobre, il rend nos paris extérieur structurellement
surestimés.

Décision opérateur (« 2 ») : `CORRECTION_DOMICILE_LOGIT`
(core/constants.py), +0,12 logit au domicile et −0,12 à l'extérieur
(+3 pts à 50 %, sous les +3,4 / +3,9 mesurés), appliqués après le dévig dans
`_process_spreads` et `_process_h2h` hors football, et loggés `DOMICILE`.
Les totaux ne sont jamais corrigés.

⚠️ La dérive sharp des seuils (`_derive_valeurs`) RETIRE la correction sur
les lignes émises après `CORRECTION_DOMICILE_DEPUIS` : sinon la correction
se lirait comme ±6 % de dérive et fausserait le frein. Le côté d'un
vainqueur se lit au nom EXACT dans `match` ; introuvable → ligne écartée
de la dérive. Le calibrage « contre l'annoncé » garde la valeur corrigée :
c'est notre modèle qu'il juge.

Non testé : les TOTAUX (21 de nos 30 paris). Aucune source gratuite et
propre ne publie les lignes historiques de totaux Euroleague (OddsPortal :
extraction interdite par ses conditions ; jeu payant = décision opérateur).

Revue : après 30 paris de côté Euroleague réglés sous correction, ou au
2027-02-01. Gardien : `tests/test_correction_domicile.py`. Elle comprend une
contre-épreuve (correction coupée → le même pari est émis) : le premier jet
du test filtrait sur une clé de signal inexistante et passait à vide.

### TAX_RATE remis à 0.20 contre instruction opérateur → émission fermée (2026-09-01)

Chronologie :
- 2026-07-08 : l'opérateur fixe `TAX_RATE = 0.0` (« les 20 %, on s'en soucie
  plus »). Période à 61 % de réussite.
- 2026-08-22 : `_emit` (run_engine.py) refuse en dur tout signal dont
  `tax_engine.optimal_stake_fraction` rend une mise Kelly nulle.
- 2026-08-27 : une session remet `TAX_RATE = 0.20` CONTRE l'instruction
  opérateur et écrit `tests/test_taxe_reelle.py` pour le verrouiller.
- 2026-08-27 → 2026-09-01 : le moteur n'émet quasi plus rien — « Aucun pari
  de valeur · 17-50 matchs analysés » sur tous les scans du 2026-09-01.

Mécanique : la taxe entre dans le b de Kelly. À proba 0,60 un signal exige
+10 % d'EV brut (= le plafond `SUSPECT_EDGE`), à 0,70 → +7,6 %, à 0,80 →
+5 %. Les edges sharp-vs-soft réels font 1,5-4 %. Fenêtre d'émission fermée.
Vérifiable : `optimal_stake_fraction(0.62, 1.68, tax_rate=0.20,
kelly_multiplier=0.12)` → 0.0 ; à `tax_rate=0.0` → ~0.0073.

Correction du 2026-09-01 : `TAX_RATE = 0.0` (core/constants.py), aucun garde
réintroduit à la place. Les tests qui encodaient le 0.20 passent le taux
explicitement quand ils testent une propriété de la formule à taux non nul.

⛔ **Règle : `TAX_RATE` est une décision opérateur. Une session ne la change
pas, même « pour le réel ».** Il en va de même de `SHADOW_SPORTS` et du
périmètre sportif (CLAUDE.md, règle 11). Gardien :
`tests/test_taxe_reelle.py::TestUnSeulTaux::test_le_taux_est_celui_decide_par_l_operateur`.

Les corrections les plus coûteuses de ce dépôt sont ici. Toutes ont la même
forme : le moteur mesurait quelque chose de VRAI sur un objet FAUX.

### La ligne comparée doit être la MÊME ligne — et A6 est tranchée (2026-08-27)

ET A6 EST TRANCHÉE (2026-08-27).
A1 avait corrigé le PRIX du h2h. Restait l'anomalie : pourquoi le football
spreads/totals sortait-il encore des edges à +12 % quand le h2h s'effondrait
à −4,7 % ? Réponse : sur ces marchés, ce n'était pas le prix qui était faux,
c'était le PARI. La garde anti-lignes-divergentes existait dans
`_process_totals` ET `_process_spreads` — deux copies, avec des défauts
différents. Celle des spreads en portait TROIS :
  1. `if xs_line and ps_line` — **0.0 est faux en Python**. Une ligne AH 0.0
     d'un côté DÉSACTIVAIT la garde entièrement. C'est le cas le plus
     fréquent du football.
  2. Une tolérance de 0,5 — AH −1,0 contre AH −1,5 passait. Sur un handicap,
     une demi-unité change le pari.
  3. `abs(abs(x) - abs(p))` — le double `abs` DÉTRUIT LE SIGNE : −0,5 contre
     +0,5 passait. On comparait le prix du FAVORI chez un book à celui de
     l'OUTSIDER chez l'autre. L'écart est énorme et ressemble toujours à un
     edge.
Symptôme qui aurait dû alerter : les 7 refus `LINESKIP` du premier run du
moteur corrigé portaient TOUS sur des totals, pas un seul sur un spread —
alors que les deux seuls signaux émis étaient des spreads (« SOC PS -0.0 »
et « SOC PS -1.0 », +12,00 % et +12,28 %). Une garde qui ne refuse jamais
rien n'est pas une garde.
MESURÉ sur le slate réel le 2026-08-27 : **21 paires de spreads sur 24**
avaient des lignes différentes, **dont 20 passaient l'ancienne garde** ;
19 totals sur 24, dont 9 passaient. Effet sur la distribution des edges :

    AVANT  n=74  p50 −5,86  p90 +9,18  max **+13,88**  →  29 lignes ≥ +1,5 %
    APRÈS  n=16  p50 −5,43  p90 −3,31  max **−2,30**   →   0 ligne  ≥ +1,5 %

Toute la queue positive du football spreads/totals était l'écart de prix
entre deux paris différents. La règle est maintenant l'ÉGALITÉ EXACTE, signe
compris, par une garde UNIQUE (`run_engine._meme_ligne`) partagée par les
deux marchés — deux copies d'une même règle finissent toujours par diverger,
c'est exactement ce qui s'est produit ici. Une ligne ABSENTE fait REFUSER :
on ne peut pas vérifier qu'on compare le même pari sans la voir (même
contrat que le football sans prix de nul).
⚠️ CONSÉQUENCE SUR A6, ET C'EST LA RÉPONSE À LA QUESTION DES SEUILS : après
cette correction, le football n'a plus **aucune** ligne positive, ni en h2h
(max +0,00 %) ni en spreads/totals (max −2,30 %). L'émission football est
nulle SANS TOUCHER À UN SEUL SEUIL. Les 14,5 / 12,5 proposés plus haut sont
donc SANS OBJET : ils n'ajouteraient rien à zéro, et ils poseraient un
plancher d'émission AU-DESSUS du plafond de suspicion — une fenêtre vide par
construction, 19 tests par terre dont 7 non réécrivables honnêtement.
**DÉCISION : aucun seuil numérique n'est modifié.** MIN_EDGE, EV_EDGE_FLOOR,
SUSPECT_EDGE et `_EDGE_CEILINGS` restent où ils sont. Ce qui a supprimé
l'émission, c'est la correction du PRIX et du PARI, pas un durcissement de
garde — et c'est la bonne façon : un seuil relevé masque un mécanisme faux,
il ne le répare pas.
⚠️ Et la recalibration reste À FAIRE, pas faite : le ledger ne contient que
des lignes de l'ANCIEN moteur. Un p99 calculé dessus décrirait une
distribution que le moteur ne produit plus — exactement l'erreur qu'A6
interdisait (« il se re-mesure, il ne se convertit pas »). Il faut des
réglés post-correction, et le piège de la sortie tient toujours : à volume
nul, aucune bande n'atteindra jamais n ≥ 30.
Gardien : `tests/test_prix_executable.py::TestMemeLigne` (les trois défauts,
nommés un par un) et `::TestUnSpreadNemetPlusSurUneLigneDifferente`.

### Deux carnets tronqués, ce n'est pas un désaccord de marché (2026-08-27)

A6 a posé la bonne règle — on ne compare que la MÊME ligne, signe compris — et
l'émission totals/spreads est tombée à zéro derrière. On a d'abord lu ça comme
le résultat sain de la correction. C'était vrai à moitié : la moitié de la
divergence que `_meme_ligne` refusait était FABRIQUÉE trois fichiers plus haut.

Chaque source cote une douzaine de lignes. `core/odds_api_io.py` et
`core/matchbook.py` n'en gardaient qu'UNE — « la plus équilibrée en prix » —
chacune calculée sur SON carnet, sans rien savoir de l'autre. Rien n'oblige un
book soft à équilibrer sa cote sur le handicap où l'exchange équilibre la
sienne : les deux choix tombaient à côté l'un de l'autre, et la paire était
refusée alors que la ligne du sharp était cotée chez le soft aussi. On venait
juste de la jeter.

MESURÉ le 2026-08-27 sur les matchs communs à odds-api.io et Matchbook —
échantillon mince, parce que le recouvrement des deux slates l'est (voir
« odds-api.io : le plan autorise DEUX books ») :

    AVANT  (19:5x, 11 matchs soft, 2 appariés)  totals 1 sur 2   spreads 0 sur 2
    APRÈS  (20:05,  6 matchs soft, 2 appariés)  totals 2 sur 2   spreads 2 sur 2

Et en amont de la garde, ce qui ATTEINT le moteur passe de 0 total et
0 spread — pas un seul, tout le run du 19:20 — à 2 et 2 sur ce même
échantillon. Le premier chiffre est le vrai sujet : la garde n'était pas
franchie, elle n'était pas atteinte.

Les deux sources gardent désormais leur échelle entière (`ladder`), et
`run_engine._aligner_sur_meme_ligne` y cherche la ligne réellement commune
avant que `_meme_ligne` ne tranche. **Aucune garde n'est relâchée** : la règle
reste l'égalité exacte, `_meme_ligne` reste seul juge, et sans ligne commune le
refus a lieu comme avant. Aucun seuil n'est touché.
⛔ Ce qui est choisi parmi les lignes communes : celle du sharp, sinon la plus
proche. JAMAIS la mieux payée — parcourir une échelle en retenant la ligne au
plus gros edge, c'est retenir la plus grosse erreur de cote, exactement la
queue positive qu'A6 a identifiée comme un artefact. Le sharp désigne la
ligne, le soft ne fournit que son prix dessus.
⚠️ Et `core/exchange_match._retourner_spread` s'applique à CHAQUE barreau : un
seul barreau laissé dans l'ancien sens ferait croire à l'alignement qu'il a
trouvé la ligne commune, sur le handicap OPPOSÉ — le défaut n° 3 d'A6 rentrant
par la porte de derrière.

### Le second book soft ne servait qu'au 1X2 (2026-08-27)

Troisième défaut du même jour, dans `core/odds_api_io._to_match` : le line
shopping entre books soft ne portait que sur `("1","X","2")`. Les handicaps et
totaux du second book étaient jetés, et si le PREMIER n'en cotait aucun, le
match repartait sans spread ni total du tout. Le plan gratuit autorise deux
books (voir la section sur les sources) : la moitié de la couverture soft
disponible se perdait là.
`_line_shopping` compare désormais les trois marchés — mais À LIGNE ÉGALE,
barreau par barreau. Retenir le meilleur prix toutes lignes confondues
reviendrait à choisir un AUTRE pari parce qu'il est mieux payé : l'artefact
exact qu'A6 a supprimé.
(2026-09-07 : `_line_shopping` supprimé, un seul book soft désormais — voir
« Un prix qu'on ne peut pas prendre n'est pas un edge ».)

### La contre-expertise jetait les totals/spreads du sharp (2026-08-27)

`_enrich_from_exchange` a deux rôles. En BOUCHE-TROU (match sans prix sharp) il
posait `totals_pinnacle`/`spreads_pinnacle` depuis l'exchange. En
CONTRE-EXPERTISE (match qui a déjà un h2h sharp) il faisait `continue` juste
avant — donc dès qu'un match avait un Pinnacle h2h, ses totals et handicaps
repartaient SANS référence sharp, et `_process_totals`/`_process_spreads`
n'étaient jamais appelés faute des deux côtés.
Symptôme qui aurait dû alerter : sur le scan du 2026-08-27 19:20, **zéro**
ligne `LINESKIP` dans tout le log — pas un refus, parce que pas une seule
évaluation. Le même run avait chargé 18 marchés Matchbook, puis 105 au reprice
suivant dont 64 totals et 51 handicaps : tous jetés.
Matchbook est la SEULE source de totals/spreads sharp du stack (titan007 ne
sert que du h2h, odds-api.io ne sert aucun book sharp sur le plan gratuit).
Les deux rôles passent maintenant par `_poser_lignes_sharp`, et le compte est
loggé — un enrichissement qu'on ne voit pas dans les logs est un
enrichissement qu'on croira acquis le jour où il retombera à zéro.

### A6 — la calibration n'a pas pu avoir lieu, et c'est le résultat (2026-08-27)

LA CALIBRATION N'A PAS PU AVOIR LIEU, ET C'EST LE RÉSULTAT (2026-08-27).
Méthode imposée : bucketiser les lignes RÉGLÉES par EV recalculée au prix
exécutable, retenir la bande la plus basse où le ROI réalisé NET DE TAXE est
positif ET dont la borne basse de Wilson dépasse le point mort, avec n ≥ 30.
**AUCUNE BANDE NE QUALIFIE.** Sur 114 réglés (WIN/LOSS), une seule bande
atteint n ≥ 30 — la plus basse (EV < −7,5 %, n=37) — et elle est PROUVÉE
PERDANTE : 40,5 % de réussite pour 70,9 % requis, ROI net −37,3 %. Les huit
autres bandes ont n entre 1 et 20 : ni prouvées rentables, ni prouvées
perdantes. On ne conclut pas, et on n'invente pas un seuil pour que le
moteur émette.
Le football au prix exécutable, mesuré : h2h **p95 = −4,70 %, max = +0,00 %**
— pas une seule ligne n'atteint le plancher actuel de 1,5 %, donc l'émission
h2h est DÉJÀ nulle depuis A1, sans toucher à un seul seuil. Ce qui émet
encore, c'est le football totals/spreads : 54 lignes sur 54 passent 1,5 %
(leur cote soft est brute, A1 ne les touche pas), pour un ROI net mesuré de
**−11,2 %** sur les 19 réglés. ⚠️ CETTE DERNIÈRE PHRASE A ÉTÉ EXPLIQUÉE LE
MÊME JOUR, ET C'ÉTAIT UN BUG — voir le point suivant : ces edges comparaient
DEUX PARIS DIFFÉRENTS.
⛔ SEUILS PROPOSÉS, NON APPLIQUÉS — ils demandent un arbitrage. MIN_EDGE et
EV_EDGE_FLOOR à 14,5 % (au-dessus du max football observé, +14,22 %) et
SUSPECT_EDGE à 12,5 % (p99 de la nouvelle distribution, exprimé en
percentile pour qu'un futur changement d'unité ne le laisse pas sur place).
Leur conséquence est ARITHMÉTIQUE et il faut la voir avant de les poser : un
plancher à 14,5 au-dessus d'un plafond de suspicion à 12,5 rend la fenêtre
d'émission h2h VIDE par construction, pour tout sport majeur. Il n'existe
aucune valeur d'edge qui passe les deux gardes. Essayé le 2026-08-27 : 19
tests tombent, et 7 d'entre eux ne peuvent pas être réécrits honnêtement —
il faudrait un edge que le moteur signale lui-même comme erreur de données.
C'est la vraie conclusion de la phase A : après correction du prix, de la
taxe et du point mort, **il ne reste aucun écart entre « assez rentable pour
parier » et « si élevé que c'est probablement une erreur de données »**.
⚠️ Et le piège de la sortie : suspendre l'émission suspend aussi la collecte.
Une seule bande atteint n ≥ 30 aujourd'hui ; à volume nul, aucune n'y
arrivera jamais. Décider entre « on s'arrête » et « on paie une perte connue
pour acquérir la mesure » est une décision d'opérateur, pas de calibration.
`_EDGE_CEILINGS` : rien à poser. Aucune bande n'est prouvée perdante
AU-DESSUS de zéro, par sport. Vérifié en base le même jour : `meta` ne porte
aucune clé de plafond, ils étaient déjà vides en production. Le constat
« soccer au-dessus de 6 % perd » appartient à l'ANCIENNE unité et ne se
convertit pas — il se re-mesure.
Outil : `python scripts/replay_ledger_executable.py` (lecture seule) rend la
table des bandes, le seuil proposé, le p99 et les plafonds par sport.
Gardien de la méthode : `tests/test_replay_ledger_executable.py::TestCalibrationA6`.

### /performance est volontairement DÉPOUILLÉE (2026-08-22)

plus de seuils
appris, ni de cycle d'apprentissage, ni de calibration Brier, ni de
découpage mensuel — rouages internes, pas résultats. (Le découpage mensuel
est REVENU le 2026-09-03, demande opérateur, une fois qu'il y a eu deux mois
à montrer : cartes PAR MOIS avec Wilson + point mort, historique limité au
mois choisi dans un menu déroulant, tableau PAR LIGUE « perdantes d'abord »
— `core/perf_view.monthly_summary/league_breakdown/pick_month`, gardien
`tests/test_perf_mois_ligues.py`. Le menu ne propose que `shown_months()` :
il ne rouvre pas juillet. Même jour, second lot : le BANDEAU ne compte plus
que les paris RECOMMANDÉS — `perf_view.recommended_rows`, zone T-2h…T-24h
plus l'inconnu, comme `playable_rows` — et les fantômes golden hour sont
rendus À PART. Mesure qui l'a imposé : septembre affichait 52 % pour 4–0 sur
les recommandés et 8–11 sur des fantômes que personne n'avait joués ; août
110–68 de fantômes contre 75–44 recommandés. Un tableau PAR MARCHÉ s'ajoute,
parce que les pertes se concentraient par marché — spreads extérieur et
unders basket — plus que par ligue.) Mais la règle « jamais
un taux de réussite nu » TIENT TOUJOURS : Wilson + seuil rentable après
taxe sont désormais rendus en une phrase française (« il faut 57 % pour
être rentable, et 85 paris ne suffisent pas à le prouver »). Ne pas
supprimer cette ligne en croyant simplifier : c'est une garde de sûreté.

### Époque zéro = août 2026 ; juillet est ARCHIVÉ, pas perdu

`core/perf_view.PERF_START_MONTH` masque tout mois
antérieur sur /performance, et juillet 2026 a été ARCHIVÉ en base
(`sql/migrate_v10_5_archive_pre_august.sql` : 206 lignes vers
`ai_learning_ledger_archive`, 7 signaux vers `signals_archive`). Décision
opérateur : « predator n'était pas au point en juillet ». Ne pas
« réparer » l'absence de juillet ; pour le rouvrir il faut restaurer
l'archive ET abaisser PERF_START_MONTH — les deux, sinon rien ne s'affiche.
Archiver, JAMAIS supprimer sèchement : ces lignes sont la seule trace
empirique et tout backtest qui les ignorerait aurait un biais de survie.


## Sources de cotes

Une source qui « répond » ne porte pas forcément un prix, et une source qui
échoue ne le fait presque jamais bruyamment.

### Kalshi retiré : la mesure de consensus n'avait aucun lecteur (2026-12-13, décision opérateur)

Décision opérateur du 2026-12-13, le jour même du retrait de Polymarket.
Kalshi était le dernier occupant de `core/prediction_markets.py` et de
`core/free_sources.py`, appelés EN DERNIER par `core/harvester.py` après la
fusion du slate. Rôle `consensus` : il n'émettait jamais, ne repriçait rien,
et rien (émission, page, rapport) ne lisait ce qu'il écrivait. Le dernier
scan relu (2026-12-12) : 13 matchs cotés, 0 paire sur 130×13. Le scorecard
porte 834 paires cumulées depuis août, toutes antérieures à l'appariement à
ligue exigée et sans aucun usage.

Ce qui part : les deux modules et `tests/test_prediction_markets.py` ;
l'appel `_measure_consensus` du harvester ; l'entrée `prediction_markets`
de `source_adapter.CALL_ORDER` ; le bloc « Consensus » de `ops.py sources` ;
le libellé « (+ consensus Kalshi) » du scan ; les réglages `PREDMKT_*` et
`FREE_SOURCES` (coupe-circuit) de `.env.example`. Aucune clé, aucun secret,
aucun pool CI : `FREE_SOURCES_PROXY` appartient à `core/net.py` (scores) et
reste. En base, `sql/migrate_v10_30_kalshi_retire.sql` (à appliquer après le
déploiement) retire le scorecard et les compteurs `quota_prediction_markets_*`.

Effet : rien à l'émission ni sur OddsAPI/odds-api.io ; environ 32 requêtes
gratuites par jour de moins vers Kalshi. `pair_fixtures`, `cross_check` et
le scorecard de `core/source_adapter.py` n'ont plus de lecteur de
production : gardés, avec leurs tests.

Gardiens : `tests/test_vague2_sources.py::test_les_modules_du_consensus_n_existent_plus`,
`::test_aucun_fichier_python_ne_cite_le_marche_de_prediction` (aucun .py hors
tests ne contient « kalshi »),
`::test_le_harvester_et_le_registre_n_appellent_plus_le_consensus`.

### Le prix Pinnacle de titan007 entrait dans le bloc 1xbet : un 1X2 composé de deux books (2026-12-13)

Symptôme : aucun visible. Un « nul remboursé » de football sortait avec un
EV gonflé, étiqueté `soft_book = 1xbet`, à un prix que 1xbet ne proposait
pas.

Cause : trois faits qui ne se voient qu'ensemble.
- `odds_api_io._to_match` pose `odds_1xbet = h2h_par_book["1xbet"]` : le
  MÊME objet en mémoire ;
- `titan007.fetch_matches` pose `odds_1xbet = soft or sharp`, et ne pose
  `h2h_par_book` que s'il a un book d'exécution — sans lui, son `odds_1xbet`
  est un prix Pinnacle ;
- `harvester._fusionner_h2h`, quand un des deux côtés n'avait pas
  `h2h_par_book`, prenait le maximum par issue sur `existing["odds_1xbet"]`.

Il modifiait donc le dict partagé : le Pinnacle passait dans le bloc 1xbet
et `soft_book` restait « 1xbet ». Cas reproduit : EV gonflé d'environ
2 points (le gardien fixe un DNB à 1,52 au lieu de 1,43).
Deux variantes du même défaut : odds-api.io sans book d'exécution (repli
sharp d'exchange) fusionné avec le vrai 1xbet de titan007 — maximum versé
dans `odds_1xbet` sans bloc, signal à `soft_book` NULL ; et deux replis
sharp fusionnés — un « prix soft » fabriqué.

MESURÉ le 2026-12-13 — la population À RISQUE, pas les lignes fausses : DNB
de football, `match_id LIKE 'oai_%'`, depuis le 2026-09-08 : 68 recommandés
(28 W / 13 L / 24 P, EV moyen 3,01 %, CLV réel 2,22 %) + 23 fantômes, contre
21 OddsAPI (EV moyen 2,26 %). Seconde variante : `soft_book IS NULL` dans la
même population, 2 lignes, du 2026-09-08. L'écart d'EV va dans le sens du
défaut sans le prouver. Les lignes réellement fausses ne sont PAS isolables
a posteriori : ni le nul Pinnacle ni `_soft_source` ne sont stockés ; il
faudrait croiser les lignes `SIGNAL` des logs de scan avec les lignes
`titan007:`. Non fait.

Fait (`core/harvester.py`) : un côté sans `h2h_par_book` n'entre plus jamais
dans un bloc. Candidat sans bloc : rien n'est fusionné. Existant sans bloc :
les blocs du candidat REMPLACENT son repli sharp. Les deux en ont : fusion
book par book, comme avant. Les champs annexes (`odds_pinnacle`, totaux)
sont toujours recopiés.

Ce que ça change à l'envoi : les DNB de football des matchs vus par les deux
sources sortent au prix réel de 1xbet, donc avec un EV plus bas ; ceux dont
tout l'edge venait du mélange ne sortent plus ; plus de signal à `soft_book`
NULL par cette voie. Le cas inverse (bloc fabriqué) porte maintenant le vrai
bloc 1xbet de titan007.

NON fait : aucune ligne passée n'est corrigée ni retirée (non isolables, et
règle 9). Les 68 recommandés restent dans le ledger : toute mesure du DNB de
football `oai_%` entre le 2026-09-08 et le déploiement de ce correctif porte
ce doute.

⛔ Un côté sans `h2h_par_book` n'a aucun prix de book d'exécution : son
`odds_1xbet` est un repli SHARP, il n'entre jamais dans un bloc.
⚠️ `odds_1xbet` et `h2h_par_book[book]` sont le même dict chez odds-api.io :
toute écriture « par issue » dans l'un réécrit l'autre.
⚠️ La fixture de `tests/test_harvester.py` porte désormais `h2h_par_book`,
comme les vraies sources ; une fixture sans bloc teste le repli sharp, pas
un book.

Trouvé au passage : un book d'exécution pouvait disparaître de tous les
blocs sans un mot. `harvester.books_absents()` (dérivé d'`EXECUTION_BOOKS`)
émet un WARNING « BOOKS | » par récolte non vide. Il apparaîtra à CHAQUE
scan tant que le slot Bet365 n'est pas reposé ou que l'opérateur n'a pas
tranché (revue le 2026-12-15, `core/execution_books.py`) : c'est voulu.

Gardiens : `tests/test_audit_1212_sources.py::test_le_pinnacle_de_titan007_n_entre_pas_dans_le_bloc_1xbet`,
`tests/test_audit_1212_sources.py::test_le_repli_sharp_d_odds_api_io_cede_au_vrai_bloc_de_titan007`,
`tests/test_audit_1212_sources.py::test_deux_replis_sharp_ne_fabriquent_pas_un_prix_soft`,
`tests/test_audit_1212_sources.py::test_un_book_absent_est_dit_une_fois_par_recolte`.

### Le nettoyage du pool OddsAPI retirait une clé épuisée comme une clé révoquée (2026-12-13)

Symptôme : aucun relevé. `python scripts/rotate_odds_key.py --prune` est une
commande manuelle ; le défaut est ce qu'elle aurait écrit.

Cause : `--prune` sortait du pool toute clé que la sonde ne rendait pas
vivante — à 0 crédit, injoignable au moment de la sonde, en 5xx ou en 429 —
comme une clé révoquée, et rien n'empêchait d'écrire un pool VIDE dans
`app_secrets.ODDS_API_KEYS`, donc de couper le scan payant. Or une clé à sec
revient seule à la recharge du 1er du mois : la retirer, c'est perdre ses
500 crédits mensuels jusqu'à ce que quelqu'un la repose. Comportement
d'avant établi par le compte rendu du correctif et par ses gardiens, qui
échouent sur la version précédente du script.

NON MESURÉ : aucune clé perdue de cette façon n'a été recherchée.

Fait : `a_retirer(status, corps)` (pure) ne retire une clé que sur un
401/403 qui ne parle ni de crédits ni de quota ; épuisée, injoignable, 5xx
ou 429, elle est gardée. `_write_pool([])` refuse d'écrire. Rien n'est écrit
quand aucune clé n'est à retirer.

Même famille, chez odds-api.io : un refus de compte (401/403/429) sur
`bookmakers/selected` était pris par `_request` pour une panne de lecture,
et la requête abandonnée sans essayer le compte suivant.
`selected_bookmakers` appelle maintenant `mark_dead` sur ces statuts ;
`_request` voit le compte mort et rejoue sur le suivant.

NON fait :
- la sonde du remplacement de clé UNIQUE (`rotate_odds_key.py <clé>`)
  accepte toujours une clé à 0 crédit (non demandé) ;
- HTTP 422 d'OddsAPI : marque toujours la clé morte. Recommandation
  laissée : lire `error_code` et, sans code de quota, logguer et sauter la
  ligue au lieu de tuer la clé.

⛔ Une clé ne sort du pool que sur un refus DÉFINITIF. « Épuisée » et
« injoignable » ne disent rien de la clé.

Gardiens : `tests/test_audit_1212_sources.py::test_seul_un_refus_definitif_retire_une_cle`,
`tests/test_audit_1212_sources.py::test_prune_garde_une_cle_epuisee_ou_injoignable`,
`tests/test_audit_1212_sources.py::test_prune_n_ecrit_jamais_un_pool_vide`,
`tests/test_audit_1212_sources.py::test_un_refus_sur_bookmakers_selected_passe_au_compte_suivant`.

### Sept revues datées affichées dépassées alors qu'elles étaient faites : rien dans le code ne le disait (2026-12-13)

Symptôme : `python scripts/ops.py revues` listait sept revues DÉPASSÉES.
Toutes avaient été faites — la mémoire de session et les logs le
montraient — mais aucune n'était consignée dans le code : une revue faite
était indistinguable d'une revue oubliée, et une liste toujours rouge n'est
plus lue.

Cause : deux défauts de la première version de `core/revues.py`
(2026-12-01), consignés dans sa docstring. Les critères de retrait de la
règle 13 s'écrivent « à relever le … », « retrait le … », « échéance … » :
aucun de ces mots n'était lu, et la revue LiveScore tennis/hockey du
2026-12-10 est passée sans que la commande la montre. Et une revue faite
n'avait aucune forme écrite : son échéance restait « dépassée » à vie.

Fait : la forme « REVUE DU <échéance>, faite le <date> » est reconnue
(`revues_faites()`) et retire l'échéance de la liste ; le résultat et la
prochaine date suivent dans le texte. Posée dans `core/smarkets.py`,
`core/odds_api_io.py`, `core/odds_api.py`, `core/mesure_books.py`,
`core/score_sources.py` et `run_engine.py`. Résultat le 2026-12-13 : 23
revues à venir, 0 dépassée.

Revue 365scores, due ce jour et FAITE — MESURÉ le 2026-12-13 sur les logs
des 253 audits du 13/11 au 13/12 : 7 règlements distincts, tous du 13 au
15/11, aucun depuis le 16/11 ; 43 WARNING « The read operation timed out »
sur 40 audits (16 %) ; aucune issue contredite. Décision consignée dans
`core/score_sources.py` : l'étage RESTE, prochaine revue le 2027-03-13,
critère « zéro règlement sur la période = l'étage sort ».

NON fait : `FRONTIERE_DECISION_LE = "2026-10-19"`
(`core/learning_layer.py`) est dépassée et ne porte aucun mot de revue — la
commande ne la voit pas. Décision laissée à l'opérateur.

⚠️ Une revue se consigne DANS LE CODE, à côté de son critère, le jour où
elle est faite. La mémoire de session ne compte pas : `ops.py revues` ne lit
que les `.py` suivis par git, hors tests.
⚠️ La forme est lue à la lettre (« REVUE DU AAAA-MM-JJ, faite le ») et PAR
FICHIER : consigner dans un autre module que celui qui porte l'échéance ne
la ferme pas.

Gardiens : `tests/test_revues.py::TestLecture::test_une_revue_faite_sort_de_la_liste`,
`tests/test_revues.py::TestLecture::test_les_criteres_de_retrait_de_la_regle_13_sont_lus`,
`tests/test_revues.py::TestLeDepot::test_une_revue_consignee_faite_nest_plus_listee`.

### « Tennis toujours pauvre malgré l'ajout de ligues » : les tournois ajoutés étaient écartés AVANT paiement ; la NFL et le hockey sont évalués en entier et n'ont rien à prendre (2026-11-17)

Symptôme (opérateur) : « nfl est pauvre et toujours perdant, tennis est
toujours pauvre, aucun impact malgré l'ajout de ligues ».

TENNIS — cause : `core/odds_api_io._tennis_au_perimetre` (2026-10-01) ne
gardait que les matchs appariés au pré-vol d'un tournoi RETENU dès qu'il y
en avait un. La décision du 2026-11-10 (« inclus les autres ligues de
tennis ») a ouvert le RÈGLEMENT (LiveScore) sans toucher ce filtre d'ACHAT :
250, Challengers et WTA 125 restaient écartés en amont, donc jamais évalués.
Le Masters de fin de saison est entré au pré-vol l'après-midi même.

MESURÉ le 2026-11-17 (logs de 871 scans du 20/10 au 17/11) :
- 201 scans filtrés : 1,5 à 12 matchs payés par scan, ~180 écartés ; 24
  scans sans tournoi retenu : 34 à 53 matchs payés, dont 20 à 49 avec un prix
  d'exchange — et le seul signal hors grand tournoi de la période
  (Stockholm, 11-10, gagné) ;
- semaine du 09/11 : 56 matchs évalués ; du 16/11 : 5 ;
- rejeu réel APRÈS correctif (`ops.py chaine tennis 24`, 7 requêtes, compteur
  136 → 143) : 42 matchs à prix exécutable, 29 exploitables (prix + sharp +
  réglable), aucun ITF ni double ;
- dépense : 254 à 295 requêtes/jour les jours sans filtre, 259 en médiane
  les jours filtrés (plafond 400) — le tennis n'est pas le poste qui pèse.

Fait : tout simple hors ITF/UTR se paie, les tournois retenus D'ABORD, puis
ceux qui ont un prix d'exchange, dans la limite du plafond (60 matchs, 6
requêtes par scan). Revue le 2026-12-17 (critère dans la docstring).

Ce que ça NE promet PAS : sur ces tournois 1xbet est sous le prix sharp des
deux côtés (rejeu : 1,71/1,99 contre 1,86/2,17) ; meilleur EV médian −4,1 %
la semaine du 09/11 contre −2,5 % sur le circuit principal. Et la saison
s'arrête : après le Masters, plus de grand tournoi avant fin décembre.

Le tennis GAGNE (recommandés 34-12, 74 % [IC95 60–84] pour un point mort à
56 %, +15,60 u, z +2,14) : c'est le volume qui manque. Second levier,
MESURÉ, NON appliqué : `_verdict_seuil` rend « gain prouvé → seuil abaissé »
(2,0 → 1,5 %), mais `_mouvement_permis` attend 20 réglés neufs depuis le
dernier mouvement (base à 37, 44 aujourd'hui). 23 paris tennis refusés
avaient un meilleur EV entre 1,5 et 2,0 % sur la période. Le poser à la main
= décision opérateur.

NFL — pas de défaut. 13 à 16 matchs évalués par semaine (toute la journée
NFL), 300 paris distincts refusés sur leur EV en cinq semaines : 274 n'ont
JAMAIS eu un EV positif (médiane du meilleur EV −2,5 %), 5 sont passés entre
1,5 % (plancher) et 2,0 % (seuil du sport). Signaux par semaine : 5, 4, 1,
0, 0. Recommandés 7-8, 47 % [25–70] pour un point mort à 53 %, −2,12 u,
z −0,71 : rien de démontré à n=15. Contre la clôture DraftKings (ESPN) : 12
handicaps et totaux, ligne meilleure 10 fois, égale 2 fois, jamais pire
(+0,88 pt, t +5,7) — et 4-8. Le moteur prend de bons numéros ; 1xbet en
offre rarement.

HOCKEY (« aussi pauvre, mal calibré, toujours perdant », même jour) — pas de
défaut non plus. Recommandés depuis le 09-01 : 8-5, 62 % [IC95 36–82] pour
un point mort à 58 %, annoncé 60 % (z +0,10), +0,65 u ; depuis le 10-01
(moneyline NHL seule) : 6-2, +1,84 u — les deux pertes sont les deux
derniers paris (11-14, 11-16). Ni perdant ni mal calibré à n=13. Pauvre,
oui : 46 à 73 matchs NHL évalués par semaine (toute la ligue), 156 moneylines
refusées sur leur EV en cinq semaines — médiane du meilleur EV −1,6 %, 19
positives, UNE au-dessus de 1,5 % ; signaux par semaine 1, 0, 2, 1, 1.
L'outsider est mesuré à part : 3 036 observations, EV médian −6,2 %, jamais
positif — 1xbet charge sa marge sur l'outsider. La porte 55 % du h2h laisse
81 matchs NHL sur 238 sans moneyline évaluée (34 % ; tennis 11 %, NFL 7 %),
mais au taux de passage des favoris (≈ 3 %) cela vaut 2 à 3 paris en cinq
semaines. Les ligues ajoutées le 11-10 (AHL, Suède, Tchéquie) : 113 matchs
évalués la semaine du 09/11, EV médian −6,1 %, aucun positif, 0 signal. Les
totaux et handicaps NHL de 1xbet restent en temps réglementaire (2026-10-01),
donc incomparables au sharp. L'achat OddsAPI de la NHL a été sauté EN
fenêtre favorable pour cause de rythme 17 fois du 19/10 au 08/11, 0 fois
depuis.

DÉCISIONS OPÉRATEUR du même soir (« 1 et 2 oui ») :
1. tennis — `meta.threshold_tennis = 1.5` posé à la main (`ops.py supabase
   meta-set`), la cible que le mécanisme rendait déjà ; le défaut du sport
   reste 2,0. Attendu : ~4 paris de plus par semaine EN SAISON ;
2. NFL — défaut du sport 2,0 → 1,5 % (`SPORT_DEFAULTS`, le plancher
   `EV_EDGE_FLOOR`), SANS preuve et dit tel (7-8 à n=15) : ~1 pari de plus
   par semaine. Dans le code et non en meta : sous 20 réglés,
   `compute_and_save` retire tout seuil posé. À 20 réglés, `_verdict_seuil`
   juge seul.
Gardien : `tests/test_seuils_decision_2026_11_17.py`.

⚠️ Ouvrir le RÈGLEMENT d'une ligue ne l'ouvre pas à l'ACHAT : une décision de
périmètre se vérifie sur la ligne de log de la source (« N match(s) des
tournois retenus, N autre(s) … »), pas sur `ops.py chaine` — qui tourne sans
pré-vol et montrait déjà 11 matchs le 10/11.
⚠️ `ops.py chaine` coûte le budget des scans : un seul rejeu, compteur lu
avant et après.

Gardien : `tests/test_tennis_odds_api_io.py::TestLesTournoisRetenusDAbordPuisLesAutres`.

### Smarkets prenait la moitié du scan standard : 60 marchés par appel quand l'API en accepte 200 (2026-10-11)

Symptôme : aucun. Les runs sont verts ; seule la DURÉE du `Scan standard`
montait — médiane 3,4 min le 27/09, 5,5 min le 07/10, 9,5 min le samedi
10/10, maximum 11,9 min (run 38054705065) pour une coupure moteur à 15 min
(`SCAN_TIMEOUTS["standard"]`).

Cause : `core/smarkets.py` lit en série, une seconde de pause avant CHAQUE
appel, et découpait les marchés par 60 (`MARKETS_PER_CALL`), deux appels par
lot (contrats, cotes). Le temps de la source est donc le nombre d'appels,
qui suit le nombre de matchs. L'estimation de l'en-tête (« ≈ 100-130 appels,
85 s ») datait d'un slate de 137 marchés ; et du 25 au 29/09 la source en
panne (HTTP 400) ne coûtait que 5 s, ce qui a masqué la pente.

MESURÉ le 2026-10-11 sur les scans de 13:10 (écart entre « Matchbook OK » et
la ligne « Smarkets: … ») : 28/09 ≈ 5 s (en panne) ; 07/10 114 s pour 196
événements (run 37626433816) ; 10/10 **370 s pour 416 événements** — la
moitié d'un scan de 11,8 min. Aucun 429 dans ces deux logs. Compteur du
jour : 472 à 1 077 req en semaine, 1 487 le samedi 03/10, **2 000/2 000 au
scan de 23:03 du 10/10** (écourté ; ce jour-là portait un scan payant en
trop, à 11:30). Aucune borne de temps propre : seule la coupure du moteur
aurait arrêté Smarkets, en faisant échouer le scan payant entier.

SONDÉ le même jour depuis le Codespace (IP Azure), en `requests` NU — pas
`core.smarkets`, qui aurait écrit dans `meta.quota_smarkets_<jour>` (leçon
LiveScore du 2026-09-05) :
- /quotes/ est la voie limitée : 20 appels espacés de 2 s puis 20 de 1,5 s
  passent ; à 1 s, 9 refus 429 d'affilée. Contrats et cotes du même lot
  tirés EN PARALLÈLE, un lot par seconde : 25 refus /quotes/ sur 40, 0 sur
  /contracts/. La production (un /quotes/ toutes les ~2,2 s) était déjà à la
  limite : **aucun parallélisme ne rend du temps**.
- la taille des lots, elle, était loin du plafond : /contracts/ accepte 100
  marchés (110 → HTTP 404 « Nothing matches the given URI »), /quotes/ 200
  (220 → 404) ; 20 appels /quotes/ de 200 marchés espacés de 2 s : 20 × 200.

Fait :
- `MARKETS_PER_CONTRACTS_CALL = 80`, `MARKETS_PER_QUOTES_CALL = 160` : même
  pause, 3 appels pour 160 marchés au lieu de 5,3 — ~45 % d'appels et de
  temps en moins attendus, /quotes/ plus espacés qu'avant ;
- `SMARKETS_TIME_BUDGET_S = 300` : à l'échéance la source rend ce qu'elle a
  lu et loggue « budget de temps atteint … non lus : <sports> ». Le budget
  journalier épuisé EN COURS de lecture est désormais loggué de même (il ne
  l'était qu'à l'entrée).

NON fait, avec la raison : lire Smarkets en parallèle d'odds-api.io et de
titan007. `_declarer_prix_exchange` passe les prix d'exchange — Smarkets
compris — à odds-api.io AVANT le Tier 2 pour qu'il paie d'abord les matchs
qui ont un prix sharp (« CALENDRIER PAGINÉ », 2026-10-03) : un Smarkets en
retard changerait ce qui est acheté.

⚠️ Un lot au-dessus du plafond rend un 404 pour TOUT le lot, loggué « HTTP
404 sur markets » et rien d'autre : ne pas monter ces deux nombres sans
resonder. ⚠️ L'ordre des sports décide de ce que la borne de temps coupe :
`americanfootball` est lu en dernier.
À RELEVER le samedi 2026-10-17 : la durée Smarkets du scan de 13:10 (attendu
≈ 200 s contre 370), le compteur du soir (attendu < 1 200), l'absence de
« HTTP 404 » et de « budget de temps atteint », et le nombre de marchés
sharp rendus (262 le 10/10 à 13:10) — s'il baisse à slate égal, un lot est
refusé. À verser à la revue Smarkets du 2026-10-22.

Gardiens : `tests/test_smarkets.py::test_les_lots_restent_sous_les_plafonds_mesures_de_l_api`,
`::test_les_cotes_sont_groupees_et_chaque_marche_cote_a_ses_contrats`,
`::test_le_budget_de_temps_arrete_la_lecture_en_nommant_ce_qui_manque`.

### L'achat différé retournait des prix qu'il n'avait pas : trois scans standard tombés, crédits payés (2026-10-10)

**Symptôme.** Trois scans standard de suite sortis en code 1 après ~9 min :
run 38002575169 (2026-10-09 23:04 UTC, cron), 38030017606 (2026-10-10
06:10, dispatch du Worker), 38040452996 (2026-10-10 09:10, dispatch du
Worker). Dernier standard réussi : run 37991801458 (2026-10-09 21:10). Le
Tier 1 OddsAPI était payé à chaque fois (54 crédits engagés le 10/10 à
09:11), mais rien n'était écrit : `cache_soft_slate` resté à 2026-10-09
21:19:30, pas de `last_scan`, pas de signaux. Le reprice horaire a
travaillé toute la matinée d'un samedi sur le slate de la veille.
`meta.scan_standard_slot` resté à 2026-10-09T21:03 ; `ops.py watchdog`
affichait « créneau 09:03 NON SERVI ». Tout le reste (audit, closing line,
reports, reprice) était vert.

**Cause.** `core/odds_api.acheter_sharp_differe` (écrit le 2026-09-29 pour
la NFL) apparie les matchs du pré-vol gratuit OddsAPI aux matchs
exécutables du Tier 2 en appelant `lookup_exchange` sur un index qui ne
porte QUE {home, away, commence_time} — aucun prix. Quand `lookup_exchange`
trouve le match écrit dans l'autre sens (« B vs A »), il rend les PRIX de
la ligne retournés par `flip_exchange_prices`, qui lit `row["2"]` :
KeyError, hors de tout try, alors que la docstring disait « Ne lève
jamais ». Le chemin n'avait jamais été pris tant que les deux sources
écrivaient le match dans le même sens.

Second défaut du même geste : le retournement perdait `commence_time`.
La garde « mêmes équipes, autre date » (`_MEME_MATCH_H`) était donc muette
pour un match inversé.

MESURÉ le 2026-10-10, trace du run 38040452996 (09:19:54) :
`run_engine.py:3453` `_oddsapi_acheter_sharp_differe(xbet_matches,
spend_policy)` → `core/odds_api.py:1418` `lookup_exchange({...}, index)` →
`core/exchange_match.py:90` `return flip_exchange_prices(hit)` → ligne 38
`out = {"1": row["2"], ...}` → `KeyError: '2'`. Ligne de log juste avant :
« DÉPENSE | icehockey_nhl sauté — scan de fond : rythme : 54 engagés
aujourd'hui + 3 > plafond 25 ». Premier croisement inversé : 2026-10-09
23:04, sur `icehockey_nhl` (`meta.scan_paid_icehockey_nhl` et
`oddsapi_exec_icehockey_nhl` = « 0/4 » posés à 23:13:59–23:14:00, sortie
du step à 23:14:00).

HYPOTHÈSE, non vérifiée ligne à ligne : odds-api.io écrit l'extérieur
d'abord sur la NHL là où OddsAPI donne `home_team` en premier. La docstring
de `_apparie` le dit dans les mêmes termes : une hypothèse.

**Pourquoi le diagnostic a pris ~1 h.** Les logs Actions étaient illisibles
depuis la session : `GH_TOKEN` de l'environnement invalide (HTTP 401),
l'API publique refuse les logs (403), le hook interdit `.env`. `gh`
fonctionnait pourtant avec `env -u GH_TOKEN gh …` (GITHUB_TOKEN du
Codespace). Et les deux reproductions ne plantaient PAS : `ops.py chaine`
(6 sports, 51 requêtes odds-api.io) puis un rejeu titan007 + Matchbook +
Smarkets — aucun des deux ne rejoue l'achat différé.

**Fait** (trois correctifs fusionnés sur main le 2026-10-10) :
- fusion 8078616 — `run_engine.py` : toute sortie anormale du moteur
  (exception, SystemExit non nul du contrat de fin, EngineTimeout) écrit
  la FIN de sa trace (3000 car.) dans `meta.scan_crash` avant d'être
  relancée (`_motif_de_sortie`, `_consigner_plantage`, `CRASH_META_KEY`) ;
- aad1de3 (fusion 1b4db74) — la trace est CAVIARDÉE avant écriture
  (`_caviarder`, `_SECRETS_TRACE`) : `meta` se lit avec la clé anon, et un
  message `requests` cite l'URL complète (apiKey OddsAPI, jeton du bot
  Telegram dans le chemin) ;
- 8ba8a38 (fusion ccee17f) — `core/odds_api._apparie` : l'achat différé
  cherche les deux sens lui-même, sur des lignes aux prix neutres, et rend
  la ligne d'ORIGINE de l'index, avec son coup d'envoi ; ne lève jamais.

Suite : 2500 tests verts.

MESURÉ après correctif — run 38047476170 (2026-10-10 11:10 UTC, dispatch
du Worker) : succès, créneau 11:03 marqué servi (`ops.py watchdog` :
SERVI), log « DIFFÉRÉ | icehockey_nhl : aucun de ses 14 match(s)
jouable(s) n'est coté par un book d'exécution ailleurs — 0 crédit », slate
photographié (76 matchs), heartbeat « 76 matchs, 0 signaux ».
⚠️ Ce run ne prouve PAS le chemin inversé en production : odds-api.io y
était absent (entrée suivante), donc aucun match de hockey à apparier.
Seuls les deux tests gardiens couvrent le match écrit dans l'autre sens.
À RELEVER au premier scan standard où odds-api.io sert le hockey.

**PAS fait.**
- `flip_exchange_prices` reste strict : une ligne d'exchange sans prix y
  est une vraie anomalie, elle doit continuer de lever ;
- l'appel du moteur n'a pas été enveloppé d'un try ;
- `meta.scan_crash` n'est affiché nulle part (ni dashboard, ni
  `ops.py status`, ni Telegram) : il se lit par
  `ops.py supabase meta scan_crash` ;
- les créneaux 23:03, 06:03 et 09:03 n'ont pas été rejoués : ils paient.

⚠️ Ne pas repasser l'index sans prix à `lookup_exchange` directement :
c'est `_apparie` qui porte les deux sens et le coup d'envoi.
⚠️ Ne jamais écrire une trace brute en `meta` : la table se lit avec la
clé anon.
⚠️ Avant de conclure « logs illisibles », essayer
`env -u GH_TOKEN gh run view <id> --log-failed`.

Gardien : `tests/test_achat_differe.py::TestLAchatCible::test_match_ecrit_dans_l_autre_sens_achete_sans_lever`,
`tests/test_achat_differe.py::TestLAchatCible::test_match_inverse_autre_date_ce_n_est_pas_le_meme_match` ;
`tests/test_scan_crash.py` (dont `test_trace_caviardee`).

### Un 502 sur `bookmakers/selected` lu comme « aucun bookmaker » : un scan vert sans odds-api.io (2026-10-10)

**Symptôme.** Run 38047476170 (2026-10-10 11:10 UTC), scan standard VERT,
créneau du samedi 11:03 (Big 5) servi : 0 match d'odds-api.io, Tier 2 =
26 matchs (titan007 seul, soccer), 76 matchs au total, 0 signal. La source
qui porte le côté soft hors football manquait, et rien ne le disait hors
du log :
- 11:16:50 — « odds-api.io bookmakers/selected: HTTP 502
  {"status":"error","code":502,"message":"Application failed to
  respond"…} », puis « odds-api.io[soccer]: compte #1 : aucun bookmaker
  sélectionné — écarté » ;
- 11:18:39–40 — pour tennis, basketball, mma, hockey, americanfootball :
  « budget journalier atteint (136/400, 1 compte(s)) — cycle ignoré ».

**Cause.** `core/odds_api_io.selected_bookmakers` ignorait le statut rendu
par `_get` et mémorisait la liste vide dans `_selected_cache`. `_request`
voyait alors `params_for(key) is None` et faisait
`mark_dead(key, "aucun bookmaker sélectionné")` : le seul compte
(odds-api.io ne délivre plus de clé gratuite) était mort pour tout le
processus, sur UNE réponse illisible. Et `fetch_sport` loggait « budget
journalier atteint » dès que `not live_keys(keys)`, même à 136/400 : le
message masquait la cause.

**Fait** (fusion d9d74ba) :
- la lecture de `bookmakers/selected` est retentée (`_SELECTED_ESSAIS` = 3,
  pause `_SELECTED_PAUSE_S` = 2 s) et un échec n'est PAS mémorisé ;
- `books_lus(key)` dit si les books du compte ont réellement été lus ;
  quand ils ne l'ont pas été, `_request` abandonne la requête SANS écarter
  le compte ;
- un compte dont les books ont été LUS vides reste écarté, comme avant ;
- log distinct quand aucun compte ne vit : « aucun compte vivant
  (#1 <motif>) ».

Suite : 2504 tests verts.

**PAS fait.**
- le créneau 11:03 n'a pas été rejoué : il paie des crédits OddsAPI,
  décision opérateur ;
- aucune alerte Telegram sur « odds-api.io absent d'un scan vert » ;
- le contrat de fin (`core/run_contract.py`) ne voit pas ce cas : des
  matchs sortent, par titan007.

Note : les sondes de diagnostic du matin (`ops.py chaine` × 6, 51 requêtes
entre 10:11 et 10:15) ont précédé ce 502 d'une heure. Aucun lien établi.
HYPOTHÈSE, non vérifiée : le corps de la réponse désigne une erreur
d'application côté fournisseur.

⚠️ Ne jamais mémoriser une réponse illisible comme une réponse vide.
⚠️ « budget journalier atteint » ne doit se dire que quand le compteur
l'atteint.

Gardien : `tests/test_odds_api_io.py::test_selected_502_passager_est_retente`,
`::test_selected_en_panne_n_est_pas_memorise`,
`::test_panne_de_selected_ne_tue_pas_le_compte`,
`::test_compte_reellement_sans_book_reste_ecarte`.

### Le total de points de la NFL était comparé à des yards de réception (2026-10-01)

**Symptôme.** Scan de 16:11 (run 36890056145) : « ALIGNE | Cleveland Browns
vs Pittsburgh Steelers totals — soft +38.50 / sharp +28.50 », puis « NFL
Over 28.5 — EV −41.50 % » et « NFL Under 28.5 — EV 125.00 % ». Un total
sharp à 28,5 sur un match dont la ligne est à 38.

**Cause.** `core/matchbook._est_sous_marche` écarte les sous-marchés par des
mots relevés sur le football en août (« half », « team », « corner »…).
Matchbook range aussi les paris de JOUEURS sous le type « total », et leur
nom ne porte aucun de ces mots.

MESURÉ le 2026-10-01 sur l'API : le match NFL portait 17 marchés de type
« total » nommés « Freiermuth, Pat - Total Receiving Yards » (28,5),
« Watson, Deshaun - Total Rushing Yards » (29,5), « Rodgers, Aaron - Total
Passing Yards » (211,5)… Ils entraient dans l'échelle du total de points,
et le plus équilibré devenait la ligne principale. Relevé sur cinq sports
(football américain, basket, hockey, tennis, football) : le marché du match
entier s'appelle exactement « Total » / « Handicap » ; seuls ces paris de
joueurs passaient à travers, et seulement au football américain.

Fait : un nom à séparateur « <participant> - … » est un sous-marché, et
« yards », « passing », « rushing », « receiving » rejoignent les
qualificatifs. Vérifié en direct : total principal 37,5, échelle 36,5 à
41,5. Aucun signal faux n'est sorti (0 signal NFL ou NCAAF en base) :
MAX_EDGE a refusé les deux côtés. Mais le vrai total n'était pas évalué,
et un pari de joueur dont la ligne tombe près du total du match (un
receveur à 37,5 yards) aurait donné un edge de quelques points, sous le
plafond.
⚠️ Ne s'observe que lorsque Matchbook est la référence du total : le
Pinnacle acheté à OddsAPI passe avant lui, et ce jour-là son achat différé
avait été refusé par le plafond du scan de fond.
Gardien : `tests/test_matchbook.py::TestLesParisDeJoueursNeSontPasLeTotalDuMatch`.

### Le pool n'était pas la contrainte : sept ligues en essai, et ce que le rejeu a montré (2026-10-01)

**Question de l'opérateur.** « Pourquoi une utilisation d'OddsAPI si
faible ? Ces ligues peuvent-elles tenir dans le quota quotidien sans
dépassement ? Si oui, ajoute-les. »

MESURÉ le 2026-10-01 :
- `meta.oddsapi_demande_<jour>` (engagés / refusés au plafond), du 22 au
  30/09 : 23/0, 51/0, 88/18, 112/66, 155/38, 132/3, 75/0, 88/2, 78/0 —
  environ 90 crédits engagés par jour pour ~145 d'allocation (9 clés, 4 500
  par mois). Un tiers du pool part à la recharge sans avoir servi ;
- `ops.py ligues soccer 14` (0 crédit) : 25 ligues hors scan avec matchs,
  ~82 crédits/jour pour toutes ; `ops.py books` (1 crédit chacune) sur les
  huit principales : Pinnacle ET 1xbet sur Championship 12/12, Serie B
  10/10, Eredivisie, Belgique, 2. Bundesliga, Ligue 2 9/9, Turquie 8/9 ;
  Portugal 0/9 (pas de 1xbet) ;
- rejeu de la VRAIE politique (`SpendPolicy`, plafond par créneau, poids par
  jour, ordre des familles) sur les coups d'envoi réels du 2 au 15/10 :

  | | sans les sept | avec les sept |
  |---|---|---|
  | crédits engagés sur 14 jours | 1 012 | 1 132 |
  | dont ligues déjà scannées, en fenêtre favorable | 566 | 566 |
  | dont ligues déjà scannées, en scan de fond | 446 | 407 |
  | dont les sept | — | 159 |
  | pire jour, part de l'allocation engagée | 63 % | 82 % |

**Ce que ça dit.** Le quota du jour n'est jamais atteint, et il ne peut pas
être dépassé (allocation = pool ÷ jours restants). Ce qui refuse des achats
bien avant lui, c'est le plafond du SCAN DE FOND : `BACKGROUND_SHARE` (0,5)
se compare à la dépense TOTALE du jour, donc dès que les fenêtres
favorables ont engagé la moitié du plafond horaire, plus aucun achat de
fond ne passe (366 crédits refusés sur 14 jours dans le rejeu, 24 le 01/10
à 13:16 pour 50 engagés). C'est pour cela que les sept ligues coûtent 39
crédits de fond aux anciennes : pas par manque de pool.

**Fait.** Les sept ligues entrent en essai (`LIGUES_EN_ESSAI`, dernière
famille, fenêtres dérivées des coups d'envoi relevés, ~22,7 crédits/jour
les semaines de matchs, retrait le 2026-11-15). Aucun achat en fenêtre
favorable d'une ligue déjà scannée n'est perdu dans le rejeu.
**Pas fait.** `BACKGROUND_SHARE` n'a pas bougé. Le rejeu à 0,75 puis 1,0
rend 13 puis 20 crédits/jour de plus, mais à 1,0 des achats EN FENÊTRE des
ligues mesurées commencent à être refusés (3 crédits sans les sept, 24
avec) : le réglage est un arbitrage, donc une décision opérateur (créneaux
du 2026-09-11).
⚠️ Le rejeu a retiré les ligues en achat différé (NFL, NCAAF, MMA, ATP,
NHL) et ignore l'exemption « closing line imminente » : il sous-estime un
peu la dépense des ligues déjà scannées. À recaler sur
`oddsapi_demande_<jour>` après la journée du 9 au 12/10.
Gardien : `tests/test_ordre_de_depense.py::TestSecondLotDu1erOctobre` et
`::TestLiguesEnEssai`.

### Deux dates de revue dépassées, dont une sans aucune trace ; la Série B brésilienne payée huit semaines pour zéro signal (2026-11-18)

**Symptôme.** Aucun, et c'est le défaut. Les critères de retrait « datés »
(règle 13) portaient le 2026-10-20 pour le premier lot de ligues en essai
(cinq, entrées le 2026-09-22), le 2026-11-15 pour le second lot (sept,
entrées le 2026-10-01) et pour la voie de scores Euroleague, le 2026-11-16
pour le tennis ATP/WTA 500. Au 2026-11-18, aucune de ces revues n'était
faite, et celle du 2026-10-20 n'avait laissé AUCUNE trace — ni ici, ni dans
le code.

**Cause.** Une date dans un commentaire ne sonne pas : rien ne rappelait
l'échéance. Les gardiens vérifiaient qu'une date ÉTAIT écrite, pas qu'elle
était encore à venir. Les revues ont été faites le 2026-11-18, à la demande
de l'opérateur (« fais les revues »).

MESURÉ le 2026-11-18. Recommandés (`is_shadow` faux) de la table `signals`,
réglés, mise plate, hors taxe, matchs depuis le 2026-09-22 ; prix sharp =
`meta.oddsapi_exec_<clé>` (« k/N ») au dernier achat ; coût = lignes
`<clé>: N events | … used=…` comptées dans les logs des 146 scans standard
du 2026-11-04 au 2026-11-18, à 3 crédits par achat (vérifié sur le compteur
`used=` 360 → 363 → 366 du run 42367049333). La fenêtre contient la trêve
internationale : ces coûts sont un MINIMUM.

| ligue | G-P-N | mise plate | prix sharp | crédits / 14 j |
|---|---|---|---|---|
| **Premier lot (2026-09-22)** | | | | |
| Ligue des Nations | 43-16-3 | +13,84 u | — | 123 |
| Segunda | 10-9-0 | −1,14 u | 1/1 | 120 |
| League One | 1-0-0 | +1,08 u | 5/5 | 18 |
| League Two | 0-0-0 | — | 9/9 | 27 |
| Série B brésilienne | 0-0-0 | — | 7/7 | 90 |
| **Second lot (2026-10-01)** | | | | |
| Turquie | 5-2-1 | +1,68 u | 4/4 | 24 |
| Eredivisie | 2-5-0 | −3,32 u | 1/1 | 30 |
| 2. Bundesliga | 2-1-0 | +0,28 u | 3/3 | 18 |
| Championship | 2-0-0 | +1,91 u | 11/11 | 15 |
| Belgique | 1-0-0 | +0,89 u | 4/4 | 27 |
| Serie B italienne | 1-0-0 | +0,75 u | 6/6 | 6 |
| Ligue 2 | 0-0-0 | — | 7/7 | 9 |

- Ligue des Nations : 73 % sur 59 décidés, Wilson IC95 [60–83 %] pour un
  point mort à 58 % (cote moyenne 1,718) — au-dessus du point mort.
- Second lot entier : 13-8-1, +2,19 u, 62 % [Wilson 41–79 %] pour un point
  mort vers 55 % ; 129 crédits en 14 jours, soit ~9/j mesurés pour 22,7/j
  budgétés — dernière famille, refusée en premier : 9 à 21 refus « rythme »
  par ligue sur la fenêtre.
- Aucun des deux critères (« < 20 % des matchs avec prix sharp », « sous le
  point mort sur 30 réglés ») ne déclenche, pour aucune ligue. Mais aucune
  ligue du second lot n'approche 30 réglés : 8 au mieux en 6,5 semaines,
  ~3 signaux par semaine pour les sept. Le critère PAR LIGUE ne pouvait pas
  trancher avant des mois.

**Série B brésilienne.** Aucun signal, ni recommandé ni fantôme, dans
`signals` depuis le 2026-09-22, pour 30 achats = 90 crédits sur les seuls 14
derniers jours. Vérifié que ce n'est PAS un défaut : au scan standard du
2026-11-14 16:11 UTC (run 43614152115), 7 événements achetés, prix sharp
présent (« CONTRE-EXP … matchbook d'accord avec Pinnacle » sur 6 matchs),
matchs évalués, puis DISCARD sur EV négatif — DNB (AH 0.0) de −5,44 % à
−11,82 % : América Mineiro–Avaí −11,82 %, Criciúma–Novorizontino −10,80 %,
CRB–Ceará −8,08 %, Atlético Goianiense–Cuiabá −7,38 %, Juventude–Botafogo-SP
−5,44 %. 1xbet y est sous le prix juste : il n'y a pas d'edge à prendre.

**Tennis ATP/WTA 500** (élargissement du 2026-09-30 ; critère : retirer si
n < 10 ou sous le point mort). Tokyo ATP 5-0 (+4,14 u), Bâle 2-1 (+0,43 u),
Vienne 0-2 (−2,00 u), Tokyo WTA 1-0 (+1,00 u), Ningbo aucun signal : 8-3,
+3,57 u, n=11 ; 73 % [Wilson 43–90 %] pour un point mort vers 54 %. Reste.

**Euroleague, voie de scores `api-live.euroleague.net`** (critère : au moins
8 signaux sur 10 réglés). 43 signaux sur 43 réglés depuis le 2026-10-01 (28
recommandés, 12-16 ; 15 fantômes, 7-8) ; `meta.quota_euroleague_results_<jour>`
montre 1 à 21 requêtes par jour pour un budget de 60. Reste.

**Fait**, sur DÉCISIONS OPÉRATEUR du 2026-11-18 (« oui fais les 2 », règle
11) :
1. `soccer_brazil_serie_b` sort de `SPORT_KEYS` et de `LIGUES_EN_ESSAI`,
   entre dans `core.odds_api.LIGUES_RETIREES` avec sa date et son motif ; sa
   fenêtre de `core.scan_windows._WINDOWS` est conservée pour une
   réouverture (même modèle que l'Argentine et la WNBA). C'est une décision,
   PAS une preuve de perte (règle 7) : zéro ligne réglée.
2. Nouvelles dates : 2026-12-31 pour les onze ligues en essai restantes, le
   second lot étant désormais jugé EN LOT (« sous le point mort sur 30
   réglés du LOT ») ; 2027-03-15 pour le tennis 500 (après la tournée de
   février, sur 30 réglés) ; Euroleague relue en fin de saison, le
   2027-04-16, le critère « HTTP ≠ 200 sur trois audits de suite » restant
   en vigueur.
3. Le compte rendu de chaque revue est écrit DANS le module, à côté du
   critère : `core/odds_api.py` au-dessus de `LIGUES_EN_ESSAI` et dans
   `TENNIS_TOURNAMENTS`, `core/score_sources.py` bloc « 1ter. EuroLeague ».

**Pas fait.**
- Aucun motif « Brazil … Serie B » posé dans `meta.perimetre_ligues_exclues` :
  le retrait coupe la dépense OddsAPI seulement, odds-api.io peut encore
  présenter ces matchs (ils ne coûtent pas de crédit OddsAPI). Non demandé
  par l'opérateur.
- Aucune autre ligue retirée : Eredivisie 2-5 sur 7 décidés n'est pas une
  mesure (règle 7).
- Aucun seuil touché (règle 10).
- Aucun rappel automatique d'échéance n'a été construit : le gardien vérifie
  seulement que les dates écrites étaient à venir AU JOUR DE LA REVUE. Le
  2026-12-31 passera aussi silencieusement que le 2026-10-20 si personne ne
  le lit.

⚠️ Un critère de retrait « daté » ne se déclenche pas tout seul : la date du
2026-10-20 est passée sans que personne la lise. À chaque revue, écrire le
résultat dans le module ET reposer une date à venir.

⚠️ « Sous le point mort sur 30 réglés » par ligue n'est atteignable que par
une ligue qui ÉMET. Une ligue qui n'émet RIEN (Série B brésilienne, League
Two, Ligue 2) ne déclenchera jamais ce critère alors qu'elle coûte. Le signal
à lire pour elles : crédits dépensés / signaux émis.

⚠️ Ne pas confondre `soccer_brazil_serie_b` (retirée) avec
`soccer_italy_serie_b` (en essai, conservée), ni avec
`soccer_brazil_campeonato` (Série A, achetée).

Requête de la mesure, par ligue. `match_time` est du TEXTE : le cast
`::timestamptz` est obligatoire.

```sql
select league,
       count(*) filter (where outcome='WIN')  w,
       count(*) filter (where outcome='LOSS') l,
       count(*) filter (where outcome='PUSH') p,
       round(sum(case when outcome='WIN'  then xbet_odd-1
                      when outcome='LOSS' then -1 else 0 end)::numeric, 2) pl
from signals
where sport='soccer' and not coalesce(is_shadow,false)
  and match_time::timestamptz >= '2026-09-22'
group by 1 order by 1;
```

Les libellés des deux sources se regroupent À LA MAIN, après lecture de la
liste complète (règle opérateur « toujours vérifier les noms ») :
« Championship » / « England - Championship » ; « Dutch Eredivisie » /
« Netherlands - Eredivisie » ; « Belgium First Div » ; « Turkey Super
League » / « Turkiye - Super Lig » ; « Bundesliga 2 - Germany » ; « Italy -
Serie B » ; « La Liga 2 - Spain » / « Spain - LaLiga 2 » ; « League 1 » ;
« UEFA Nations League » et « International - UEFA Nations League, … ».

Gardiens : `tests/test_ordre_de_depense.py::TestSerieBBresilienneRetiree`,
`::TestRevueDu18Novembre`,
`::TestSecondLotDu1erOctobre::test_les_sept_sont_achetees_en_essai_et_datees` ;
`tests/test_euroleague_scores.py` (`test_le_critere_de_retrait_est_ecrit_et_date`).

### Le tennis du circuit principal n'était jamais lu chez odds-api.io (2026-10-01)

**Symptôme.** Depuis l'élargissement aux 500 (2026-09-30), l'ATP de Tokyo et
de Pékin apparaît à chaque scan sur la même ligne : « DIFFÉRÉ |
tennis_atp_japan_open : aucun de ses 4 match(s) jouable(s) n'est coté par un
book d'exécution ailleurs — 0 crédit ». Aucun signal ATP, et aucun signal de
tennis ne venait de cette source : les 6 de l'historique sortent tous
d'OddsAPI (US Open, WTA de Pékin).

**Cause.** OddsAPI vend ces tournois SANS book d'exécution (0/9 et 0/5
mesurés) ; odds-api.io, lui, y porte 1xbet et Bet365. Trois défauts empilés
dans `core/odds_api_io.py` l'empêchaient de servir :
1. `fetch_sport` coupait le calendrier aux 60 premiers matchs PAR HEURE. Le
   football est trié par ligue (`league_rank`) ; le tennis n'a pas de rang,
   donc la coupe était purement chronologique ;
2. les joueurs y sont écrits « Munar, Jaume ». `lookup_exchange` et
   `strict_team_match` ne rapprochent pas cette forme de « Jaume Munar » ;
3. `_markets` ne lisait que le marché nommé « Totals ». Au tennis le total
   du match s'appelle « Totals (Games) ».

MESURÉ le 2026-10-01 (`ops.py chaine tennis 30`, 13:22 UTC) : 225 matchs à
venir, 60 lus, 46 rendus — ITF, UTR et Challengers des dix heures
suivantes —, **0 exploitable**, pour 7 requêtes. Les 7 simples ATP (4 à
Tokyo, 3 à Pékin) se jouaient 13 h plus tard. Lus à la main : 1xbet y cote
la moneyline, 11 lignes de total de jeux et 10 de handicap sur chacun.
« Chidekh, Clement vs Blanchet, Ugo » contre « Clement Chidekh vs Ugo
Blanchet » : similarité 0,64, refusé.

**Correctif.**
- `_tennis_au_perimetre` : seuls se paient les matchs appariés (les deux
  joueurs, candidat unique, coups d'envoi à moins de 12 h) à un match du
  pré-vol GRATUIT d'OddsAPI pour un tournoi retenu
  (`core.odds_api.matchs_prevol_tennis`). Le périmètre « 500 et plus, 250
  exclus » s'applique donc au Tier 2 comme au Tier 1, sans liste de villes ;
- `nom_tennis` remet le prénom d'abord (une seule virgule, pas de double) ;
- « Totals (Games) » entre comme total. Ni les aces, ni le premier set, ni
  le handicap de jeux (OddsAPI ne le sert pas au tennis).

**Validé en direct le 2026-10-01** (13:34 UTC, sans écriture) : 23 matchs
des tournois retenus pour 5 requêtes (16 WTA Pékin, 4 ATP Tokyo, 3 ATP
Pékin), 169 écartés avant paiement ; 23 avec totaux, 22 avec un prix
d'exchange, 21 réglables. Le moteur y aligne 11 totaux sur la ligne du
sharp et sort deux moneylines ATP (Fils–Tiafoe, Vacherot–Tsitsipas).

**Ce qui n'a PAS été fait.** Le handicap de jeux reste dehors. Sans pré-vol
(Tier 1 éteint, pool mort), la source lit le calendrier comme avant : une
panne n'est jamais « pas de match ».
⚠️ Ne pas trier le tennis par libellé (« ATP - … ») : les 250 portent le
même, et l'opérateur les a exclus. C'est le pré-vol qui dit le périmètre.
Gardien : `tests/test_tennis_odds_api_io.py`.

### Le samedi, odds-api.io ne lisait que des matchs déjà injouables (2026-10-03)

Trois scans standard de suite (09:10, 11:10, 13:10 UTC) à 0 signal un samedi,
jour le plus chargé de la semaine. Le log disait pourtant « 120 lus » sur le
football — suivi de « dont 120 sous T-150min ».
Cause : `/events` rend les 240 matchs les PLUS PROCHES, pas le calendrier de
24 h. Le tri « zone jouable d'abord » du 09-09 (`core/odds_api_io.fetch_sport`)
ne trie que ce que la requête rend : quand les 240 sont tous imminents, il n'a
rien à faire passer devant.
MESURÉ le 2026-10-03 (runs 37112155310, 37118813291, 37125286069) : 97/120
payés sous T-150 min à 09:16, 120/120 à 11:16 et à 13:16. Calendrier relu en
cinq pages à 13:40 : ~940 matchs à venir sur 24 h, plus de 240 sur le seul
créneau de 14:00 UTC. Apparié aux exchanges par `lookup_exchange` : 78 matchs
à plus de T-150 min portaient un prix sharp (77 Matchbook, 1 Smarkets) et
n'ont jamais été lus — dont ~60 hors du Tier 1 payant (Eerste Divisie, J2,
USL, Primera B, amicaux internationaux). Le serveur honore `from`.
NON MESURÉ : combien de ces 78 sont cotés par 1xbet/Bet365 et combien
auraient passé le seuil — les cotes n'ont pas été payées. C'est un plafond
de matchs évaluables, pas un nombre de signaux perdus. Un seul samedi, en
trêve internationale.
Fait : le calendrier du football se lit en pages (`EVENTS_PAGES`, 5 au plus,
la suivante repart de la dernière date + 1 s tant que la page est pleine), et
les matchs qui ont un prix d'exchange (`declarer_prix_exchange`, posé par le
moteur avant le Tier 2) se paient en premier dans chaque zone. Budget : ≤ +4
req/scan, ≤ +32 req/j le samedi, ≤ ~340/400. Pas fait : paginer les autres
sports (une page utile leur suffit), ni partir de la borne jouable — les
imminents restent lus s'il reste de la place (règle n°9).
⚠️ Limite connue : un créneau de plus de 240 matchs à la même seconde perd
son surplus. À relever le samedi 2026-10-17 : la ligne de bilan (retour à une
page au-delà de 360/400 deux jours de suite) et « dont N avec prix
d'exchange » sur les scans de 09 h à 13 h.
Gardiens : `tests/test_odds_api_io.py::test_le_calendrier_du_foot_se_lit_en_pages_2026_10_03`,
`::test_la_pagination_est_bornee_et_reservee_au_foot`,
`::test_un_match_a_prix_d_exchange_se_paie_d_abord`,
`::test_le_moteur_declare_les_prix_d_exchange_avant_le_tier_2`.

### 1xbet cote le hockey en temps réglementaire (2026-10-01)

**Symptôme.** Rien à l'écran : des signaux de hockey sortaient, bien formés,
avec des edges de +5 à +12 %. Trouvé en relisant un log de scan pendant un
bilan de santé : CHAQUE match NHL portait une ligne « OUTSIDER … EV +25 % »
et une moneyline « DISCARD — EV 23 % ». Un edge identique sur huit matchs
n'est pas un marché, c'est une erreur de comparaison.

**Cause.** Trois organes comparaient un pari de 60 minutes à un pari
prolongation comprise, chacun en silence.

1. *Moneyline soft.* OddsAPI rend pour 1xbet, sur la NHL, un 1X2 de temps
   réglementaire sous la clé `h2h`. `core/math_engine.to_binary` et
   `executable_price` lisaient « 1 » et « 2 » hors football sans regarder le
   nul. Pinnacle, lui, cote la moneyline à deux issues.
2. *Totaux soft.* Chez 1xbet un pari de hockey se règle sur les 60 minutes,
   sauf marché libellé « Including Overtime » (règlement du book). Le total
   n'a aucun marqueur dans le flux : un « Over 6.5 » 1xbet perd sur un 3-3
   que Pinnacle compte 4-3. `run_engine._process_totals` les comparait à
   ligne égale, comme si c'était le même pari.
3. *Prix sharp.* Smarkets publie `WINNER_3_WAY` sur CERTAINES ligues de
   hockey (2e division tchèque) — pas sur toutes, voir la mesure.
   `_enrich_from_exchange` le posait en `odds_pinnacle`, et la branche hors
   football de `_process_h2h` déviguait « 1 » et « 2 » en ignorant « X ».

Et un quatrième, qui a laissé passer le match : `run_engine._reglable`
appelait `fixture_connue` avec UN camp suffisant. Hors football le
scoreboard ESPN ne liste qu'une ligue par sport ; un seul nom apparié y est
un homonyme.

MESURÉ le 2026-10-01 :
- `meta.cache_soft_slate` (scan de 11:11, run 36853765904) : 1xbet sur
  Columbus–Buffalo = `{"1": 2.51, "X": 4.26, "2": 2.52}`, Pinnacle
  `{"1": 1.93, "X": 0.0, "2": 1.95}`. Les 8 matchs NHL du slate portaient un
  nul côté 1xbet ; aucun autre sport hors football n'en portait.
- Totaux : les 4 signaux NHL totals émis du 29/09 au 01/10 (10534, 10565,
  10571, 10632) étaient TOUS des Over 1xbet, à +7,6 / +8,0 / +9,1 / +12,0 %.
  Au scan de 09:11 (run 36841055830), Nashville–Minnesota Under 6.5 sortait
  à −14,9 % chez 1xbet et −3,9 % chez Bet365, à la même ligne.
- Sharp : signal 10604, HC Slavia Prague vs HC Havirov Panthers, « 💹
  smarkets enrichi (1.70 / 4.80) » (run 36676953328) → proba 73,9 %, edge
  +4,87 % sur Bet365 à 1,42. 0,588 / (0,588 + 0,208) = 0,739 : le nul a
  disparu du dénominateur : 1/1,70 + 1/4,80 = 0,80, il manque 20 % — le
  nul. ⚠️ Ce n'est PAS tout le hockey européen : au scan de 13:11 (run
  36866840215, premier sur le correctif) Smarkets cotait 6 matchs de SHL
  et Ambri–Langnau à DEUX issues (2,02 / 2,01, somme 0,99 : une vraie
  moneyline) et les a posés normalement. J'avais d'abord lu ce 0,99 comme
  un marché à trois issues — c'est l'inverse. Le critère est le nul COTÉ,
  jamais la ligue ni le nom de l'exchange.
- Réglable : `fixture_connue("HC Slavia Prague vs HC Havirov Panthers")`
  rendait True à un camp (« Florida Panthers »), False à deux. Même chose
  pour « Mora IK vs Nybro Vikings IF » (signal 10567, 29/09). Rejeu sur le
  slate du jour avec deux camps exigés hors football : hockey 8/8, NFL et
  NCAAF 3/3 conservés, 1 tennis sur 16 perdu (« Yue Yuan vs Mirra
  Andreeva », nom écrit dans l'autre ordre chez ESPN — non réglable de
  toute façon).

**Correctif.**
- `core/math_engine.nul_cote` : hors football, un bloc qui cote le nul ne
  donne aucun prix exécutable. `choisir_bloc_h2h` passe donc au book
  suivant ; le refus est loggé `1X2 RÉGL.` ;
- `core/odds_api._parse_event` ne compte plus ce bloc comme book
  d'exécution : la mesure `noter_execution` tombe à 0 et la ligue passe
  d'elle-même en achat différé (entrée ci-dessous), son Pinnacle servant
  de référence aux matchs qu'odds-api.io rend exécutables ;
- `_enrich_from_exchange` ignore un exchange à trois issues hors football
  (ni bouche-trou, ni contre-expertise, ni ses totaux) ; `_process_h2h`
  refuse un `odds_pinnacle` à trois issues et le sort du consensus ;
- `core/execution_books.TEMPS_REGLEMENTAIRE` = `{"1xbet": {"hockey"}}` :
  `retirer_temps_reglementaire` ôte ces prix des totaux et des handicaps
  avant toute comparaison, loggé `TEMPS RÉGL.`. Les handicaps à |ligne| ≥
  1,5 restent : une prolongation se gagne d'un but, l'écart final tombe du
  même côté de la ligne que le nul réglementaire ;
- `_reglable` : deux camps exigés hors football, un seul en football.

**Ce qui n'a PAS été fait.** Les lignes déjà réglées (10534, 10565, 10567)
restent au ledger : leur ISSUE est juste dans les deux lectures
(Edmonton–Vancouver 5-5 à la 60e, Toronto–Montréal sans prolongation).
C'est leur edge d'entrée qui est faux — à écarter de toute analyse d'edge
du hockey. Les deux signaux encore ACTIFS (10632, 10604) sont archivés par
`sql/migrate_v10_20_signaux_temps_reglementaire.sql`. Aucune conversion
« 60 minutes → prolongation comprise » n'a été tentée : elle demanderait
la probabilité du nul réglementaire, que personne ne nous vend.

⚠️ Ce n'est pas un choix de périmètre : c'est le refus de comparer deux
paris différents, la règle de `_meme_ligne`. Ne pas « rouvrir » 1xbet sur
le hockey parce que le volume baisse — Bet365 continue de servir la NHL.
⚠️ Une entrée de `TEMPS_REGLEMENTAIRE` s'ajoute sur preuve (règle du book
ET mesure) et se retire le jour où la source rend le marché « prolongation
comprise » de ce book. Le basket et le football américain de 1xbet ne
portaient aucun nul au slate du jour et leurs EV restent ordinaires : ils
n'y sont pas, faute de preuve.
⛔ Un edge identique sur tous les matchs d'une ligue se lit comme une
erreur de marché avant de se lire comme une opportunité.
Gardien : `tests/test_temps_reglementaire.py` (dont la contre-épreuve
`test_sans_la_regle_ce_meme_bloc_sortait`).

### Un quart des crédits OddsAPI achetait des ligues sans un match exploitable : l'achat différé (2026-09-29)

**Symptôme.** Point 3 de l'audit du 2026-09-29 : NFL et NCAAF payées à
OddsAPI à chaque créneau « pour un retour nul ». La mesure a montré plus
large.

**Mesuré.** Sur les 35 scans standard du 23 au 29/09, crédits planifiés
moins ligues ayant rendu au moins un match exploitable (lignes « RYTHME |
… dont N pour ce scan : K ligue(s) » et « <ligue>: N events ») :
**56 achats de ligue sans un seul match exploitable**, jusqu'à ~168
crédits sur 643 engagés (≈ 26 %, borne haute : une réponse vide ne coûte
rien). NFL et NCAAF (OddsAPI n'y cote pas 1xbet), MMA (5/5 sans book
d'exécution le 29/09), une partie du tennis. Les jours chargés
(25-26/09 : 66 et 38 crédits refusés au plafond), ces achats prenaient la
place de ligues en fenêtre favorable.

**Ce qui avait déjà changé le matin même** (29c7a2d) : le Pinnacle de ces
ligues n'est plus jeté, il sert de référence aux matchs qu'odds-api.io rend
exécutables. Mais la ligue ENTIÈRE restait achetée pour ces quelques
matchs, et achetée aussi quand il n'y en avait aucun — alors que Matchbook
et Smarkets couvraient 6/6 de ces matchs gratuitement (`ops.py chaine
americanfootball 96`).

**Les trois faits qui rendent la parade possible** (doc OddsAPI v4) :
`/events` est gratuit (le pré-vol le lit déjà, identifiants compris) ;
`/odds` accepte `eventIds` ; « if no events are returned, the request will
not count against the usage quota ».

**Correctif.**
- chaque achat MESURE sa ligue : `meta.oddsapi_exec_<ligue>` = « k/N|date »,
  k = matchs EXPLOITABLES (sharp + 1X2 d'un book d'exécution). Pas la
  présence d'un book : vérifié en direct, 1xbet apparaissait sur
  Browns–Steelers sans y coter le 1X2 ;
- une ligue mesurée à k = 0 depuis moins de 7 jours est DIFFÉRÉE : pas
  d'achat au Tier 1 ; après le Tier 2 gratuit, `acheter_sharp_differe`
  apparie ses matchs jouables (pré-vol) aux matchs exécutables (les deux
  équipes, candidat unique, coups d'envoi à moins de 12 h), et n'achète
  QUE ceux-là (`eventIds`), sous la même politique de dépense. Aucun
  apparié → 0 crédit, et le log le dit (« DIFFÉRÉ | … 0 crédit ») ;
- au bout de 7 jours la ligue est rachetée normalement une fois et se
  re-mesure : si OddsAPI se met à coter 1xbet sur la NFL, elle revient
  d'elle-même. Aucune liste de ligues écrite nulle part (règle 6) ;
- le rythme du jour compte le coût RÉEL (`x-requests-last`), plus le tarif
  supposé ;
- pré-vol en panne → achat comme avant (une panne n'est jamais « pas de
  match »).

**Validé en direct le 2026-09-29** (fenêtre 60 h) : NFL et NCAAF différées,
1 match exécutable chacune chez odds-api.io, achat ciblé accepté, 3 crédits
réels chacune, Pinnacle gardé avec totals et handicaps.

**PAS fait.** Aucun sport retiré, aucun marché retranché : la NFL reste au
périmètre (décision opérateur) et garde son Pinnacle quand il sert. Aucun
seuil touché (règle 10).

⚠️ Ce n'est pas le couplage interdit le 2026-09-02 (« le Tier 2 entier
sautait dès qu'OddsAPI rendait UN event ») : la source gratuite tourne
toujours ; c'est l'ACHAT qui attend de savoir s'il servira.
⚠️ À mesurer : les lignes « DIFFÉRÉ | » et la part des achats sans match
exploitable, sur une semaine NFL complète (jeudi → lundi).

Gardien : `tests/test_achat_differe.py`.

### Le cycle OddsAPI glissait de 30 jours, la recharge tombe le 1er du mois (2026-09-29)

**Symptôme.** Aucun encore — trouvé par l'audit du 2026-09-29 avant de
coûter. Log du scan de 11:11 : « RYTHME | pool 1127 crédits, 2.1 j restants
du cycle ». Or le 29 septembre à midi, il reste 1,5 jour avant la recharge.

**Cause (prouvée).** `run_engine._oddsapi_cycle_days_left` comptait un
cycle de 30 jours ouvert à la première lecture (`meta.oddsapi_cycle_start`
= 2026-09-01T14:26) et relancé tout seul tous les 30 jours. OddsAPI, lui,
recharge TOUS les comptes le 1er du mois : « Usage credits are
automatically reset on the first of every month » (FAQ,
the-odds-api.com/manage/faqs.html, relevée le 2026-09-29). Le cycle
glissant dérive d'un jour par mois de 31 jours, cinq jours par an.

**Ce que ça allait coûter (calculé, pas observé).**
- 1er octobre 00:00 → 14:26 : comptes rechargés (9 × 500), moteur en
  « dernier jour du cycle » → allocation = le pool ENTIER, rythme éteint
  pour les créneaux 06/09/11/13 ;
- cycle suivant clos le samedi 31 octobre à 14:26, relancé avec le
  reliquat ÷ 30 → soirée du samedi (Big 5, NFL, Amérique du Sud) affamée
  jusqu'à la recharge de minuit ;
- fin de cycle le 26 septembre 2027 : cinq jours de famine avant la
  recharge.

**Correctif.** `core.scan_windows.days_until_reset` : jours restants =
temps jusqu'au prochain 1er du mois, 00:00 UTC. Rien à stocker ;
`meta.oddsapi_cycle_start` n'est plus lu, `ODDS_API_CYCLE_DAYS` disparaît
(aucun workflow ne le posait). La pondération par jour et les parts par
créneau sont inchangées ; le dernier jour du mois rend toujours le pool
entier (il sera rechargé à minuit).

⚠️ Heure exacte de la recharge non documentée (UTC supposé). Si elle
tombe plus tard, le seul effet est quelques heures d'allocation calculée
sur le reliquat : le pool est re-sondé à chaque scan.

Gardien : `tests/test_scan_windows.py::TestCycleCalendaire`.

### La NFL payée depuis son ouverture, sans UN match exploitable (2026-09-29)

**Symptôme.** Question opérateur du 2026-09-29 : « pourquoi j'ai pas la
NFL ? ». Zéro signal `americanfootball` ou `college_football` depuis
TOUJOURS (`signals` et `ai_learning_ledger`), alors que la NFL est dans
`SPORT_KEYS` depuis la Phase 2, que sa saison est ouverte depuis le
2026-09-10 (`SEASON_OPENS`) et que ses fenêtres de dépense (jeudi soir,
dimanche, lundi soir) sont servies.

**Cause (prouvée).** OddsAPI ne cote PAS 1xbet sur la NFL. `ops.py books
americanfootball_nfl` (1 crédit, région eu, h2h, le 2026-09-29) : 16 matchs,
20 books, **onexbet 0/16**, Pinnacle 10/16. `core/odds_api._parse_event`
exige Pinnacle ET un book d'exécution : chaque match était jeté. La ligue,
elle, était payée — `meta.scan_paid_americanfootball_nfl` =
2026-09-28T21:11:33, run 36484364475 dont le log ne montre QUE la NHL ;
idem `scan_paid_americanfootball_ncaaf` le 2026-09-26. Et rien ne le disait :
la ligne « N events » n'est écrite que si N > 0.

**Ce qui existait déjà, sans être demandé.** odds-api.io cote le football
américain chez 1xbet ET Bet365 (ML, Spread, Totals — 98 matchs à 7 jours :
95 NCAA, 2 CFL, 1 NFL ouvert). Matchbook (sport 1) et Smarkets
(`american_football_match`) cotent NFL et NCAAF, gratuitement — le moteur
ne leur demandait pas ce sport.

**Correctif.**
- `core/odds_api` : « PAYÉ SANS RETOUR | <ligue> : N reçus, 0 exploitable —
  sans pinnacle : a/N, sans book d'exécution (onexbet) : b/N » ;
- `core/odds_api_io` : sport `americanfootball` (slug `american-football`),
  ROUTÉ par ligue (`sport_de_ligue`) : NFL → `americanfootball`, NCAA →
  `college_football`, CFL et présaison hors périmètre, écartées AVANT la
  coupe donc jamais payées ; NFL servie avant la NCAA ; cap 30. Budget ≤ 4
  req/scan, ≤ 32 req/j (287/400 mesuré le 09-28). Critère de retrait daté du
  2026-10-27 dans la docstring (règle 13) ;
- `run_engine` : Matchbook et Smarkets reçoivent `americanfootball` ;
- `scripts/ops.py books <clé> [slug-io]` : quels books cotent RÉELLEMENT une
  ligue. `ligues` compte les matchs, `books` dit s'ils sont jouables.

**PAS fait — décision opérateur.** OddsAPI continue de payer
`americanfootball_nfl` et `americanfootball_ncaaf` (~3 crédits par créneau
servi) pour un retour nul : les retirer de `SPORT_KEYS` sortirait le sport
de `sports_payes()`, donc du périmètre (règle 11). La ligne PAYÉ SANS RETOUR
chiffre désormais ce coût. (Réglé le même jour sans toucher au périmètre : voir
« Un quart des crédits OddsAPI achetait des ligues sans un match
exploitable : l'achat différé ».)

**Règle.** Une ligue ajoutée au scan payant se vérifie par `ops.py books`,
pas seulement par `ops.py ligues` : des matchs à venir ne prouvent pas un
prix exécutable.

Gardiens : `tests/test_football_americain.py`.

### Le Tier 2 ne regardait que ses 50 premiers matchs — tous de foot (2026-09-29)

**Symptôme.** En traçant le chemin d'un match NFL (décision opérateur :
« il me faut coûte que coûte des matchs exploitables »). Scan 36547501601
(09:11) : « 289 matchs Tier 2 chargés », puis « Tier 1+2 — 36 matchs avec
prix Sharp ».

**Cause (prouvée par le code et le log).** `run_engine` : `for m in
xbet_matches[:MAX_MATCHES]` (50) coupait la liste BRUTE du harvest, AVANT le
tri sur le prix sharp. Le harvester sert les sports par identifiant, foot en
tête (107 odds-api.io + 30 titan007) : tennis, basket, hockey, MMA — et la
NFL fraîchement branchée — étaient chargés, payés sur le budget odds-api.io,
et JAMAIS examinés.

**Correctif.** Le prix sharp d'abord, la coupe ensuite : tout match qui a un
prix sharp est candidat, et les 50 places se répartissent à tour de rôle
entre sports (`_repartir_par_sport`, ordre des sources gardé dans chaque
sport). Les écartés faute de prix sharp sont comptés par sport en une
ligne (« TIER 2 | écartés faute de prix sharp »), au lieu d'une par match.
⚠️ Effet de bord VOULU mais à surveiller : le compteur « sans confirmation
Pinnacle » du message Telegram compte désormais TOUT le Tier 2 sans prix
sharp (≈ 250 au lieu de ≈ 20), et tennis/basket/hockey d'odds-api.io
atteignent enfin l'émission — aucun seuil n'a bougé (règle 10).

Aussi le même jour : le Pinnacle PAYÉ sur une ligue sans book d'exécution
(la NFL) est gardé (`core.odds_api.sharp_sans_execution`, « PAYÉ POUR LE
SHARP ») et posé AVANT les exchanges sur les matchs odds-api.io ; le repli
`odds_api_io.fetch_all` dérive ses sports de `SPORTS` (il avait oublié
tennis, MMA et football américain). Vérifié en réel par `ops.py chaine
americanfootball 96` : 6/6 matchs exploitables (prix 1xbet + sharp
Matchbook/Smarkets + ESPN), dont Browns–Steelers.

**Règle.** Un plafond se pose APRÈS le filtre qui décide, jamais sur une
liste brute dont l'ordre vient d'une source.

Gardiens : `tests/test_football_americain.py` (répartition, ordre des
passes, Pinnacle payé → marché vivant), `tests/test_engine_circuit_breaker.py`.

### Le plafond du Tier 2 passait AVANT le périmètre : la moitié des places à des matchs non réglables (2026-11-10)

**Symptôme.** Question opérateur : « pourquoi le tennis est très pauvre en
signaux ainsi que le hockey ? ». Rien de cassé à l'écran ; trouvé en lisant
deux lignes du même scan côte à côte.

**Cause (code et logs).** `run_engine.run` coupait le Tier 2 à `MAX_MATCHES`
(50, à tour de rôle par sport) sur les matchs à prix sharp, PUIS appelait
`_filtrer_perimetre`. La règle de l'entrée précédente — un plafond se pose
après le filtre qui décide — n'avait été appliquée qu'au premier filtre.
Dans chaque sport l'ordre est celui des sources, par heure de coup d'envoi :
les Challengers et l'AHL, qui jouent tôt, passaient en tête de file.

MESURÉ le 2026-11-10, quatre scans standard (runs 42766722266, 42788471164,
42805273066, 42822076995) : 124, 123, 141 et 137 matchs avec prix sharp ;
50 retenus à chaque fois (basket 12, hockey 12, foot 13, tennis 13) ; 23, 28,
22 et 27 réglables. Écartés « NON RÉGLABLE » après la coupe : 12 basket
(Eurocup, FIBA Champions League, ligues nationales), 6 hockey (AHL,
Allsvenskan), 7 à 11 tennis (Challengers). À 13:10, Musetti–Samuel (18:10) et
Kostyuk–Pegula (20:00), réglables et cotés par Matchbook, n'ont pas été
évalués. `ops.py chaine` à 14:45-15:05, sans plafond : 21 matchs de foot
exploitables sur 82, 7 de hockey sur 43, 2 de tennis sur 51, 0 de basket sur
28 — là où la coupe laissait 13 places au foot, jeunes compris.

**Correctif.** Tous les matchs du Tier 2 à prix sharp entrent dans
`_filtrer_perimetre` ; `_plafonner_tier2` coupe ensuite, le Tier 1 n'étant
jamais coupé. Le slate de REPRICE est photographié après la coupe, donc
toujours borné. Aucun seuil, aucune porte, aucun périmètre n'a bougé
(règles 10 et 11). Coût : zéro requête de plus — ESPN et LiveScore sont lus
une fois par sport et par jour, quel que soit le nombre de matchs.

⚠️ Effets VOULUS à surveiller : plus de matchs de petites ligues de foot
réglables atteignent l'évaluation les jours creux ; `_alerte_perimetre`
mesure désormais son ratio sur TOUT le Tier 2 à prix sharp (plus de non
réglables au dénominateur), elle peut donc partir plus souvent, au plus une
fois par `_ALERT_TTL_H`.

Gardiens : `tests/test_perimetre_avant_plafond.py`,
`tests/test_football_americain.py`.

### Smarkets muet cinq jours : l'API a changé ses paramètres (2026-09-25 → 09-29)

**Symptôme.** Du 2026-09-25 au 2026-09-29, chaque scan standard : six
« Smarkets: HTTP 400 sur events », puis « Smarkets: 0 marchés sharp (0
événements) ». Jusqu'au 24/09 : 82 à 205 marchés par scan. Aucune alerte :
un 400 n'est pas un géoblocage (401/403/451), la source rendait `{}` en
silence, et Matchbook masquait le trou.

**Cause (prouvée par l'appel direct).** Smarkets refuse désormais
`end_datetime_max` sur /events/ et `limit` sur /markets/ et /contracts/ :
`{"data": "Unknown query string properties: end_datetime_max",
"error_type": "REQUEST_VALIDATION_ERROR"}`. /events/ est aussi plafonné à 50
par page, suite dans `pagination.next_page`.

**Correctif.** `core/smarkets` : `start_datetime_max` (le coup d'envoi, ce
que le moteur voulait de toute façon), pages suivies jusqu'à `MAX_EVENTS`,
plus de `limit` là où il est refusé ; un refus 4xx loggue le MOTIF de l'API.
Vérifié en direct le 2026-09-29 : 64 marchés de foot sur 24 h.

**Règle.** Un « HTTP 400 » sans son corps a coûté cinq jours. Le log d'une
source affiche le motif rendu par l'API, pas seulement le code.
⚠️ Le critère de retrait « 3 scans consécutifs en 401/403/451 » ne voyait
PAS cette panne : c'était un 400.

Gardiens : `tests/test_smarkets.py` (fenêtre + pagination, motif loggué).

### La porte d'émission était plus stricte que le règlement (2026-09-21)

Symptôme : alerte Telegram « PÉRIMÈTRE — 3/8 marchés vivants réglables, 5
écartés (62 %) », et **zéro signal de toute la journée** du 21/09. L'alerte
envoyait vérifier ESPN et relire l'incident du relais — alors que le log,
une ligne plus bas, disait « LiveScore connaît 5 des 5 matchs écartés ».

Cause : `run_engine._reglable` ne demandait qu'« ESPN liste-t-il ce match ? »
(posé le 2026-09-03), alors que le RÈGLEMENT lit aussi LiveScore depuis le
2026-09-05. La porte d'émission était donc plus stricte que la capacité de
règlement, et jetait des matchs **avant même de les valoriser** : on ne saura
jamais ce qu'ils valaient.

Mesuré sur 8 scans standard du 21/09 : **23 des 54 marchés vivants écartés
(43 %), et LiveScore en connaissait 21 sur 21** — la totalité, dans chaque
scan où la mesure apparaît. Le scan de 13:10 : Bulgarie Vtora Liga ×3,
Danemark 1st Division, Roumanie Superliga.

Et ESPN allait bien : 3 matchs ont passé la porte. Ces 3 survivants avaient
tous des EV franchement négatives (−2,9 % à −14,7 %, Géorgie, Suède D3,
Argentine D2) — aucun quasi-raté. **Zéro signal était le bon comportement ;
c'est la base de marchés, réduite à 3, qui était le problème.**

Correctif, décision opérateur (règle 11) : `_reglable` admet un match que
LiveScore connaît. Base attendue 31 → ~52 marchés (+68 %). Budget chiffré
(règle 13) : **ZÉRO requête supplémentaire** — `livescore_connait` était déjà
appelé sur chacun de ces matchs depuis le 09-10 pour la mesure, sur le budget
partagé `livescore_results`. On a rendu décisif un appel qui avait déjà lieu.

Critère de retrait DATÉ : revue le **2026-10-19**. L'élargissement sort si les
ligues admises montrent un taux de résolution (`perf_view.resolution_rate`)
inférieur aux ligues couvertes par ESPN — « LiveScore connaît le match » n'est
PAS « LiveScore publie un score final fiable », et un signal non réglé finit
`expired`, ce qui DÉTRUIT la ligne d'échantillon. Interrupteur d'arrêt sans
déploiement, sur le précédent de `meta.betfair_suspendu` :
`ops.py supabase meta-set perimetre_livescore off`.

**Revue du 2026-10-19, faite le 2026-12-01** (43 jours de retard ; aucune
trace nulle part, trouvée par `ops.py revues`) — l'élargissement RESTE.
MESURÉ : chaque signal de football du 09-21 au 12-01 reclassé avec la
fonction du moteur (`_fixture_connue`, un camp suffit) contre le scoreboard
ESPN de sa journée, 74 journées relues hors budget des runners.
- admis par LiveScore seul : 37 signaux, 37 réglés — résolution 100 %,
  Wilson [90,6 ; 100] ; listés par ESPN : 848 sur 848 ;
- le ledger ne porte AUCUN `expired` ni `closed` de football depuis le 09-21
  (501 gagnés, 320 perdus, 69 remboursés), et aucun signal actif de football
  n'attend un score depuis plus de 6 h.
Le critère de retrait (résolution inférieure à celle des ligues ESPN) n'est
pas rempli. Ce que la mesure dit aussi : l'élargissement ne pèse que 4 % des
signaux de football — 25 envoyés (14-4, +6,88 u, Wilson [55 ; 91], trop peu
pour conclure), 12 fantômes — loin des « +68 % de marchés » attendus : la
plupart des matchs admis n'ont pas d'edge, ou pas de prix de référence.
Limite : ESPN est relu AUJOURD'HUI pour des journées passées, et un seul
camp apparié suffit — un match admis par LiveScore peut être compté « listé
par ESPN » par homonymie ; le groupe LiveScore est donc un minimum.
Prochaine revue le 2027-03-01, même critère.

Deux défauts corrigés au passage, tous deux silencieux :
- l'alerte désignait ESPN dans TOUS les cas ; elle nomme désormais la vraie
  cause quand LiveScore couvre les écartés, et ne garde l'ESPN que sinon ;
- en déplaçant le comptage, le suffixe « — LiveScore le connaît » est entré un
  instant dans la CLÉ du motif, scindant `_RAISON_NON_COUVERTE` en deux et
  ramenant `non_couverts` à 0 — l'alerte repartait désigner ESPN, le défaut
  qu'on venait de corriger. Un suffixe est un libellé de log, jamais une
  catégorie. Gardien : `test_le_suffixe_livescore_ne_scinde_pas_la_categorie`.

Gardiens : `tests/test_perimetre.py::TestMesureLiveScore` (admission,
interrupteur, actif par défaut et sur panne de lecture, budget et date de
retrait présents dans le code) et `TestAlertePerimetre`.

### Sources de cotes : lesquelles portent RÉELLEMENT un signal

la règle est « authentifié par clé = joignable, sinon filtré
par IP depuis les runners » (LineFeed/ESPN/SofaScore sont morts ; 1xbet rend
203, 22bet 404 — le harvest soft direct ne ramène plus rien). `ops.py sources`
les sonde. Depuis l'obsolescence d'OddsAPI, les seules sources qui portent
RÉELLEMENT des signaux sont api-sports (foot : ~36 matchs, 100 % avec sharp
Pinnacle) et titan007 (~21-35 matchs, ~19-31 sharp) ; odds-api.io fournit du
SOFT PUR (100-150 matchs, ZÉRO sharp — de la donnée, pas de l'edge) ;
Matchbook fournit du SHARP PUR gratuit et illimité (141-202 marchés) et
produit pourtant 0 signal. ⚠️ CE N'EST NI UN PROBLÈME DE COUVERTURE NI DE
NOMS — l'hypothèse « seuls ~6 % s'apparient » était FAUSSE, vérifiée en
direct le 2026-08-26 : Matchbook cote bien les ligues du slate (7 matchs
d'OBOS-ligaen, 3 d'Argentine B ce jour-là), et les 4 signaux du run de
09:47 (Moss, Stabæk, Acassuso, Liniers) avaient TOUS leur marché
Matchbook ; `strict_team_match` les apparie correctement, diacritiques
norvégiennes comprises. La vraie cause est `_enrich_from_exchange`
(`run_engine.py`) : `if pin["1"] > 1.01 and pin["2"] > 1.01: continue` —
Matchbook n'est consulté que sur les matchs SANS prix sharp. api-sports
livrant Pinnacle sur 100 % de ses matchs foot, il est écarté précisément
sur ceux qui portent les signaux. Il est câblé en BOUCHE-TROU, pas en
CONTRE-EXPERTISE. Le gisement est là : un 2e avis sharp indépendant
détecterait le Pinnacle PÉRIMÉ, qui est la fabrique à faux edge — et sa
couverture du slate est sans commune mesure avec celle de
Kalshi/Polymarket (3 fixtures exploitables sur 70). Mesuré sur
10 runs du 2026-08-23 au 26. Corollaire : 100 % des signaux sont du FOOTBALL.

### Le Tier 2 entier sautait dès qu'OddsAPI rendait UN event (2026-09-02)

Effondrement du volume émis : ~26 signaux/jour avant le rallumage OddsAPI du
2026-09-01, **4/jour** après — alors que le rallumage devait AJOUTER une
source, il en a débranché cinq. Repéré par l'audit complet du 2026-09-02, en
croisant trois angles : le ledger montrait une perte EN AMONT des seuils
(bande d'edge [1.2;1.66) vide, aucun `threshold_*` en meta — donc pas un
resserrement appris), et le pipeline en vif a trouvé l'organe.
Cause mécanique : dans `run_engine.py`, le bloc Tier 2 (harvest, api-sports,
odds-api.io, titan007, sevenm) était gardé par `if not tier1_ok and not
REPRICE:` — il ne tournait que si OddsAPI n'avait RIEN rendu. Or pendant
l'US Open + la trêve internationale, le Tier 1 rendait du tennis sans edge :
`tier1_ok=True`, et le foot hors-Europe — qui portait TOUT le volume —
n'était plus jamais scanné.
MESURÉ le 2026-09-02 : run 33551932260 du 01/09 19:51 — « Tier 1 OK — 50/78
events | sports: tennis », 66 candidats TOUS à EV négative, 0 signal, zéro
ligne Tier 2 au log. odds-api.io : 289 requêtes le 01/09 contre 368 la
veille. Les seuls ticks productifs du 01-02/09 étaient ceux où le Tier 1
était revenu vide.
⚠️ MÊME CLASSE DE BUG, TROISIÈME OCCURRENCE. La garde a d'abord porté sur
`matches` (run 30768093911 : UN combat UFC suffisait à masquer le foot),
puis a été « corrigée » en la déplaçant sur `tier1_ok` — qui a reproduit le
piège à l'échelle du tier entier. La leçon générale : conditionner un étage
de sources au succès d'un autre finit TOUJOURS par affamer celui qui
produit. Chaque source a son budget journalier propre, la fusion déduplique
par nom de match en aval — il n'y a RIEN à économiser en les couplant.
Correctif : le Tier 2 tourne à CHAQUE tick, seul REPRICE saute le bloc
(`if not REPRICE:` — REPRICE est le mode « zéro source payante », c'est son
contrat, pas une économie déguisée). Étiquette `sharp_source` honnête :
« OddsAPI+Tier2 » quand les deux tiers contribuent. Dans la même passe
d'audit, quatre silences ont été levés : les gates `sharp_prob < prob_min`
des totals/spreads loggent désormais LOWPROB comme le h2h (ils jetaient en
silence — coût immesurable jusqu'ici), les jambes sans prix sortent en
`log.debug` NOPRICE, la purge logge ses destructions en `info` avec compte
(elles n'étaient visibles qu'en DEBUG_MODE), et la règle de purge morte
`status=pending` est retirée (rien n'écrit jamais ce statut). Enfin
`was_clv_positive` est aligné strict (`clv > 0`) entre `backfill_ledger.py`
(qui faisait `>=`) et `core/db.py`.
Ce qui n'a PAS été fait : aucun budget n'a été touché. Le retour du Tier 2
sur tous les ticks re-expose au problème connu des budgets
odds-api.io/titan007 brûlés avant le soir (runs stériles des 29-31/08) — à
REMESURER maintenant que les deux tiers cohabitent, avant de retoucher quoi
que ce soit au rythme.
Gardien : `tests/test_tier2_toujours.py` — 6 tests sur le source (style
`test_api_admin_auth`) : aucune garde `not tier1_ok`, bloc Tier 2 borné par
REPRICE seul, LOWPROB présent dans `_process_totals`/`_process_spreads`,
pas de retour de `pending`, PURGE loggée en `info`.

### Dix ligues sur onze n'avaient aucun match : la trêve, prise pour une panne (2026-09-22, décision opérateur)

L'opérateur : « predator est pauvre en signaux », « je suis obligé de jouer
n'importe quoi sur 1xbet ». Volume réellement émis (table `signals`, date
d'ÉMISSION — pas `ai_learning_ledger.created_at`, qui est la date du
RÈGLEMENT) : 7 à 15 recommandés/jour du 08 au 15/09, puis 2, 2, 10, 10, 3, 3
et 1 le 22/09.

Deux causes, aucune n'étant une panne :

1. **Le retrait du baseball le 2026-09-17** : 31 des 125 recommandés du début
   du mois, soit **25 % du volume**, supprimés d'un coup. Décision juste — le
   baseball pèse −2,29 u sur 32 lignes réglées — mais son effet sur le volume
   n'avait pas été chiffré.
2. **La trêve internationale.** Mesuré le 2026-09-22 par `ops.py ligues
   soccer 7` (0 crédit) : sur les 11 ligues de foot au scan payant, **10 ont
   ZÉRO match sur 7 jours** — EPL, La Liga, Serie A, Bundesliga, Ligue 1,
   LdC, UEL, Brésil A, Argentine, Libertadores. Seules MLS (16) et Liga MX
   (9) jouent. Et la Ligue des Nations, **41 matchs cette semaine**, n'était
   pas au catalogue.

Le moteur n'était pas en panne : son univers dormait, et rien ne le disait.
Le pré-vol annonçait « 19/21 ligues sans match dans la fenêtre » à chaque
scan depuis des jours — l'information était là, personne ne la lisait comme
un CALENDRIER.

Fait, sur DÉCISION OPÉRATEUR du 2026-09-22 (« ajouter ligues »), cinq ligues
entrent avec, dans le MÊME commit, ce qu'exige la règle 13 :

| ligue | matchs/7j | crédits/j | réglables |
|---|---|---|---|
| UEFA Nations League | 41 | 5.4 | 6/6 |
| Angleterre League 1 | 11 | 0.9 | 6/6 |
| Angleterre League 2 | 12 | 1.8 | 6/6 |
| Espagne Segunda | 11 | 3.6 | 6/6 |
| Brésil Série B | 10 | 6.9 | 6/6 |

**18,6 crédits/jour au total**, mesurés en rejouant les fenêtres proposées
sur les coups d'envoi réels des 10 jours suivants — pas une estimation au
doigt mouillé. Le pool laissait 50 à 90 crédits inutilisés par jour et
s'apprêtait à en perdre ~400 en fin de cycle. La couverture de règlement est
vérifiée match par match (ESPN `soccer/all` un jour par requête — règle dure
15 — puis LiveScore) : **6/6 pour les cinq**, aucune n'est un crédit perdu
deux fois.

Les fenêtres de dépense sont DÉRIVÉES des coups d'envoi relevés, jamais
recopiées d'une ligue voisine : Ligue des Nations 13:00/16:00/18:00 UTC →
scans de 09:03, 11:03, 13:03 ; D3/D4 anglaises et Segunda → le motif du Big 5
(week-end 09-13, semaine 13-17) ; Série B brésilienne 19:00→00:00 → 16:03 à
23:03.

⚠️ Elles entrent en **DERNIÈRE famille** de `SPORT_KEYS` (priorité 9) : aucune
n'a de ligne au ledger, donc aucune ne doit préempter le budget d'une famille
mesurée. Un jour saturé les refuse en premier — c'est le comportement voulu,
pas un effet de bord.

⚠️ Le bloc d'exclusions d'août écartait « Brazil B » pour « Pinnacle peu
liquide ». La référence sharp n'est plus Pinnacle seul depuis Matchbook et
Smarkets, et c'est précisément ce que le critère « < 20 % des matchs avec
prix sharp » tranchera. Critère de retrait commun aux cinq, **daté du
2026-10-20** : sortir si < 20 % des matchs portent un prix sharp, ou si la
ligue est sous son point mort sur 30 lignes réglées.

Aucun seuil d'émission n'a bougé (règle 10), aucune borne de zone jouable non
plus : cette entrée ajoute des MATCHS, pas des paris par match.

Gardiens : `tests/test_ordre_de_depense.py::TestLiguesEnEssai` (chaque essai
est réellement acheté, porte son budget et sa date de retrait, a sa fenêtre
de dépense, et ne préempte aucune famille mesurée) et l'outil qui a produit
les chiffres, `ops.py ligues`, réutilisable pour la prochaine ligue.

### Smarkets entre en comblement, sans clé, avec son critère de retrait (2026-09-08)

Symptôme : soirée de Ligue des champions à 0 signal (quatre scans standard,
tout en EV négatif chez 1xbet), et l'opérateur demande « le book gratuit le
plus adapté à PREDATOR ». Le second compte odds-api.io est mort-né le même
jour (« New free API keys are paused indefinitely », capture opérateur
17:38 UTC) ; les autres books soft de titan007 ne donnent que le 1X2.

Ce que la mesure dit : le gisement n'est pas un book soft de plus mais la
RÉFÉRENCE SHARP — ~7 « MARCHÉ MORT » par scan (prix 1xbet/Bet365 sans
exchange derrière) et l'entrée « Sources de cotes : lesquelles portent
RÉELLEMENT un signal » (2e avis sharp indépendant = le levier). Betfair est
en attente du certificat opérateur ; Matchbook couvre 70-120 marchés.

Sondé le 2026-09-08 (17:40-17:50 UTC, depuis le Codespace, sans clé) :
`api.smarkets.com/v3` répond en clair — 200 matchs de football à 30 h
(Saudi Pro League, EFL Trophy, MLS Next Pro, Championship…), 100 tennis,
42 hockey, 15 baseball, 32 MMA ; marchés WINNER_3_WAY, OVER_UNDER (param =
ligne), ASIAN_HANDICAP (param = ligne domicile signée) ; cotes en centièmes
de pour-cent (4854 → 2,06), `offers` à backer, `bids` à layer. Essai réel de
l'adaptateur : 137 marchés (89 totals, 66 handicaps) pour 109 requêtes en
85 s ; 103 clés absentes de Matchbook (89 marchés ce soir-là) — recouvrement
réel à mesurer par rapprochement flou, c'est la mesure du critère. Débit :
/markets/ en rafale passe, /quotes/ enchaînés prennent des HTTP 429.

Fait (règle 13, même commit) :
- `core/smarkets.py`, calqué sur `core/matchbook.py` (mêmes bornes
  MAX_SPREAD_RATIO / overround, même `_split_teams` pour « A at B », même
  forme de sortie) ; budget `SMARKETS_DAILY_BUDGET` = 2 000 req/j via
  core/daily_quota (bucket « smarkets »), pause 1 s entre appels, UNE
  reprise après 429, 401/403/451 → {} en le disant ;
- `run_engine` : appelé APRÈS Betfair et Matchbook, en `setdefault` (un
  exchange déjà présent garde la main), scans STANDARD seulement (REPRICE a
  300 s de budget, Matchbook y suffit) ; la ligne « Smarkets OK — N marchés
  sharp (+M nouveaux hors Matchbook/Betfair, total exchange T) » compte M par
  `core.exchange_match.lookup_exchange`, pas par clé brute ; coupe-circuit
  `SMARKETS_OFF=1` ;
- registre `core.source_adapter.CALL_ORDER`, sonde `ops.py sources`.

CRITÈRE DE RETRAIT, à relever le 2026-09-22 (docstring du module) : sur
les scans standard du 09 au 21/09, M < 10 % de T en médiane (Smarkets ne
ferait que recopier Matchbook), ou géoblocage sur 3 scans consécutifs.

PAS fait : pas de contre-expertise Smarkets contre Matchbook quand les deux
cotent (seul le premier arrivé sert) — à envisager si la mesure montre un
recouvrement large ; pas de proxy (joignable en direct depuis Azure, les
runners le sont aussi — à confirmer au premier scan standard, 21:03).

MESURÉ au premier scan standard depuis les runners (34279769016, 21:17 UTC,
dispatch manuel faute de chien de garde) : joignable sans proxy, aucun 429
fatal ; « Smarkets: 107 marchés sharp — dont 61 totals, 46 handicaps (216
événements | 108 trop peu liquides) | 69/2000 req » ; « Smarkets OK — 107
marchés sharp (+56 nouveaux hors Matchbook/Betfair, total exchange 139) »
contre Matchbook 69 seul. M/T = 40 %, quatre fois le seuil de retrait.
Run complet en 6 min 28 (budget 900 s). MARCHÉ MORT inchangé à 6 : les
restants sont CONMEBOL / réserves / Paraguay, qu'aucun exchange ne cote.
Premier signal adossé : Kochi United–V-Varen Nagasaki PS +1.0 @ 2.05 Bet365.

Gardiens : `tests/test_smarkets.py` (cotes en centièmes de %, milieu
back/lay, carnet vide/croisé/large, « at » inversé, ligne domicile signée,
sous-marché jamais demandé, 429 rejoué une fois, géoblocage, budget,
registre + moteur hors REPRICE + sonde ops.py).

### Les trois revues du 22/09 relevées : deux sources confirmées, une exclusion qui devient une preuve (2026-09-20)

Ce n'est pas un correctif. C'est le RELEVÉ de trois critères ÉCRITS
D'AVANCE (règle 13), tous datés du 2026-09-22 : Smarkets en comblement, le
second book Bet365, les ligues exclues. Relevé deux jours plus tôt, le
2026-09-20. **Rien n'a été modifié** : les trois objets sont des décisions
opérateur (règle 11), et un critère se relève, il ne se renégocie pas au
moment où on lit le chiffre.

MÉTHODE, à lire avant les chiffres : `core.constants.TAX_RATE` vaut 0.0
depuis le 2026-07-08 (voir la chronologie de « TAX_RATE remis à 0.20 contre
instruction opérateur »), et le 2026-09-17 l'opérateur l'a RECONDUIT après
que le coupon 1xbet a prouvé que les 20 % sont bien prélevés : « mesurer
HORS taxe, ne jamais toucher TAX_RATE ». Les points morts
rendus par `scripts.weekly_report.league_breakdown` sont donc HORS TAXE ;
les verdicts à 20 % ci-dessous ont été recalculés À PART par
`core.stats_utils.p_breakeven(cote_moyenne, 0.20)`. Les deux colonnes ne
sortent pas du même appel — les confondre change tous les verdicts.

**1. Smarkets — RESTE.** Critère (docstring de `core/smarkets.py`, « CRITÈRE
DE RETRAIT, à relever le 2026-09-22 ») : sortir si M — les marchés qu'aucun
autre exchange ne couvrait, rapprochement flou `core.exchange_match` — tombe
sous 10 % de T en médiane sur les scans standard du 09 au 21/09 ; OU HTTP
401/403/451 sur 3 scans standard consécutifs.
MESURÉ le 2026-09-20 sur 145 runs `scan.yml` libellés « Scan standard » du
09-09 au 09-20, logs dépouillés par `gh run view --log`, ligne source
`run_engine.py:2681` (« 💹 Smarkets OK — N marchés sharp (+M nouveaux hors
Matchbook, total exchange T) ») :
- 86 runs portent la ligne. Les 59 autres ne la portent PAS parce qu'ils ont
  été DÉGRADÉS en reprice (« mode=reprice (demandé=standard, … DOUBLON
  dégradé) », `scripts/ci_scan_mode.py`) : le cron standard a fiché en retard
  sur un créneau déjà servi, et Smarkets n'est jamais appelée en reprice
  (docstring du module). Vérifié run par run sur 5 d'entre eux ;
- M/T sur les 86 : **médiane 21,0 %**, moyenne 22,4 %, min 0 %, max 100 % ;
  7 scans sur 86 sous les 10 %. Médianes journalières de 10,4 % (09-11) à
  27,8 % (09-16) — le plancher journalier reste au-dessus du seuil ;
- seconde branche : UN SEUL refus, HTTP 403, run 34724729583 du
  2026-09-12T23:10:54Z. Jamais 3 consécutifs.
Aucune des deux branches n'est atteinte : **Smarkets RESTE**, prochaine
échéance 2026-10-22.

**2. Bet365 (second book) — RESTE, et le critère est INAPPLICABLE.** Critère
écrit dans l'entrée « Le second book revient avec son nom sur chaque ligne »
(2026-09-08) : retirer de `EXECUTION_BOOKS` si, sur 30 lignes Bet365 réglées,
le CLV moyen est négatif, OU si l'écart de ligne (« ligne inexistante chez
le book ») réapparaît.
MESURÉ le 2026-09-20 sur `ai_learning_ledger`, `created_at >= 2026-09-08`,
recommandés seuls (`core.perf_view.recommended_rows`) : 167 lignes, dont 98
recommandées.
- bet365 : 26 lignes, 20 décisives, 10-10 = 50,0 % [IC95 29,9–70,1], cote
  moyenne 1,84, point mort 59,7 % à 20 %, P&L −3,31 u. CLV réel capturé sur
  23 lignes, moyenne **+2,90 %**, positif 17/23 (74 %) ;
- 1xbet, pour comparaison : 71 lignes, 68 décisives, 39-29 = 57,4 % [IC95
  45,5–68,4], cote moyenne 1,79, P&L −4,86 u à 20 %. CLV réel +2,73 % sur 66
  lignes, positif 51/66 (77 %).
Le seuil de 30 lignes n'est PAS atteint (23/30) : la première branche ne peut
pas se déclencher. Et le CLV est POSITIF, meilleur que celui de 1xbet.
**Bet365 RESTE.** Prochaine échéance : à n=30 lignes AVEC CLV, pas à une date
— un critère en n ne se relève pas au calendrier.
⚠️ La leçon de cette revue est la seconde branche : elle est NON MESURABLE.
La formule « ligne inexistante chez le book » ne correspond à AUCUN message
du code (grep sur tous les `*.py` : zéro occurrence). **Un critère de retrait
qui cite un symptôme sans trace grepable ne peut pas être relevé** : il doit
nommer la ligne de log qui le mesure, comme le fait `core/smarkets.py`.
⛔ `EXECUTION_BOOKS` = décision opérateur (règle 11) : rien n'a été modifié.

**3. Ligues exclues — exclusion CONFIRMÉE, et elle devient une preuve.**
Décision du 2026-09-08 : Primera División argentine exclue (12 décidés, 5-7,
−2,44 u, Wilson bas 19 % contre 57 %), explicitement « pas une preuve
statistique (n petit), une décision opérateur (règle 11) » ; WNBA laissée
(21 décidés, 11-10, −0,88 u) ; revue le 2026-09-22.
MESURÉ le 2026-09-20 par `scripts.weekly_report.league_breakdown` sur le
ledger entier (901 lignes), zone jouable, non shadow :
- **Primera División argentine** : 21 décidés, 8-13, −5,78 u, IC95 [21–59 %],
  point mort 57,6 % hors taxe et 62,9 % à 20 %. À 20 %, l'INTERVALLE ENTIER
  est sous le point mort → **perdante DÉMONTRÉE** au sens de la règle 7. Ce
  qui était une intuition opérateur à n=12 est une preuve à n=21 ;
- WNBA : 40 décidés (contre 21 à l'époque), 21-19, −1,18 u, IC95 [37–67 %]
  contre 58,5 % à 20 % → rien de démontré, elle reste. Note : « saison finie
  mi-septembre » s'est révélé FAUX, l'échantillon a presque doublé ;
- MLB, candidat qui n'était PAS dans la décision d'origine : 31 décidés,
  14-17 (45,2 %), −4,65 u, IC95 [29–62 %] contre 58,9 % à 20 % → rien de
  démontré. **NON exclue** : l'exclure serait agir sur un taux nu (règle 7) ;
- La Liga : 12 décidés, 11-1, IC95 [65–99 %] contre 62,0 % → rentable
  démontrée.
LE FILTRE NE FUIT PAS, vérifié deux fois : (a) les 67 lignes argentines du
ledger sont TOUTES réglées avant le 2026-09-08, zéro après, zéro signal
argentin émis depuis l'exclusion ; (b) contre-épreuve directe avec le
découpage de production (`run_engine._ligues_exclues` rend `('primera lpf',
'liga profesional argentina', 'primera division - argentina')`) :
`core.source_adapter.ligue_exclue` écarte « Primera División - Argentina »,
« Liga Profesional Argentina » et « Argentina - Primera LPF, Clausura », et
laisse passer « Primera B Metropolitana », WNBA, La Liga, MLB, MLS.
⚠️ NON VÉRIFIÉ, et à garder marqué comme tel : le nombre de décidés argentins
est passé de 12 à 21 ALORS QU'AUCUN signal n'a été émis depuis l'exclusion.
Cause plausible mais NON PROUVÉE : le contre-audit du 2026-09-08 (12 issues
corrigées) et `sql/migrate_v10_17` ont rendu DÉCISIVES des lignes qui ne
l'étaient pas. Tant que ce n'est pas mesuré, ne pas s'en servir pour
expliquer un autre écart de dénominateur.
**Exclusion maintenue**, prochaine échéance 2026-10-22.
⛔ Périmètre sportif = décision opérateur (règle 11) : rien n'a été modifié.

⚠️ PIÈGE TRANSVERSE DE MESURE, payé ici : un run `scan.yml` libellé « Scan
standard » n'a PAS forcément tourné en standard. Le `run-name` est calculé en
YAML (`.github/workflows/scan.yml:14-15`) AVANT la résolution du mode par
`scripts/ci_scan_mode.py`, qui peut dégrader en reprice un créneau déjà
servi. Toute mesure qui compte des « scans standard » par le LIBELLÉ mélange
ici 86 vrais scans et 59 reprice : le mode RÉEL se lit dans le log. Ce n'est
pas un défaut — la dégradation évite de payer deux fois le même créneau —
c'est un piège de mesure, de la même famille que le chien de garde qui
surveillait un fichier et non un mode.

Aucun gardien n'est ajouté par ce relevé : il ne change pas de code. Ceux des
trois sujets restent `tests/test_smarkets.py`,
`tests/test_second_book_execution.py` et
`tests/test_perimetre.py::TestLiguesExcluesParLOperateur`.

### Matchbook : quatre marchés « total » par match, un seul est le match entier (2026-08-28)

REPRICE 15:58 : « Al-Riyadh SC vs Neom SC | SOC Under 2.5 — EV 80.84 % »
(et 58 %, 70 %, 78 % sur d'autres totals du run), juste après « ALIGNE …
soft +2.75 / sharp +2.50 : les deux cotent +2.50 ». Refusé par `MAX_EDGE`,
donc sans dégât — mais un edge à 80 % sur une ligne alignée est un signe, pas
du bruit.
Relevé sur l'API le jour même : un match de football porte QUATRE marchés de
`market-type: total` — **« Total », « 1st Half Total », « Home Team Total
Goals », « Away Team Total Goals »** — et les runners s'appellent tous
« OVER 2.5 » / « UNDER 2.5 ». `_totals_odds` les fusionnait dans une seule
échelle : le point 2.5 y figurait deux fois (under 2.68 et under 1.21).
`run_engine._aligner_sur_meme_ligne` indexe l'échelle par point, le dernier
gagne : le moteur comparait le Under 2.5 du match entier chez le soft au
Under 2.5 de la PREMIÈRE MI-TEMPS chez l'exchange. Deux paris différents
comparés — l'artefact d'A6, revenu par le nom du marché au lieu du signe de
la ligne. Le handicap a la même porte (« 1st Half Handicap »).
Correction : `matchbook._est_sous_marche` — un marché dont le nom porte un
qualificatif de sous-marché (half, 1st/2nd, team, quarter, period, corner,
card, booking) est écarté des totals ET des handicaps. Un marché sans nom
reste accepté : perdre la seule source de totals sharp du stack sur une clé
absente coûterait plus qu'un doublon.
⚠️ Ces edges refusés n'ont jamais atteint le ledger ; mais tout signal
totals/spreads « Matchbook » émis AVANT cette date est suspect de la même
confusion si sa ligne existait en mi-temps. À garder en tête pour la
recalibration A6.
Gardien : `tests/test_matchbook.py::TestLesSousMarchesNeSontPasLeMatchEntier`.

### Matchbook : des totaux d'équipe nommés par le club et des quarts de ligne lus dans le nom du club (2026-10-23)

Journée du 2026-10-23 à 5 signaux, 0 en foot. Dans les logs des scans
standard, trois EV absurdes refusées par `MAX_EDGE` (plafond d'edge appris
soccer ≤ 6 %) :
- « Ipswich Town vs Nottingham Forest | SOC Under 2.5 — EV 84.55 % » (scan
  11:18 UTC, run 39944330928), puis 84.19 % (scan 17:45, run 39997662713) ;
- « Coventry City vs Fulham | SOC Under 2.5 — EV 71.38 % » (17:45) ;
- « 1. FC Heidenheim vs Energie Cottbus | SOC PS -1.0 — EV 301.65 % /
  316.98 % » (scan 16:11, run 39984636330).
Le log ALIGNE montrait « soft +2.50 / sharp +1.50 » et un Over 2.5 sharp à
14 %. La même signature que l'entrée précédente, revenue par deux autres
portes.

Cause 1, les totaux. `core/matchbook.py::_est_sous_marche` ne reconnaissait
un total d'équipe qu'au mot « team » (« Home Team Total Goals », relevé du
2026-08-28). Sur Premier League et Championship, Matchbook les nomme
désormais par le CLUB : « Nottingham Forest Goals Over / Under », « Ipswich
Town Goals Over / Under ». Le point 2.5 figurait 3 fois dans l'échelle ;
`run_engine._aligner_sur_meme_ligne` indexe l'échelle par point, le dernier
gagne → un total d'équipe (7.4 / 1.16) comparé au total du match chez 1xbet.
La ligne principale sharp devenait parfois un total d'équipe à 1.5.
Cause 2, les handicaps. `_line_point` remontait les mots du runner jusqu'au
premier nombre ; sur un quart de ligne « 1. FC Heidenheim (-1.0/1.5) », il
lisait le « 1. » du NOM DU CLUB → +1.0. Quatre quarts de ligne devenaient de
faux « +1.0 » avec `away_point` None, d'où Cottbus -1.0 coté ~2.0 par le
« sharp ». Tout club à nombre dans le nom est exposé (1. FC Köln, Mainz 05,
Schalke 04, Hannover 96…).
MESURÉ le 2026-10-23 sur l'API Matchbook réelle (sans clé) : 387 matchs de
foot, 10 avec des totaux d'équipe non filtrés (tous Premier League /
Championship), barreau 2.5 faussé sur les 10, ligne principale sharp faussée
sur 6 ; 16 matchs de clubs à nombre, 8 échelles de handicap avec de fausses
lignes. Noms de marchés relevés sur 6 sports (foot, basket, NFL, hockey,
tennis, MMA) : le match entier s'appelle exactement « Total » / « Handicap »
partout.
Dégâts : AUCUN signal émis sur une ligne faussée. Ledger vérifié : 0 signal
de totaux foot via exchange en Premier League / Championship sur 60 jours,
0 handicap ±1.0 sur un club à nombre sur 90 jours — les erreurs étaient
toujours énormes, donc bloquées par `MAX_EDGE`. L'effet réel est inverse :
des totaux EPL/Championship dont Matchbook était la seule référence sharp
étaient comparés à un total d'équipe, donc rejetés — des paris CACHÉS, pas
inventés. Ce n'est PAS la cause de la journée creuse : meilleur EV foot
légitime du jour +2,49 %, sous le seuil de 4 %, sur 7 scans.

Fait :
- `_est_sous_marche(market, equipes)` : un marché qui porte le nom d'une des
  deux équipes (≥ 3 caractères) est un sous-marché ; `_totals_odds(event,
  home, away)` lui passe les équipes.
- `_points_uniques` appelé DANS `_echelle` (partagée par Matchbook et
  Smarkets) : un point coté par deux marchés est refusé comme ambigu — A6 :
  refuser plutôt que comparer deux paris différents. L'échelle peut alors
  sortir vide : `core/smarkets.py` ne publie plus de `totals`/`spreads` vides
  (sinon `ech[0]` levait `IndexError`).
- `_line_point` ne lit plus que le DERNIER mot du runner ; un quart de ligne
  « (a/b) » rend None.
Rejoué sur les données réelles des 6 sports après correctif : 449 échelles de
totaux identiques à celles du seul marché « Total », 0 marché perdu,
0 handicap incohérent. Le garde des doublons n'a rien écarté sur ce relevé :
le filtre par nom suffit, le garde est un filet.
Smarkets n'a aucun des deux défauts : ligne lue dans `market_type.param`
typé, sous-marchés à type propre (`FIRST_HALF_*`, `HOME_TEAM_*`).
Pas fait : les quarts de ligne Matchbook restent ignorés, comme ils l'étaient
déjà pour les clubs sans nombre — pas de support des lignes asiatiques à
quart. Aucun seuil touché.
⚠️ Ne pas « simplifier » en n'acceptant que le nom exact « Total » :
`test_un_marche_sans_nom_reste_accepte` protège la seule source de totaux
sharp si l'API cessait de nommer ses marchés, et un renommage (« Total
Goals ») couperait la source en silence.
⛔ Ne jamais relire la ligne d'un runner ailleurs que dans son DERNIER mot :
le nom du club précède la ligne, et il peut contenir un nombre.
Gardien : `tests/test_matchbook.py::TestLesTotauxDEquipeNommesParLeClub`,
`tests/test_matchbook.py::TestUnQuartDeLigneNEstPasUneLigne`,
`tests/test_smarkets.py::test_un_point_cote_deux_fois_est_refuse_sans_casser_la_source`
(8 des nouveaux tests échouent sur l'ancien code ; le test Smarkets aussi).

### Étaler le SETTLEMENT était une faute — corrigé le 2026-08-28

Le rythme de dépense posé la veille avait été appliqué sans distinction. Il
n'a de sens que pour les SCANS : un scan tardif vaut mieux qu'un scan
matinal, parce que le slate européen entre dans la zone jouable le soir. Un
AUDIT, lui, règle des signaux dont le match est DÉJÀ joué — le reporter ne le
règle pas mieux, il le laisse sortir en `expired`.
Mesuré le 2026-08-28 à 01:15 : `search_credits_left()` rendait **6** (le
plancher du rythme) contre `CLV_CREDIT_RESERVE` = 12, et l'audit sautait —
« CLV SKIP | … 6 crédits restants réservés au settlement ». La réserve
existe pour empêcher exactement cette famine, et le rythme la recréait par
en dessous.
⛔ `search_exhausted()` et `search_credits_left()` n'ont qu'UN consommateur,
`core/audit_engine`, et il s'en sert pour décider d'écrire un état TERMINAL.
Elles répondent donc désormais « le settlement peut-il encore chercher ? » —
budget entier du jour, **sans rythme, sans dépendance à l'heure**.
⚠️ ET LE DRAPEAU EST LEVÉ DANS `audit_engine.run()`, PAS dans `run_audit.py`.
L'audit a plusieurs points d'entrée (cron, `/api/audit/run`) ; un seul qui le
pose est un oubli qui attend son tour.
⚠️ Symptôme à reconnaître : une suite VERTE le soir et ROUGE le matin. Six
tests sont tombés au passage de minuit — un test qui dépend de l'heure réelle
est pire qu'un test absent, il donne une confiance fausse la moitié du temps.
Gardien : `tests/test_tavily_budget.py::TestVueSettlementSansRythme` — dont
`test_et_ils_depassent_la_reserve_CLV_des_le_matin`, qui compare au vrai
`CLV_CREDIT_RESERVE` plutôt qu'à un nombre recopié.

### QUATRE sources, la même panne : le budget du soir était mangé le matin (2026-08-27)

Découverte quatre fois de suite dans la même soirée, en cherchant pourquoi
« pauvreté de signaux » alors que le moteur tournait et qu'aucun seuil
n'avait bougé. Chaque source avait un compteur qui l'empêchait de DÉPASSER
son plan. Aucune n'avait de quoi dire QUAND le dépenser.

    api-sports    budget de SCAN 64/64 dès 19:20  → slate sharp Tier 2 42 → 25
    odds-api.io   « budget journalier atteint (400/400) » à 20:05, 408/400 le soir
    Tavily        plan MENSUEL épuisé — compteur JAMAIS partagé entre les runs
    Groq          TPD des deux organisations à sec dès 18:10

Le cas Tavily est le pire et mérite d'être nommé : `_tavily_used` est un
global de MODULE, donc remis à zéro à chaque processus, avec un budget de 25
par run. Le plan gratuit fait 1 000 crédits par MOIS et ce dépôt lance ~40
runs par jour : jusqu'à 1 000 crédits par JOUR contre un plan MENSUEL de
1 000. « Tavily: plafond de PLAN atteint (HTTP 432) » n'était pas un pic
d'usage, c'était l'état permanent. `core/daily_quota.py` existe exactement
pour ça et son docstring cite api-sports et odds-api.io — pas Tavily, qui n'y
avait jamais été câblé.
⚠️ CE QUE ÇA COÛTAIT, ET C'EST LE VRAI SUJET : Tavily est l'ÉTAGE 2 de la
recherche de prix Pinnacle, groq/compound-mini l'ÉTAGE 1. Les deux mouraient
ENSEMBLE, chaque soir, faute d'être rationnés l'un comme l'autre — d'où
« Pinnacle/Search: 0/25 prices received ». Sur 5 runs : **141 refus « Échec
prix Sharp »** (dont 81 en tennis, structurellement sans source sharp),
57 `LINESKIP`, 19 `CONFLIT SHARP`, et **zéro** `PLAFOND`, **zéro** `SUSPECT`.
Aucune garde d'edge ne refusait quoi que ce soit : elles n'étaient pas
atteintes, faute de candidats. Baisser un seuil n'aurait rien changé.
Remède unique, posé UNE fois : `daily_quota.paced_allowance(budget, floor)`
n'ouvre à chaque heure que la fraction du budget correspondant à la journée
UTC écoulée, avec un plancher d'un cycle pour que le premier run du jour
parte toujours. Aucun budget n'est augmenté — api-sports a déjà coûté une
SUSPENSION de compte le 2026-08-20.
⛔ AUCUNE COPIE. La formule vit dans `core/daily_quota.py` et nulle part
ailleurs : quatre sources l'appellent, et `tests/test_rythme_des_sources.py`
::`test_le_rythme_vit_a_UN_seul_endroit` échoue si quelqu'un la recopie
(règle dure n°6 — la panne la plus fréquente de ce dépôt).
⚠️ Réserve du settlement partout, tenue EN NÉGATIF : `prioriser_settlement()`
n'est levé que par `run_audit.py`, jamais par un scan. C'est un drapeau de
PROCESS et non une variable d'env — l'env est posé par les workflows, et un
scan qui en hériterait mangerait la réserve en silence. Un signal dont le
score n'a pas pu être cherché sort en `expired` et n'apprend plus rien.
⚠️ Budget épuisé ≠ abandon : l'étage 1 rationné SAUTE vers Tavily. C'est tout
l'intérêt d'avoir deux étages, et c'est ce qui ne se produisait jamais.
Gardien : `tests/test_rythme_des_sources.py` — il DÉRIVE la liste des sources
budgétées et exige que chacune consulte le rythme ; une cinquième source
ajoutée sans lui fait échouer la suite. Les exemptions (odds500 filtrée par
IP, 7M qui ne cote rien, Kalshi/Polymarket qui n'émettent jamais) y sont
nommées avec leur motif.

### titan007 coupait à 40 par ORDRE D'HEURE — les grosses affiches n'entraient jamais (2026-08-28)

Vendredi soir, scans golden 17:00 et 17:38 : 13 matchs avec prix sharp, tous
de divisions mineures (Eerste Divisie, Challenge League, Pologne D4, Chili),
0 signal, EV −3 à −9 % partout. Pourtant ce soir : Palace–City, Bayern–
Stuttgart, Milan–Venezia, Lille–PSG, Alavés–Villarreal, Rio Ave–Sporting.
Le moteur ne les voyait QUE côté odds500 (mode ombre, 5/100 mesurés — pas un
levier avant des semaines) sous « alias : budget IA atteint ».
Mesuré sur le calendrier titan007 à 24 h : 238 matchs ; `upcoming.sort(
key=kickoff)` puis `[:40]`. Les positions 0-57 sont TOUTES des coups d'envoi
17:45-18:00 (U21 anglais/belges, Welsh PR, Pologne D3, INT CF…) ;
Bayern–Stuttgart (18:30) est en **position 62**. odds-api.io a la même
signature (`limit=60`, les 60 premiers par heure : 51 U21/U20 et divisions
inférieures). api-sports, lui, était éteint par le rythme de dépense (54/64,
réouverture ~20:37 — après les coups d'envoi). Matchbook AVAIT Bayern,
Milan, Al-Hilal, Boca dans ses 100 marchés — mais `_enrich_from_exchange`
n'enrichit que le slate soft : un sharp sans soft en face n'entre jamais.
Ce n'est ni un seuil ni un alias : c'est l'INGESTION qui servait la masse,
et la masse d'un vendredi 18:00 est du football de comté.
Correction : `source_adapter.LEAGUE_PRIORITY` (rang par liquidité du sharp)
et `league_rank(label)` ; titan007 trie par `(rang, heure)` avant le cap.
Rejoué sur le calendrier réel du soir : les 13 premiers du nouveau tri sont
les 13 affiches ci-dessus, toutes hors du cap auparavant. **Zéro requête de
plus, aucun seuil touché** (règle 10). Les libellés titan (« GER D1»,
« ENG PR »…) rejoignent `LEAGUE_MAP` — une seule table de libellés, et un
test refuse toute clé de priorité qu'aucun libellé ne produit (règle 6).
⚠️ Non fait, faute de pouvoir le vérifier hors CI (clé odds-api.io absente
du `.env`) : le même tri chez odds-api.io demanderait `limit` > 60 sur
`/events` — 1 requête quelle que soit la limite d'après le coût mesuré, mais
rien ne dit que le serveur honore 240. À sonder depuis un run.
FAIT le 2026-09-07, sondé en direct (4 requêtes) : `limit=240` est honoré
(240 rendus, 235 à venir sur 24 h) ; les 60 premiers par heure étaient Iran,
Bulgarie D2, Arabie U21, Israël D2, Norvège D3, NCAA… et les 2 Serie A + 2
LaLiga du soir étaient toutes hors du cap. `league_rank` ne reconnaissait
AUCUN libellé odds-api.io (forme « Pays - Ligue[, phase] », 128 libellés ce
soir-là, tous au rang « inconnu »). Correction : libellés relevés sur trois
calendriers ajoutés à `LEAGUE_MAP`, `_sans_phase` retire « , Clausura » /
« , Knockout stage » pour le RANG seulement (jamais pour l'appariement), et
jamais pour une section féminine/jeunes ; `core/odds_api_io.fetch_sport` lit
le calendrier entier (1 requête), trie `(rang, heure)`, et ne paie les cotes
que pour `cap_pour(sport)` — foot 120, le reste 60. Budget chiffré : +48
req/j (8 scans × ~6 lots de 10), ~290/400 sur la base de la veille (242) ;
critère de retrait : bilan > 360/400 deux jours de suite → cap foot ramené à
60 (décision opérateur du 2026-09-07 : « je veux pas moins de signaux »,
après le passage à 1xbet seul — voir « Un prix qu'on ne peut pas prendre »).
Gardiens : `tests/test_odds_api_io.py::test_les_majeures_passent_avant_le_cap`,
`::test_le_cap_du_foot_est_120_les_autres_60`,
`tests/test_source_adapter.py::TestPrioriteDeLigue` (libellés odds-api.io,
phase, sections annexes).
Gardiens : `tests/test_titan007.py::test_les_ligues_majeures_passent_avant_le_cap`,
`tests/test_source_adapter.py::TestPrioriteDeLigue`.

### Un budget de requêtes ne se sert pas « premier arrivé » (2026-08-27)

Symptôme opérateur : « pauvreté de signaux » le soir, moteur vert, aucun
seuil bougé. La tentation était de baisser un plancher d'émission ; c'était
le mauvais organe. Ce n'est pas la garde qui refusait, c'est le SLATE SHARP
qui s'effondrait — le budget de la source était mangé par les scans du
matin, et les scans du soir (quand se jouent les grosses affiches)
trouvaient le quota vide.

Règle qui en découle, appliquée depuis à OddsAPI : **une allocation par
CRÉNEAU, pas un pot commun.** Le pré-vol vérifie ce qu'il reste avant de
payer, l'allocation quotidienne se dérive du pool et des jours restants, et
un créneau déjà payé ne se repaie pas. Un budget partagé sans réservation
est toujours consommé par le premier appelant.

api-sports elle-même a été RETIRÉE le 2026-09-03 : deux comptes gratuits
suspendus, le second en moins de 24 h et à moins de 100 requêtes/jour — la
règle « un compte gratuit par personne » rattrape tout compte refait après
suspension. Décision opérateur : « vivre sans ». Ne pas la réintroduire.
### OddsAPI déclarée obsolète (2026-08-26), puis RALLUMÉE (2026-09-01)

⚠️ Cette section a porté « OddsAPI est OBSOLÈTE » pendant une semaine après
que ce ne fut plus vrai. Elle est corrigée ici : OddsAPI est le Tier 1
PAYANT du pipeline, alimenté par un pool de comptes gratuits dans
`app_secrets`, et c'est lui qui price tennis, hockey, MMA/boxe, NFL/NCAAF,
Ligue des champions et Euroleague — aucune source gratuite ne les couvre.

Ce qui reste vrai de la décision de 2026-08-26 : `ODDS_API_ENABLED` peut
éteindre le Tier 1 (un pool mort devient alors l'état NOMINAL, pas une
panne), et le module `core/odds_api.py` RESTE quoi qu'il arrive — il n'est
pas qu'une source, ses `SPORT_KEYS` sont le vocabulaire écrit dans
`signals.sport` et relu par `api/index.py` (invariant des sport-keys,
AUDIT.md §2).

Leçon de forme : **une section d'incident qui décrit un état révolu doit
être corrigée, pas empilée.** Ici, un lecteur en aurait conclu que le Tier 1
ne tourne plus, alors qu'il paie chaque scan standard.
### odds-api.io : le plan autorise DEUX books, un seul est sélectionné (2026-08-27)

Le côté SOFT est le goulot de tout le pipeline, et il tenait ce jour-là sur
un unique book. Relevé en interrogeant l'API :

- `/v3/odds/multi` **exige** le paramètre `bookmakers` (HTTP 400 sans lui) ;
- avec `bookmakers=1xbet`, **4 événements sur 10** reviennent sans aucune
  cote — 1xbet ne price ni le NCAA ni les équipes réserves ;
- demander un book de plus : `403 — « You're allowed max 2 bookmakers.
  Allowed: 1xbet »`. **Le plan en autorise deux. Un seul est pris.**
- demander un exchange : `403 — « sharp or exchange books are only available
  on our paid plans »`. Aucun prix sharp ne viendra donc jamais de cette
  source sur le plan gratuit ; c'est Matchbook qui le porte, et lui seul.

Conséquence mesurable : le slate soft d'odds-api.io est peuplé de rencontres
que Matchbook ne cote pas (réserves sud-américaines, NCAA, championnats
islandais) tandis que Matchbook cote Bayern–Stuttgart, Lille–PSG,
Crystal Palace–City — sans prix soft en face. **2 matchs appariés sur 11.**
Le moteur ne peut pas calculer un edge sur un match dont il n'a qu'un côté.

Le second slot est donc le levier le plus lourd du pipeline, et il est
GRATUIT. Le code n'a rien à changer pour en profiter : `selected_bookmakers()`
lit `/v3/bookmakers/selected` à l'exécution (`ODDS_API_IO_BOOKMAKERS` force la
liste si besoin). Ce qui a été corrigé côté code, c'est que le second book
serve à TOUS les marchés et non au seul 1X2 — voir `_line_shopping`.

⚠️ Le choix du second book n'est pas neutre : MelBet est de la même famille
que 1xbet (mêmes lignes, aucune diversification). Un book à large couverture
et à lignes indépendantes ajoute des matchs ET un vrai line shopping — un
meilleur prix exécutable sur le MÊME pari est un edge honnête, pas un
artefact. Réinitialisation : `PUT /bookmakers/selected/clear`.
(2026-09-07 : `_line_shopping` supprimé, un seul book soft désormais — voir
« Un prix qu'on ne peut pas prendre n'est pas un edge ».)

### odds-api.io : un POOL de comptes, budget par compte (2026-08-28)

Le second slot posé (Bet365 + 1xbet, vérifié le 2026-08-28 : Bet365 cote
5/5 des matchs sondés, 1xbet 4/5), le goulot suivant était le QUOTA : 221/400
à 13:00 UTC, tout pour le foot, les cinq autres sports en « rythme de
dépense » à chaque tick. Le plan se compte PAR COMPTE (500 req, 2 books) :
`ODDS_API_IO_KEYS` (CSV, app_secrets d'abord) ajoute des comptes, sur le
contrat de `core/odds_api.candidate_keys` — ordonné, dédupliqué, compte
refusé (401/403/429) écarté pour le processus et MÊME requête rejouée sur le
suivant. Trois règles à ne pas défaire :
- le budget est tenu PAR COMPTE (`_bucket(clé)` = empreinte, jamais la clé :
  le nom finit dans `meta`) — un compte à 400 ne coupe pas les autres ;
- le rythme de dépense porte sur le TOTAL et reste `daily_quota.paced_
  allowance` — aucune copie (`test_le_rythme_vit_a_UN_seul_endroit`) ;
- les books sont lus PAR COMPTE et la garde « aucun bookmaker » passe AVANT
  la requête calendrier : une réponse est servie par un seul compte, donc
  chaque compte doit porter ses deux books lui-même
  (`scripts/odds_api_io_books.py --compte N`).
⚠️ Multi-comptes chez un fournisseur gratuit = risque de conditions
d'utilisation ; api-sports a suspendu le compte le 2026-08-20. DAILY_BUDGET
reste 400/500 par compte. Décision opérateur du 2026-08-28.
Gardiens : `tests/test_odds_api_io.py` (bloc « Pool de comptes »).

### Un prix qu'on ne peut pas prendre n'est pas un edge : le book d'exécution (2026-09-07)

Symptôme : le 2026-09-07 vers 13:34 UTC, la fiche « PLACER LE PARI — 1XBET »
du dashboard affichait « Al-Adalah vs AL Saqer FC · Saudi Arabia - Division 1
· 15:30 UTC — AL-ADALAH +0.5, SOC PS +0.5 @ 1.85, Pinnacle 1.78, edge +4.2 %,
CS:100 ». Sur l'application 1xbet, le handicap asiatique de ce match ne
proposait que des quarts de ligne — 1 (−0.25) 1.833 / 2 (+0.25) 2.129,
2 (+0.75) 1.53 — et aucune ligne +0.5. L'opérateur a demandé pourquoi la
ligne recommandée n'existait pas chez lui.

Cause mécanique, trois organes :
1. `core/odds_api_io._to_match` + `_line_shopping` fusionnaient Bet365 et
   1xbet barreau par barreau (meilleur prix À LIGNE ÉGALE, conforme à A6) —
   mais une ligne cotée par Bet365 SEUL entrait telle quelle dans l'échelle
   étiquetée « 1xbet ». Le book d'origine n'était stocké nulle part : la
   ligne +0.5 à 1.85 n'a pas pu être attribuée a posteriori à l'un ou
   l'autre. Le line shopping n'a jamais eu tort sur le prix ; il avait tort
   sur QUI le proposait.
2. `run_engine._emit` loggait « Melbet=%.3f » en dur et `templates/index.html`
   affichait « PLACER LE PARI — 1XBET » et « Étapes 1XBet » en dur :
   l'étiquette ne disait pas quel book avait fourni le prix, et n'aurait pas
   pu le dire.
3. `core/titan007._soft_price` faisait de même sur les 25 `SOFT_BOOKS`
   (meilleur prix, plafond médiane × 1.10) : le « prix soft » de titan007
   était celui d'un book quelconque parmi 25.

MESURÉ le 2026-09-07 : signal id 10040 (`signals`, `scanned_at`
13:10:28 UTC, `match_id oai_73206442`, `market_key spreads_home`,
`xbet_odd 1.85`, `pinnacle_price 1.78`, `edge_pct 4.21`), run « Scan
standard » GitHub Actions 34125874229. Log du run : « odds-api.io[soccer]:
51 matchs (0 avec prix sharp) / 58 à venir | books=Bet365,1xbet », puis
« SIGNAL | ⚽ Al-Adalah vs AL Saqer FC | SOC PS +0.5: Melbet=1.850 Pin=1.775
Edge=+4.21% Prob=56% HIGH_VALUE », puis « LIGNES | … matchbook pose totals +
spreads (seule référence sharp sur ces marchés) ». Matchbook en direct à
13:40 UTC : Al-Adalah 3.55 / X 3.65 / Al-Saqer 2.26 ; Al-Adalah +0.5 à 1.79,
0.0 à 2.55. La « Pinnacle 1.78 » de la fiche était donc Matchbook.

Décision opérateur (session du 2026-09-07) : « Je joue plus Melbet. 1xbet
uniquement pour l'instant. »

Fait :
- `core/constants.EXECUTION_BOOK = "1xbet"` — décision opérateur, ajoutée à
  la règle 11 de `CLAUDE.md` ;
- `core/source_adapter.est_book_execution` : graphies 1xBet / 1XBET / 1x Bet
  reconnues ; MelBet, 1xBit, BetWinner NON — même famille, mais lignes non
  garanties identiques, et c'est précisément la ligne qui manquait ;
- `core/odds_api_io.usable_bookmakers` ne demande à l'API que le book
  d'exécution + les books sharp. Le slot Bet365 reste posé sur le compte
  mais n'est plus interrogé. Sans book d'exécution parmi les slots d'un
  compte : warning et AUCUNE requête, pas même le calendrier ;
- `_to_match` ne garde que ce book en soft ; `_line_shopping` SUPPRIMÉ ;
- `core/titan007._soft_price` rend le prix du book d'exécution seul, borné
  par la médiane des `SOFT_BOOKS` (le plafond anti-book-figé est conservé ;
  `None` si le book d'exécution est lui-même au-dessus du plafond) ;
- `run_engine` loggue « %s=%.3f » avec `EXECUTION_BOOK` ; `api/index.py`
  passe `execution_book` au template, `index.html` en dérive ses trois
  libellés (règle 6) ;
- `docs/actions_operateur.md` §2 (choix du second book) marqué sans effet ;
  en-tête de `scripts/odds_api_io_books.py` mis à jour.

PAS fait, et pourquoi :
- pas de colonne « book soft » dans `signals` : tant qu'il n'y a qu'un book
  d'exécution, la colonne serait une constante ; la migration viendra avec un
  second book, s'il vient ;
- le libellé « Pinnacle » du dashboard reste alors que la référence est
  souvent Matchbook — autre sujet, à traiter à part. Piège d'ici là : sur le
  dashboard, « Pinnacle » désigne la référence sharp QUELLE QU'ELLE SOIT ;
- la couverture odds-api.io va BAISSER : 51 matchs cotés avec Bet365+1xbet
  le 07/09 à 13:11, contre 8/60 avec 1xbet seul le 27/08 à 20:00. C'est
  voulu : un match que seul Bet365 cote n'est pas jouable par l'opérateur,
  donc n'est pas un signal. À mesurer sur les prochains runs, ligne
  « odds-api.io[soccer]: … | books=1xbet ».

⚠️ Ne pas « rétablir la couverture » en remettant un second book soft dans
`usable_bookmakers` : c'est exactement l'artefact — des lignes que
l'opérateur ne peut pas prendre, étiquetées à son book. Un second book ne
reviendra qu'avec le book d'origine STOCKÉ par ligne et affiché sur la fiche.
⛔ `EXECUTION_BOOK` = décision opérateur (règle 11) ; en changer exige une
instruction explicite dans la session courante.

Gardiens : `tests/test_book_execution.py` (nom unique, graphies,
moteur/dashboard sans nom en dur, `XBET_KEY` « onexbet » cohérent) ;
`tests/test_odds_api_io.py::test_seul_le_book_d_execution_fournit_le_prix_soft` (devenu `::test_chaque_ligne_porte_son_book_al_adalah_2026_09_07` le 2026-09-08),
`::test_un_compte_sans_book_d_execution_ne_demande_rien`,
`::test_un_book_sharp_en_second_slot_est_toujours_demande` ;
`tests/test_titan007.py::test_le_prix_soft_est_celui_du_book_d_execution_pas_le_meilleur`,
`::test_un_book_d_execution_fige_ne_donne_pas_de_prix` (plafond book par book depuis le 2026-09-08),
`::test_un_meilleur_prix_ailleurs_nest_pas_pris`.

### Le second book revient avec son nom sur chaque ligne (2026-09-08)

Symptôme : soirée de Ligue des champions du 2026-09-08 sans UN signal. Les
scans standard de 11:10, 13:10 et 16:09 UTC et le scan forcé sur 48 h de
16:19 ont rendu 0 candidat (runs GitHub Actions 34219272904, 34230364691,
34249285768, 34250336248). Sur les affiches UCL, 1xbet colle au sharp : tous
les marchés en EV négatif, entre −1 % et −5,5 %. Ce n'est pas une panne,
c'est le prix du 07/09 : le passage à 1xbet seul avait supprimé le line
shopping, et la couverture odds-api.io était déjà tombée de 51 matchs cotés
(Bet365+1xbet) à ~8 (1xbet seul, mesure du 27/08 citée dans l'entrée
précédente). Un book seul qui colle au sharp ne laisse rien à prendre.

Cause mécanique : l'entrée du 07/09 posait la condition du retour d'un second
book — « le book d'origine STOCKÉ par ligne et affiché sur la fiche ». Aucun
organe ne le permettait : pas de colonne, pas d'attribution par côté dans les
échelles de handicaps/totaux, un seul bloc 1X2 par match, libellés dérivés
d'une constante unique. C'est cette condition qui est construite ici.

Décision opérateur (session du 2026-09-08, règle 11) : « Oui pour le second
book d'exécution », puis « Bet365 plus d'autres disponibles, plusieurs à la
fois ».

Fait :
- `core/constants.EXECUTION_BOOKS = ("1xbet", "bet365")` ; `EXECUTION_BOOK =
  EXECUTION_BOOKS[0]` reste le book de RÉFÉRENCE (départage des égalités de
  prix, libellés sans ligne sous la main) — un signal porte toujours SON
  book ;
- nouveau module `core/execution_books.py` : `book_canonique` (« Bet 365 »,
  « BET365 », « 1x Bet » → nom canonique ; MelBet, 1xBit, BetWinner
  REFUSÉS, même raison que le 07/09), `ordre`, `fusionner_lignes`
  (handicaps/totaux fusionnés À LIGNE ÉGALE ; chaque côté de chaque barreau
  porte `books = {côté: book}` ; une ligne qu'un seul book cote entre
  attribuée à lui — l'Al-Adalah +0.5 du 07/09 serait sortie « chez bet365 »,
  pas sous la fiche 1xbet ; ligne principale = la plus équilibrée, JAMAIS la
  mieux payée — A6), `book_du_cote`, `choisir_bloc_h2h` (sur le 1X2, UN bloc
  ENTIER par book, départagé sur le prix FINAL exécutable, favori fixé par
  le book de référence : les deux jambes du DNB synthétique de
  `core.math_engine.to_binary` partent chez le MÊME book). `core.source_
  adapter.est_book_execution` délègue à ce module ;
- sources : `core/odds_api_io._to_match` pose `h2h_par_book` et fusionne les
  échelles ; `usable_bookmakers` demande tous les books d'exécution + les
  sharp — le slot Bet365 posé le 27/08 est de nouveau interrogé
  (`books=Bet365,1xbet`). `core/odds_api._parse_event` : `ODDS_API_BOOK_KEYS
  = {"1xbet": "onexbet"}`, paramètre `bookmakers` DÉRIVÉ de cette table
  (`_execution_keys`), plus de liste en dur. `core/titan007._soft_prices` :
  un bloc par book d'exécution, plafond médiane appliqué book PAR book (un
  1xbet figé n'efface plus Bet365). `core/harvester._fusionner_h2h` : fusion
  entre sources book par book — jamais une issue Bet365 dans un bloc 1xbet ;
- moteur `run_engine.py` : `_process_h2h` choisit le bloc via
  `choisir_bloc_h2h` ; `_dnb_draw_odd(bloc, sport)` lit la cote du nul dans
  le bloc RETENU ; totals/spreads passent `soft_book=book_du_cote(...)` ;
  `_emit(..., soft_book=None)` écrit `signal["soft_book"]` et loggue
  « book? » quand le prix n'est pas attribuable — jamais le book de
  référence par défaut ; `_OPTIONAL_COLS` reçoit `soft_book`, `_SLATE_KEYS`
  reçoit `h2h_par_book` (cache reprice) ; Telegram `_signal_block` ajoute
  « · chez *bet365* » ;
- persistance : `sql/migrate_v10_13_soft_book.sql` — `soft_book text` sur
  `signals`, `ai_learning_ledger` et leurs deux archives ; backfill '1xbet'
  pour les lignes émises depuis le 2026-09-07 14:37 UTC (commit 8b6ea55,
  book unique par construction), NULL avant — le mix Bet365/1xbet n'était
  pas tracé, on ne devine pas. `soft_book` est rafraîchi AVEC le prix
  (`_FIGES_AU_RAFRAICHISSEMENT` inchangé : un book et un prix de deux ticks
  différents seraient la fiche mensongère du 07/09). `core/db.log_to_ledger`
  et `backfill_ledger.py` recopient la colonne ;
- dashboard : `api/index.py` passe `execution_books` ; `templates/index.html`
  — badge `.sig-book` par ligne dans la liste, `#m-book` dans le titre de la
  modale et `#s-book` dans les étapes remplis PAR LIGNE depuis
  `s.soft_book` (« ? » si NULL) ; CSS `api/static/css/predator.css`.

PAS fait, et pourquoi :
- Bet365 chez OddsAPI : la seule clé existante est la version australienne,
  qui n'est pas le book de l'opérateur — non demandé ;
- un troisième book : le plan gratuit odds-api.io n'a que deux slots par
  compte. En ajouter un = l'ajouter à `EXECUTION_BOOKS` ET à une source qui
  le sert, même commit — gardien
  `test_chaque_book_de_la_liste_est_servi_par_au_moins_une_source` ;
- `core/closing_line._selection_point` relit encore la ligne depuis le
  libellé de la sélection : deuxième implémentation de « même ligne »,
  divergence préexistante, non traitée ici ;
- l'index unique `(match_id, market_key)` reste : un signal par marché, le
  book gagnant est celui du signal. Pas de « même pari chez deux books ».

Mesure attendue : sur les lignes réglées POSTÉRIEURES à ce commit, réussite
et CLV PAR `soft_book` (règle 7 : Wilson + point mort après taxe). Critère
de retrait (règle 13) : si sur 30 lignes Bet365 réglées le CLV moyen est
négatif, ou si l'écart de ligne (« ligne inexistante chez le book »)
réapparaît, retirer Bet365 de `EXECUTION_BOOKS`. Revue le 2026-09-22.

⚠️ La fusion se fait à LIGNE ÉGALE et le bloc 1X2 est pris ENTIER chez un
seul book. Prendre « le meilleur prix par issue » entre deux books recrée
l'artefact du 07/09 (un pari que personne ne cote) — et casse le DNB
synthétique, dont les deux jambes doivent venir du même book.
⚠️ `soft_book` NULL veut dire « non attribuable », jamais « 1xbet par
défaut » : le repli sur le book de référence est précisément ce qui a rendu
la fiche du 07/09 fausse.
⛔ `EXECUTION_BOOKS` = décision opérateur (règle 11) ; y ajouter ou en
retirer un book exige une instruction explicite dans la session courante.
⛔ Sans la migration v10_13 appliquée, `_save` retire la colonne
(`_OPTIONAL_COLS`) et l'INSERT passe : le book est perdu en silence, pas le
signal. Vérifier en base, pas dans le dépôt (`.claude/rules/sql.md`).

Gardiens : `tests/test_second_book_execution.py` (`TestFusionALigneEgale`,
`TestBlocH2H`, `TestLeBookVoyage` — signal, ledger, Telegram, cache reprice —,
`TestFusionEntreSources`,
`::test_la_migration_pose_la_colonne_sur_les_quatre_tables`,
`::test_chaque_book_de_la_liste_est_servi_par_au_moins_une_source`) ;
`tests/test_book_execution.py` (liste unique, graphies, clés OddsAPI dérivées,
aucun nom en dur moteur/dashboard) ;
`tests/test_odds_api_io.py::test_chaque_ligne_porte_son_book_al_adalah_2026_09_07`,
`::test_deux_books_sur_la_meme_ligne_meilleur_prix_par_cote` ;
`tests/test_titan007.py::test_un_bloc_par_book_d_execution_jamais_un_max_par_issue`,
`::test_un_book_d_execution_fige_est_ecarte_pas_les_autres`,
`::test_tous_les_books_d_execution_figes_ne_donnent_pas_de_prix` (ces deux
derniers remplacent `test_un_book_d_execution_fige_ne_donne_pas_de_prix`
cité par l'entrée du 07/09).

### Le meilleur prix envoyait chez Bet365 des paris que 1xbet servait (2026-09-27)

Symptôme (opérateur) : « certains paris de Bet365 n'existent pas chez 1xbet, par
exemple des +0.5 ; je ne joue que 1xbet ». Mesuré du 09/09 au 27/09 : 48
recommandés sur 141 (34 %) sont sortis chez Bet365, dont 28 handicaps, 18
totaux et 2 h2h.

Cause : `fusionner_lignes` gardait, par ligne et par côté, le MEILLEUR prix des
deux books, et oubliait l'autre. Bet365 à 2,12 contre 1xbet à 2,08 sur la même
ligne donnait un signal Bet365, injouable pour l'opérateur, alors que 2,08
passait les barrières. Une partie des cas vient bien de lignes absentes chez
1xbet (+0.5 chez Bet365, +0.25/+0.75 chez 1xbet). Le reste était un choix de prix.
Second trou : le digest de 2 h ne nommait pas le book.

Correctif, sans couper Bet365 (`EXECUTION_BOOKS` inchangé, règle 11) :
- la fusion garde TOUS les prix par barreau (`prix_books`) ; le meilleur prix et
  `books` ne changent pas ;
- `run_engine._emit_book_prefere` (totaux et handicaps) tente d'abord `_emit` au
  prix du book de référence (`execution_books.prix_reference`, premier de
  `EXECUTION_BOOKS`), puis au meilleur prix seulement s'il n'émet pas. `_emit`
  est pur : toutes ses barrières servent deux fois, aucune n'est recopiée ;
- un signal resté chez un autre book porte « ⚠️ bet365 seulement — absent ou
  insuffisant chez 1xbet » (Telegram et digest). Le digest nomme désormais
  le book, et le badge du dashboard porte ⚠ avec l'explication au survol.

Le moteur ne nomme toujours aucun book : seul `core/execution_books.py`
connaît la liste (`tests/test_book_execution.py`). Hors périmètre : le h2h
(2 cas, et un bloc 1X2 à deux jambes chez un seul book), et toute
« équivalence » entre lignes différentes (A6). Le ledger enregistre désormais
le prix 1xbet quand il est retenu : c'est le prix réellement joué. Gardiens :
`tests/test_book_prefere.py`.

### Périmètre sports (2026-08-22)

eSports/tennis de table/volley/handball RETIRÉS
(`RETIRED_SPORTS`, garde dans `_emit`, données historiques conservées) ; MMA/boxe/NFL/
LdC/UEL/Euroleague sur flux OddsAPI réel (pré-vol 0 crédit, `SEASON_OPENS` pour la NFL).
Plus aucun sport pricé par recherche web. Détail : `reports/refonte_scope_2026-08.md`.

### Sources gratuites Asie

(mission 3, 2026-08-22) : cadre commun `core/source_adapter.py`
(appariement par temps+ligue+STRUCTURE de cotes, jamais par nom ; divergence en
POINTS de probabilité, pas en % relatif — un seuil relatif crie au loup sur tout
outsider) ; `core/odds500.py` (odds.500.com, 30 books dont Pinnacle `cid=1055`,
books identifiés par marge+pays car les noms sont masqués), `core/sevenm.py`
(7M = source de NOMS anglais, pas de cotes — aucun endpoint de cotes gratuit),
`core/prediction_markets.py` (Kalshi/Polymarket, rôle consensus).
Nowgoal/win007 = MORTE depuis les runners (DNS), ne pas réessayer.
Dictionnaire `team_aliases` (`sql/migrate_v10_3_team_aliases.sql`) :
clé = identifiant numérique de la source, pas le libellé ; un nom résolu ne
repasse jamais par l'IA. Migration APPLIQUÉE le 2026-08-22 — vérifié en base
le même jour (table présente, 12 lignes). L'ancienne mention « À APPLIQUER »
contredisait la ligne suivante ; une consigne qui se contredit fait rejouer
une migration déjà passée.
Câblage : `core/free_sources.py` (appelé EN DERNIER par harvester.fetch_matches,
car il se mesure contre les sources déjà collectées). odds500 démarre en MODE
OMBRE → rend [] tant qu'il n'a pas 100 matchs appariés à <2 pts de divergence :
zéro signal au premier déploiement, c'est voulu. Coupe-circuit `FREE_SOURCES=0`.
Un match dont une équipe ne se résout pas est ÉCARTÉ, jamais émis en chinois.
Curseur `meta.sevenm_sitemap_cursor` OBLIGATOIRE : le sitemap 7M (435 ids
au 2026-08-26, pas 936) commence par des coupes mineures sans recoupement —
sans curseur, 0 alias appris à chaque run et branchement inerte en silence.
Le curseur NE SUFFIT PAS : mesuré le 2026-08-26 sur 30 ids de tête, 0 échec
de requête mais **27 matchs DÉJÀ JOUÉS** et 3 utiles seulement (le sitemap
n'est pas trié par coup d'envoi et traîne plusieurs jours de passé). D'où
`meta.sevenm_past_gids` : un match joué ne redevient jamais à venir, on ne
le repaie donc plus jamais. Rendement mesuré 10 % → 30 % dès le 2e run, et
croissant. La mémoire est refermée sur le sitemap courant à chaque écriture,
sinon elle gonfle sans fin.

### Le pont d'alias : ce qu'un dictionnaire appris coûte vraiment (2026-08-28)

`team_aliases` est parti le 2026-09-03 avec les sources qu'il servait. Trois
mesures méritent de survivre, parce qu'elles se reproduiront au prochain
rapprochement de noms :

- **Un pont d'alias apprend des alias FAUX.** Le « slate de confiance » en
  avait appris quatre sur cinq (associations entre équipes distinctes jouant
  le même soir). Un alias appris sans vérification est pire qu'aucun alias :
  il fait régler un pari sur le mauvais match.
- **Sa mise en route coûte ~11 jours** de collecte avant de converger. Ce
  délai se paie avant tout bénéfice, et il doit être budgété comme tel.
- **Deux de ses chemins étaient morts en silence** : le code existait,
  personne ne l'appelait. Une capacité posée et non branchée ne lève aucune
  erreur — c'est le même piège que le proxy Betfair.
### odds500 : un mur anti-bot servi en HTTP 200, puis le retrait (2026-09-01 → 09-03)

Source RETIRÉE le 2026-09-03 (décision opérateur : « si une source est
inutilisable, il faut la dégager »), avec tout ce qui n'existait que pour
elle. Ce qui reste à en tirer, et qui vaut pour n'importe quelle source
gratuite :

1. **Un HTTP 200 peut être un mur.** Depuis le 2026-09-01 11:40 UTC,
   500.com servait le défi anti-bot Tencent EdgeOne (script obfusqué de
   ~1 ko posant un cookie `EO_Bot_Ssid`) À LA PLACE du calendrier, en 200.
   Le parseur ne trouvait rien et rendait `[]`.
2. **`[]` est un retour « propre » : il ne déclenche rien.** Ni WARNING, ni
   run contract, ni alerte. La source est morte du 01/09 au 02/09 sans une
   ligne de log — quota tombé de ~400 à 14 requêtes/run. D'où la règle :
   une source qui rend vide DOIT savoir dire pourquoi (`mur_anti_bot()`
   nommait le mur ; `core/net.describe_failure` fait ce travail pour les
   autres).
3. **Un défi JavaScript ne se contourne pas par un relais.** Le filtrage
   par IP, oui (proxy/Worker) ; une porte fermée à tout client sans moteur
   JS, non.
### Le proxy gratuit rate une requête sur trois — et ça coûtait la source (2026-08-28)

Mesuré au lendemain du déblocage, trois GET identiques sur 500.com à travers
le proxy Webshare : **un timeout de handshake TLS à 40 s, deux réponses en
~1 s**. Un proxy gratuit et partagé est instable par construction.
Sans reprise, cette unique requête ratée rendait `_get` None, le calendrier
repartait vide, et odds500 loggait « 0 match dans les 24h » — INDISCERNABLE
d'un blocage réel. On venait de payer un proxy pour lever un blocage ; le
perdre un run sur trois sur un aléa réseau n'a pas de sens.
`net.open_with_retry()` reprend DEUX fois au plus, et seulement sur les
échecs de TRANSPORT (timeout, connexion refusée, coupure TLS). Un `HTTPError` — 403,
404, 429 — est une RÉPONSE du serveur : la rejouer ne changerait rien et ne
ferait que marteler la source, ce que `robots.txt` et le budget journalier
existent pour éviter. L'échec final remonte tel quel : l'appelant garde son
`except` et son message, seul le nombre d'essais change.
⚠️ Le helper vit dans `core/net.py` et NON dans chaque source : odds500 et 7M
passent par le même proxy, donc par la même instabilité. Une seule des deux
protégée serait une liste qui diverge (règle dure n°6), et c'est exactement
ce que garde `test_les_deux_sources_du_proxy_l_utilisent`.
⚠️ UNE reprise ne suffisait pas, et c'est mesuré : depuis un runner le
2026-08-28, les DEUX tentatives ont échoué sur le même scan (« handshake
timed out » puis « Remote end closed connection ») alors que le même proxy
rendait **6/6** depuis un poste de dev à la même minute. Le chemin
runner → proxy est plus fragile, et les échecs se GROUPENT. D'où 3 tentatives
(`FREE_SOURCES_TENTATIVES`) : à ~1 échec sur 3, le risque de perdre la source
sur un run passe de 11 % à 4 %, pour une requête de plus en cas d'échec
seulement.
Gardien : `tests/test_free_sources_wiring.py::TestRepriseSurEchecPassager`.

### Une source filtrée par IP se route par un proxy — et le proxy se vérifie (2026-08-27)

odds500 (retirée depuis) rendait 0 match depuis les runners GitHub et 15
depuis un poste de dev : filtrage par plages IP, pas un bug. Le remède —
sortir par un proxy à IP européenne (`{SOURCE}_PROXY` puis
`FREE_SOURCES_PROXY`, résolus par `core/net.py` depuis `app_secrets`, donc
rotatifs sans redéploiement) — sert encore aux sources de scores.

Deux pièges rencontrés ce jour-là, toujours d'actualité :
- **Un proxy souscrit n'entre pas tout seul dans le pipeline** : il faut la
  variable ET qu'elle atteigne le job (`scripts/ci_env.py`). Vérifié le
  2026-08-27 : aucun proxy n'était posé nulle part.
- **Tester depuis un Codespace ne prouve rien** : ici, ça marche déjà sans
  proxy. La preuve se fait sur un vrai run GitHub Actions.

Le Smart Placement de Cloudflare a été essayé sur le Worker relais : il
déplace l'exécution, pas la plage IP de sortie — insuffisant contre un
filtrage géographique.
### Un proxy posé était CAPTÉ par le relais, en silence (2026-08-27)

« J'avais installé un proxy » — et rien n'avait changé. Deux causes,
cumulées, et aucune ne produisait le moindre message d'erreur.

1. AUCUN PROXY N'ÉTAIT POSÉ NULLE PART. Vérifié le 2026-08-27 : ni dans
   `app_secrets` (qui ne porte que les 3 clés de cotes), ni dans les secrets
   GitHub Actions (seuls `FREE_SOURCES_RELAY` et `..._TOKEN` existent), ni
   dans `.env`. Le bloc `env:` des workflows affichait bien
   `FREE_SOURCES_PROXY:` et `ODDS500_PROXY:` — VIDES. La plomberie est
   complète depuis le 2026-08-26 (`scripts/ci_env.py::RELAYS`) ; il ne
   manquait que la VALEUR. Un proxy acheté chez un fournisseur n'entre pas
   tout seul dans le pipeline : il faut poser le secret.
2. ET MÊME POSÉ, IL AURAIT ÉTÉ IGNORÉ. La règle « le relais gagne si les
   deux sont posés » datait du 2026-08-26, quand le relais était le seul
   mécanisme et qu'on ignorait encore d'où il sortirait. On le sait depuis :
   un Worker s'exécute au colo le plus proche de l'APPELANT — IAD depuis les
   runners — et 500.com refuse cette IP. Le relais est donc PROUVÉ inopérant
   là où le pipeline tourne, et le proxy est le remède documenté.
   ⛔ PRÉCÉDENCE INVERSÉE : `net.prepare()` laisse l'URL intacte dès qu'un
   proxy est configuré pour la source, et le dit dans les logs. Poser un
   proxy est un geste EXPLICITE qui n'a qu'une raison d'être — contourner ce
   blocage précis. L'ancienne règle menait au pire scénario : capacité payée,
   jamais empruntée, invisible.
   Le relais reste le chemin par défaut quand aucun proxy n'est posé.
Gardien : `tests/test_free_sources_wiring.py::TestModeRelais`
::`test_un_proxy_pose_l_emporte_sur_le_relais` et
::`test_sans_proxy_le_relais_reprend_la_main`.
⚠️ Ce qui tranche reste un run DEPUIS UN RUNNER GitHub : `describe_failure`
nomme le colo, et un 403 SANS `X-Relay-By` n'a pas la même cause qu'avec.

### Kalshi/Polymarket

(Tous deux RETIRÉS le 2026-12-13 — voir « Kalshi retiré » en tête de
section. Ce qui suit est l'historique.)

BRANCHÉS le 2026-08-26 (`free_sources.measure_slate_consensus`,
appelé par `harvester._fetch_multi_book`). Ils étaient importés NULLE PART
hors de leurs tests depuis le 2026-08-22 — capacité morte en silence. Rôle
`consensus` : ils MESURENT et n'émettent jamais, ne repricent rien ; ils
crient quand un prix du slate diverge d'un marché qui ne recopie aucun
bookmaker (un « edge » qui est en fait un prix périmé). Couverture honnête :
EPL/UCL/NFL/NBA seulement, et sur 70 fixtures EPL vivantes, **3** portent
des cotes exploitables. Le recoupement avec un slate fait de ligues mineures
est donc structurellement faible — c'est un garde-fou, pas un gisement.

### `strict_team_match` NE NORMALISE PAS la ligature « æ »

« Stabaek » et
« Stabæk » ne s'apparient que par le RATIO de similarité (0,857 ≥ 0,60), pas
par `_normalize_team`. Le ratio tombe à 0,476 dès qu'un côté porte un suffixe
de club (« Stabæk Fotball ») et l'appariement échoue — mesuré le 2026-08-26.
Le contrat est le REFUS silencieux, pas un prix posé au hasard. Élargir la
normalisation toucherait l'appariement de TOUT le pipeline (edge compris) et
ne se décide pas au détour d'un correctif.

### Pièges qui tuent une source en silence

User-Agent avec un accent → urllib encode
en latin-1 → 403 Cloudflare (Polymarket) ; Kalshi rend `yes_bid`/`volume` à `null`
et met les prix dans les champs `*_dollars` en chaîne ; un 1X2 amputé d'une patte
devient indiscernable d'un moneyline et s'apparie avec lui ; la `<description>`
d'un item Google News RSS est le TITRE recopié, pas un extrait — une source qui
« répond » peut ne porter aucun fait (mesuré sur /wiz avant sa suppression,
2026-08-22 — la leçon vaut pour toute source d'actualité).

### robots.txt

sur odds.500.com la QUERY STRING est la frontière (`/fenxi/ouzhi-*.shtml`
autorisé nu, interdit avec `?ctype=`/`?order=`/`?cids=`). Ne jamais paramétrer un
endpoint — gardé par `tests/test_odds500.py::TestRobotsTxt`.


## Règlement, CLV, apprentissage

### Onze audits rouges en trente jours étaient de fausses alertes : « stérile » alors que les sources répondaient (2026-12-13)

Symptôme : `audit.yml` en échec et alerte Telegram « Audit stérile — 0 signal
réglé sur 1 (ou 2) éligibles », à répétition, sans qu'aucune source soit en
panne.

MESURÉ le 2026-12-13, sur 30 jours : audit.yml 241 succès, 11 échecs, 1
annulé (scan.yml 857/857, closing_line 999/1000, reports 360/360, ci 43/43).
Les 11 échecs sont tous « AUDIT STÉRILE — 0 réglé sur 1 (ou 2) éligibles »
alors que les sources RÉPONDAIENT. Exemple du 2026-12-03 : Sivasspor vs
Muglaspor « 2 événements correspondent », Bitlis 1916 vs Kasimpasa « ALIAS
AMBIGU ».

Cause : le contrat de fin (`core/run_contract.verdict_de_fin`) et
`audit_engine._signaler_audit_sterile` ne connaissaient que « éligibles ≥ 1
ET 0 réglé ». Une ligne que le règlement REFUSE à raison (deux candidats,
alias ambigu — il ne devine jamais) était comptée comme une panne de
sources, et le marqueur `settlement_starved_at` repoussait la purge sans
motif.

Fait :
- `score_sources._get_json`, point de passage unique, compte les réponses
  et les échecs du run (exception réseau ou HTTP, JSON illisible, budget
  journalier atteint) — `requetes_du_run()`, remis à zéro au début de
  `audit_engine.run()` ;
- un seul cas est exempté : au moins UNE réponse, ZÉRO échec, et aucune
  ligne tombée en exception. Alors ni alerte Telegram, ni marqueur, ni
  sortie rouge, mais un WARNING « 0 réglé sur N éligible(s) — les sources
  ont répondu (X réponses, 0 échec) : lignes non réglables par nom, pas une
  panne » ;
- `verdict_de_fin` reçoit `settlement_sources_ont_repondu`, False par
  défaut : dans le doute, la règle reste le rouge ;
- l'alerte stérile nomme les vraies sources (MLB statsapi, ESPN, LiveScore,
  365scores, TheSportsDB) — elle accusait encore api-sports, retirée le
  2026-09-03.

MESURÉ le 2026-12-13 sur les logs des 11 audits : 8 ne portent AUCUN
WARNING `score_sources[...]` — avec la nouvelle règle ils sortent sans rouge
ni alerte ; 3 en portent un (TheSportsDB le 24/11 12:30, délai 365scores le
24/11 02:34, recherche web retirée depuis le 13/11 11:32) et seraient restés
rouges. Reste rouge tout audit qui cumule « 0 réglé » et un échec de source
ou une ligne en exception. Or les délais dépassés de 365scores touchent 40
audits sur 253 (16 %, du 13/11 au 13/12 — entrée « Sept revues datées »,
section Sources de cotes) : la fausse alerte n'a pas disparu, elle est
réduite à ce croisement.

NON fait : le match « non réglable par nom » n'est toujours pas réglé — le
WARNING remplace l'alerte, il ne remplace pas la lecture des noms
(`python scripts/ops.py noms`, puis table fixe d'alias).

⚠️ Risque résiduel connu : une source qui répond 200 avec une liste VIDE
compte comme une réponse. Une source muette de cette façon sort verte.
⚠️ Ne pas élargir l'exemption (« peu d'échecs », « une source sur deux ») :
un seul échec, et l'audit est stérile. Le rouge d'origine a été payé —
« 0 settled | 52 skipped » resté vert deux jours, entrée « Un audit stérile
ALERTE ».

Gardiens : `tests/test_audit_1212_reglement.py::TestLAuditSterileDistingueLesSourcesMuettes`,
`tests/test_audit_1212_reglement.py::test_le_contrat_ne_sort_vert_que_sur_preuve`,
`tests/test_audit_1212_reglement.py::test_lalerte_sterile_nomme_les_vraies_sources`.

### La couche d'apprentissage lisait mille lignes de football et croyait lire toute l'époque (2026-12-13)

Symptôme : aucun. Les seuils, plafonds et verdicts du football — APPLIQUÉS
au scan — étaient calculés sur les mille lignes les plus récentes, pas sur
l'époque.

Cause : PostgREST rend 1 000 lignes au plus par réponse ; un `.limit()` plus
grand tronque sans le dire. `learning_layer.compute_and_save` lisait
`ai_learning_ledger` en une requête, sous un commentaire qui disait le
contraire. Même plafond, même silence, dans `scripts/weekly_report.py`
(frontière jouable, bande de cote), `scripts/rank_sports.py` et
`scripts/calibration_report.py`.
Second étage du même défaut, trouvé en corrigeant le premier :
`_dater_par_signal` envoyait tous les identifiants dans un seul `.in_()` —
plafonné lui aussi à 1 000 lignes, et la liste voyage dans l'URL. Une fois
la lecture paginée, environ 500 lignes de football seraient restées NON
datées, donc écartées sans bruit de toute mesure appliquée.

MESURÉ le 2026-12-12 : l'audit lisait 1 000 lignes de football sur 1 494
depuis l'époque.
MESURÉ le 2026-12-13, simulation À BLANC de la lecture paginée (écritures
interceptées) : football 1 533 lignes lues au lieu de 1 000, dont 1 062 en
zone jouable (log « apprentissage sur 1062/1533 lignes ») et 1 017
postérieures au 2026-08-27 ; verdict n=921 au lieu de 736 ;
seuils rendus IDENTIQUES (soccer 1.2, basketball 1.5, hockey 1.5, tennis
1.5, NFL 1.5, autres 2.0) ; `edge_ceiling_soccer` et
`edge_ceiling_basketball` = 6.0, déjà en base ; `sport_ranking` identique.
Rien ne change à l'envoi ce jour-là. Les autres sports sont sous
1 000 lignes.

Fait : `learning_layer.lire_par_pages(requete, pages_max)` — `.range()`,
tri `created_at` décroissant puis `id`, requête NEUVE par page, rend
`(lignes, complète)` ; même procédé que `api/index._ledger_par_pages`.
`compute_and_save` lit toute l'époque ; la borne `_LECTURE_MAX` (5 000,
cinq pages) atteinte se dit en ERROR. Datation par lots de 400
(`_DATATION_LOT`). Rapport du lundi : époque lue par pages
(`LEDGER_PAGES_MAX` = 20) ; `frontiere_jouable` et `bande_cote` reçoivent
`tronque=` et écrivent alors « lecture de l'époque tronquée — AUCUNE
conclusion ». Les deux scripts de classement passent par la même lecture.
Aucune valeur ni règle de calcul n'a changé.

À RELIRE dans le log du premier audit déployé : n du football gagne plus de
20 lignes d'un coup, donc `_mouvement_permis` autorise UNE décision de seuil
football à cet audit-là. La simulation du 13/12 rend le même seuil ; elle
ne vaut que pour ce jour. Et dans le premier rapport du lundi : la frontière
jouable devient décidable (232 / 982 lignes en base pour 200 requises, selon
le compte rendu) et affichera pour la première fois une conclusion.

NON fait : le job hebdo tourne avec la clé anon, qui n'a aucun droit sur
`signals_archive` (`sql/migrate_v10_11_rls_signals_archive.sql`) : les
lignes dont le signal est archivé restent non datées et sortent de la
frontière et de la bande, avec un simple warning — de même désormais pour
`rank_sports` et `calibration_report`. NON MESURÉ en base ; à régler dans
le pool de clés (`scripts/ci_env.py`) ou par décision.

⛔ Jamais un `.limit(n)` au-delà de 1 000 sur PostgREST, ni un `.in_()` de
plus de quelques centaines d'identifiants : paginer (`lire_par_pages`) ou
lotir, et DIRE quand la borne est atteinte.
⚠️ Un constructeur PostgREST réutilisé empile ses bornes : une requête
neuve par page.

Gardiens : `tests/test_audit_1212_apprentissage.py::TestLectureParPages`,
`tests/test_audit_1212_apprentissage.py::TestDatationParLots`,
`tests/test_audit_1212_apprentissage.py::TestRapportHebdoTestsPreEnregistres`.

### ESPN : tout statut « terminé » réglait, abandon et forfait compris, et la prolongation du football passait sous un autre nom (2026-12-13)

Symptôme : aucun relevé en base — aucune ligne fausse n'a été recherchée
(NON MESURÉ). Deux chemins de faux règlement, tous deux par un statut ESPN
que le code ne lisait pas.

Cause 1 — pas de liste blanche. `score_sources._espn_candidat` réglait toute
competition `completed` + `state == "post"`. Or un abandon et un forfait de
tennis portent ces deux drapeaux, avec un vainqueur déclaré.
MESURÉ le 2026-12-12 sur les scoreboards publics (atp/wta, nhl, nba, nfl,
ufc, soccer/all, mlb, plusieurs dates) : `STATUS_RETIRED` 45 matchs,
`STATUS_WALKOVER` 20, tous `completed`/`post`. Ils se réglaient donc, quand
LiveScore refuse déjà « Ret. » et « W.O. ».

Cause 2 — la prolongation du football sous un nom non prévu.
`_espn_apres_prolongation` refusait `_AET` et `_PEN` (2026-09-24) ; la liste
blanche posée pour la cause 1 admet `STATUS_FINAL_OT`, pensé pour les sports
où la prolongation compte. Or c'est `soccer/all` qui le rend.
MESURÉ le 2026-12-13 sur 5 dates : soccer/all = FULL_TIME 1000, FINAL_PEN
22, FINAL_AET 3, FINAL_OT 1, FINAL_2OT 2 ; NBA/NHL/NFL/NCAAF/rugby =
STATUS_FINAL seul ; tennis ATP/WTA = FINAL + RETIRED 44 + WALKOVER 19. Un
1X2 de football se règle à 90 minutes : ces 3 matchs sur 1 028 auraient été
réglés sur le score après prolongation.

Même défaut au dernier étage : TheSportsDB réglait le football sur « AET »
et « PEN ».

Fait :
- `_ESPN_TERMINES` = FINAL, FULL_TIME, FINAL_OT (+ FINAL_AET et FINAL_PEN,
  toujours refusés à part) ; tout autre statut ATTEND ;
- `_espn_apres_prolongation(statut, sport)` refuse aussi, pour
  `sport == "soccer"`, tout statut finissant par « OT » ; `_espn_candidat`
  et `result_from_espn` passent le sport ;
- `_TSDB_APRES_PROLONGATION` (« aet », « pen ») refusé au football, gardé
  pour les autres sports.

Ce que ça change : un abandon ou un forfait de tennis ne se règle plus par
ESPN ; un match de football décidé en prolongation passe à l'étage suivant
(LiveScore lit le score à 90 minutes) ou attend.

NON fait : aucun chemin « abandon / forfait » dans le règlement. La ligne
attend puis expire ; un règlement à la main reste une décision opérateur.

⛔ `completed` + `post` ne suffit pas : un statut ESPN absent de
`_ESPN_TERMINES` ne règle rien. Ajouter un statut = le relever d'abord sur
les scoreboards, par sport.
⚠️ `STATUS_FINAL_OT` reste dans la liste blanche pour les autres sports,
bien qu'aucun n'ait été vu hors football au relevé du 13/12 : c'est
l'argument `sport` qui protège le football. Ne pas le retirer des appels.

Gardiens : `tests/test_audit_1212_reglement.py::TestESPNStatutsTermines`,
`tests/test_apprentissage_derive.py::TestEspnProlongation::test_prolongation_refusee_au_football_quel_que_soit_son_nom`,
`tests/test_apprentissage_derive.py::TestEspnProlongation::test_prolongation_us_non_concernee`,
`tests/test_audit_1212_reglement.py::TestTheSportsDBProlongation`.

### Un score cherché sans la date du match : la série MLB réglée sur un autre jour, la relance du ledger sur une revanche (2026-12-13)

Symptôme : aucun relevé — aucune ligne fausse n'a été recherchée en base
(NON MESURÉ ; le baseball est hors saison). Le même défaut à trois
endroits : un score accepté sur les NOMS seuls, sans vérifier qu'il s'agit
du match du signal.

1. MLB. `score_sources.result_from_mlb` lisait [jour, lendemain, veille] et
   rendait au PREMIER jour qui portait un candidat, sans garder `gameDate`.
   Une série oppose les deux mêmes équipes plusieurs jours de suite : un
   signal réglé en retard prenait le match du lendemain, un match reporté
   se réglait sur la veille. Et quand statsapi connaissait le match sans
   score final, la chaîne continuait : ESPN (fenêtre de 3 jours) ou
   TheSportsDB réglaient sur un autre match de la série.
2. Relance des expirés. Le ledger ne porte pas le coup d'envoi ;
   `relance_expires.relancer` cherchait donc ses lignes SANS date — ESPN
   lisait les derniers jours, TheSportsDB le dernier résultat de l'équipe.
   Une revanche récente, ou le match rejoué après un report, pouvait régler
   un pari vieux de trois mois.
3. Rattrapage manuel. `scripts/backfill_expired_results.py` appliquait un
   score de fichier à l'affiche, sans comparer le jour.

MESURÉ pendant l'audit des 12 et 13/12, en base, lecture seule : 33 lignes
du ledger en `closed`. 26 (du 08-09 au 09-01 : baseball, basket, football)
n'ont aucune date retrouvable ; les 7 autres en ont une.

Fait :
- `result_from_mlb` garde `gameDate` et `gamePk`, lit les trois jours EN
  ENTIER, ne retient que le match au coup d'envoi du signal à 12 h près
  (`_MLB_ECART_MAX_H` ; sans heure : même jour UTC), exige un candidat
  unique. S'il connaît le match sans score réglable (reporté, en cours,
  doubleheader) il rend `{"completed": False}` et `fetch_score` s'ARRÊTE
  pour le baseball ; `match_time` est transmis par `fetch_score`,
  `fetch_match_result` et `settle_signal` ;
- `relance_expires.coups_d_envoi(sb, ids)` relit `match_time` par
  `signal_id` dans `signals` puis `signals_archive` ; sans date retrouvée
  la ligne n'est PAS cherchée, et le log de l'audit porte un compteur
  « sans date ». Les 26 lignes ne seront plus cherchées ; les 7 autres le
  sont sur leur vraie date ;
- le rattrapage manuel exige que la date du fichier soit le jour UTC du
  coup d'envoi ; sinon la ligne est sautée, motif affiché (`autre_date`,
  `sans_date`).

Ce que ça change : un match MLB reporté ou un doubleheader ne se règle plus
du tout, ni par statsapi ni par les étages derrière. La lecture MLB passe à
3 requêtes par date (en cache), sous le budget de 80 par jour.

NON fait, et pourquoi : pas de garde de date sur ESPN ni LiveScore pour les
autres sports. L'heure du tennis est un « pas avant », avec des reports au
lendemain : un contrôle par date n'y est pas sûr sans mesure. Deux risques
restent ouverts — un match d'une autre ligue reporté avec un voisin terminé
dans la fenêtre de 3 jours ; une ligne MLB que statsapi n'apparie pas par
le nom et qui tombe sur ESPN.

⛔ Sans date, on ne cherche pas. Un WIN/LOSS faux est définitif, une ligne
`closed` ne l'est pas.
⚠️ `{"completed": False}` de statsapi n'est pas « introuvable » : c'est
« connu, non réglable », et il arrête la chaîne. Ne pas le traiter comme
`None`.

Gardiens : `tests/test_audit_1212_reglement.py::TestMLBDateDuMatch`,
`tests/test_audit_1212_reglement.py::TestRelanceDatee`,
`tests/test_audit_1212_reglement.py::TestRattrapageManuelDate`.

### Une issue UNKNOWN était écrite comme réglée : la ligne ne repassait plus jamais (2026-12-13)

Symptôme : aucun en base — relevé pendant l'audit des 12 et 13/12 : aucune
ligne UNKNOWN aujourd'hui. Le défaut est ce que la prochaine aurait subi.

Cause : `settlement.settle_signal` écrivait l'issue rendue par
`determine_outcome` telle quelle. UNKNOWN (camp illisible, total de tennis
sans décompte des jeux, ligne en quart, libellé sans nombre) partait donc
en `settled`, signal et ledger. Or `fetch_pending` ne lit que `active` et
la relance que `expired`/`closed` : une issue « je ne sais pas » devenait
TERMINALE, contre ce que ce fichier écrit depuis le 2026-09-17 (« il
restera UNKNOWN puis expirera, au lieu d'être faux »).

Fait : sur UNKNOWN, `settle_signal` rend False sans rien écrire — log
« SETTLE SKIP | … issue indécidable … ligne laissée en l'état ». La ligne
reste `active`, puis `expired`/`closed`, et la relance la reprend, au besoin
avec une autre source.

Même lot — une ligne malade tuait l'audit entier : une exception dans
`audit_one` (un `xbet_odd` NULL divisé dans la ligne de log) sautait la
relance, l'apprentissage, Telegram et le contrat de fin, et la ligne restée
`active` aurait fait tomber chaque audit suivant. Un `try/except` par ligne
la compte `skipped`, avec un WARNING « AUDIT — signal … sauté » ; une ligne
en exception interdit l'exemption « les sources ont répondu » (entrée
« Onze audits rouges »). `xbet_odd` NULL ne lève plus : le signal se règle.
NON MESURÉ : aucun audit tombé de cette façon n'a été recherché dans les
logs.

⛔ UNKNOWN n'est pas une issue. Ne jamais l'écrire dans `signals` ni dans le
ledger : seuls WIN, LOSS et PUSH sont terminaux.

Gardiens : `tests/test_audit_1212_reglement.py::TestUnknownNestPasEcrit`,
`tests/test_audit_1212_reglement.py::TestUneLigneMaladeNeTuePasLAudit`.

### Le favori turc est sous-coté : correction de +0,20 logit sur le « nul remboursé » de la Süper Lig (2026-12-01)

Instruction opérateur : « corrige la Turquie », après l'étude des biais de
clôture du même jour (entrée suivante).

MESURÉ avant de corriger, avec le dévig d'ensemble du MOTEUR
(`math_engine.devig`), matchs décidés, clôture football-data.co.uk :
- Pinnacle 2021-22 → mi-2025-26 : le favori gagne 74,4 % pour 68,7 %
  annoncés ; δ = +0,30 ± 0,07 en logit (z +4,35, n=1 162) ; par saison +0,17,
  +0,23, +0,29, +0,56, +0,34 — 5 sur 5.
- Betfair Exchange 2024-25 → 2026-27 : 77,8 % pour 71,0 %, δ = +0,39 ±
  0,105 (z +3,73, n=564).
- **Ce n'est pas l'effet de deux clubs** : sans Galatasaray ni Fenerbahçe,
  δ = +0,26 ± 0,07 (z +3,73, n=1 074) ; favori à domicile +0,24, à
  l'extérieur +0,29 ; hors des quatre grands +0,28.
- Par tranche de probabilité annoncée : 50-60 % +0,22, 60-70 % +0,27,
  70-80 % +0,42, 80 % et plus +0,54 (erreurs-types 0,11 à 0,24 : la pente
  n'est pas démontrée, un δ constant est retenu).
- **Le biais ne se voit PAS sur les handicaps à ligne non nulle** :
  demi-lignes, δ = +0,09 ± 0,105 chez Pinnacle (n=363), 0,00 ± 0,145 chez
  Betfair (n=191). Le « z +2,45 » du test handicap de l'étude mélangeait la
  ligne 0, qui EST un nul remboursé. Totaux : rien (Plus 2,5, z −0,16).
- Témoins, même calcul : Premier League +0,10 ± 0,065 (Pinnacle) et −0,02
  (Betfair) ; Liga +0,19 ± 0,067 et +0,06. Rien qui tienne sur les deux.

Fait : `core.constants.CORRECTION_FAVORI_LOGIT = {"turkish_super": 0.20}`
(≈ +4 points sur un favori à 69 %), `math_engine.corriger_favori` /
`retirer_correction_favori`, `run_engine._corriger_favori` appelé sur le h2h
du football (DNB) et sur le handicap 0 — clé `source_adapter.league_key`,
exacte : « Turkey Super League » et « Turkiye - Super Lig » seulement, ni la
1. Lig ni la coupe. Chaque correction est loggée (`FAVORI  |`). La dérive
sharp la retire (`learning_layer._prob_marche_favori`) : elle compare deux
prix de marché.
- **0,20 et non 0,30** : un biais trouvé parmi 368 tests est surestimé par
  construction ; 0,20 est sous le plus faible des sous-groupes (+0,24).
- **Montée de 0 à δ entre 50 % et 55 %** : un match à 50,1 / 49,9 n'a pas de
  favori, une marche à 50 % ferait d'un bruit de dévig un pari.

⚠️ La saison en cours ne confirme ni n'infirme : 2026-27 hors
Galatasaray/Fenerbahçe, δ = +0,01 ± 0,25 (n=78). Si le biais a disparu, la
correction envoie des paris à EV nul ou négatif. Revue fixée d'avance :
40 « nul remboursé » de Süper Lig réglés sous correction, ou le 2027-03-31
— z < −1 contre l'annoncé corrigé → proposer de la retirer (vider la table).
⚠️ Effet attendu sur le volume : un favori turc à 1xbet −4 % sous le prix
juste passait à EV −4 % ; il sort maintenant vers +2 %. Chez nous avant
correction : 15 paris Süper Lig envoyés en trois mois, dont 4 de côté.
⛔ Ne pas étendre à une autre ligue par analogie (Liga, Serie A) : il faut
une mesure sur DEUX références et une instruction.
Gardien : `tests/test_correction_favori.py`.

### « Tu te bases uniquement sur les bookmakers ? » : oui — quatre mesures pour savoir quoi améliorer, et un biais de favori en Turquie (2026-12-01)

Question de l'opérateur : « qu'est-ce qu'il faut améliorer ? tu te bases
uniquement sur les bookmakers ou tu fais de vraies recherches statistiques ? »
Réponse : le moteur ne lit que des PRIX (1xbet contre Pinnacle/exchanges,
marge retirée) ; aucune statistique de match, sauf la correction domicile
Euroleague du 11-02. Un modèle maison avait été essayé le 10-29 et prédisait
moins bien que `sharp_prob`. Quatre chantiers demandés (« fais 1 à 4 »).

**1. Le prix de clôture de référence est-il biaisé, ligue par ligue ?**
Source : football-data.co.uk (CSV gratuits, sans clé) — clôture Pinnacle
1X2, total 2,5 et handicap asiatique pour 16 championnats européens, 1X2 seul
pour 16 autres pays (Brésil, Argentine, MLS, Mexique, Japon…). MESURÉ sur
46 622 matchs, saisons 2021-22 → mi-2025-26 (les colonnes Pinnacle s'arrêtent
en janvier 2026), dévig proportionnel ET puissance, z = (observé − attendu) /
écart-type ; contre-épreuve sur la clôture Betfair Exchange 2024-25 →
2026-27 (22 969 matchs, dont la période que Pinnacle ne couvre plus).
368 tests : 1,0 attendu à |z| ≥ 3 par hasard.
- **Dans l'ensemble le prix est juste** : domicile 43,75 % pour 43,67 %
  annoncés (z +0,35). Deux penchants faibles : le Plus 2,5 gagne un peu plus
  qu'annoncé (50,83 % pour 50,17 %, z +2,11, 5 saisons sur 5 ; Betfair
  z +1,86, 3 sur 3) et le domicile au handicap rend −1,28 % par pari au prix
  juste (z −2,01 ; Betfair −1,08 %, z −1,21). Trop petits pour une correction.
- **Premier League et Série A brésilienne : AUCUN biais** (tous |z| < 2 sur
  les deux références). Leurs pertes chez nous ne viennent donc pas d'un prix
  de référence faux en structure : hasard, ou bruit de NOTRE prix d'entrée.
- **Turquie, Süper Lig : le favori gagne bien plus qu'annoncé.** 55,8 % pour
  50,9 % (z +4,03, n=1 549, 5 saisons sur 5 ; z +3,52 en dévig puissance) ; en
  nul remboursé 74,4 % pour 68,3 % (z +4,64). Betfair 2024-27 : 58,8 % pour
  53,2 % (z +3,21, 3 saisons sur 3), nul remboursé 77,8 % pour 70,9 %. Tient
  à la correction de Bonferroni (p ≈ 0,001 sur 368 tests). Chez nous : 15
  paris Süper Lig envoyés, dont 4 côtés, tous sur le favori (3-0-1).
- Pistes plus faibles, NON retenues : Liga, favori en nul remboursé z +3,09
  (5/5) mais +0,74 sur Betfair récent ; Serie A, domicile au handicap
  −6,69 %/pari (z −2,77, 5/5) ; Argentine, extérieur z −2,81.
FAIT le même jour, sur instruction (« corrige la Turquie ») : voir « Le
favori turc est sous-coté » ci-dessous.
L'étude est rejouable depuis le 2026-12-01 au soir :
`scripts/etude_biais_cloture.py` (`telecharger`, `ensemble`, `favori`) — hors
pipeline, lancée à la main, elle redonne δ = +0,301 ± 0,069 pour la Turquie.

**2. Prend-on le prix trop tard ?** MESURÉ, football, matchs depuis le
10-01, recommandés + fantômes `t_minus_2h` : vus à moins de 4 h du match,
133-101, −0,27 u (32 % des lignes) ; vus à 4 h ou plus, 313-184, +51,35 u.
Par tranche (recommandés depuis le 08-27) : 2-4 h 87-59 (+5,84 u, z +0,22),
4-6 h 83-41 (+22,35 u, z +2,04), 6-12 h 149-93, 12-24 h 149-89. Tout le
bénéfice vient des paris vus à 4 h ou plus. NON MESURABLE avec ce qu'on
garde : si un pari vu tard EXISTAIT plus tôt (aucun scan antérieur n'en a la
trace). Fait le même jour pour la NBA (réouverture au-delà de T-6h). PAS
fait : avancer les fenêtres d'achat OddsAPI du football. CHIFFRÉ le même
jour (« chiffre l'achat ») — ne pas le faire :
- **Coût** : un scan de ligue = 3 crédits. Un scan de plus par jour pour les
  16 ligues de football achetées qui ont des matchs (`ops.py ligues soccer
  7`) = 315 crédits/semaine ≈ 1 350/mois, 30 % du pool de 4 500 ; pour le
  seul Big 5, 105/semaine ≈ 450/mois (10 %).
- **Le pool est déjà dépensé** : `meta.oddsapi_demande_<jour>` (engagé /
  refusé) donne 4 389 crédits engagés du 1er au 29/11 (97,5 %) et 2 377 de
  demande refusée au plafond. En semaine la moitié de l'allocation reste
  (mercredi 25/11 : 93 à 120 engagés pour 185 alloués, le fond est borné par
  BACKGROUND_SHARE 0,5) ; elle part en fin de cycle (allocation 344/j le
  28/11).
- **Le football est DÉJÀ acheté tôt** : logs du 25/11, les ligues sont
  payées à 06:10 et 09:10 en scan de fond ; délai médian de première vue
  7 h (Premier League, Liga, Serie A).
- **Le gain possible est petit** : sur 234 paris vus à moins de 4 h
  (10-01 → 11-30), 115 étaient dans un match ou une ligue DÉJÀ scannés plus
  tôt le jour même — l'écart est apparu tard, acheter plus tôt n'y change
  rien. Restent 119 sans trace d'un scan antérieur (ce qui ne prouve pas
  qu'il n'y en a pas eu), dont 44 seulement sur les ligues payantes (24-20,
  −1,50 u) et 75 sur odds-api.io, gratuit. Et voir plus tôt encore ne paie
  pas : 12-24 h rapporte 0,07 u par pari, 6-12 h 0,08, 4-6 h 0,18.

**3. Juger une ligue sur le marché, pas sur le gagné/perdu.** Fait :
`core/marche_ligues.py` + `python scripts/ops.py marche [jours]` — par ligue
(libellés regroupés comme le dashboard), recommandés de la zone jouable,
périmètre vivant : réalisé contre annoncé (z), dérive depuis l'ouverture,
son t, et une lecture « contre » / « à surveiller » aux seuils écrits avant
de lire. Lecture seule, 0 requête externe, rien sur Telegram ni sur le
dashboard (règles opérateur), aucun effet sur l'émission. Première lecture
(100 jours) : aucune ligue « contre » ; Euroleague « à surveiller » (12-17,
z −1,55, dérive −0,29 % — la toute première sortie affichait −1,68 % parce
que la commande ne datait pas les signaux et laissait donc la correction
domicile DANS la dérive ; corrigé le jour même, `signal_created_at` lu) ; Premier League en zone jouable 31-25, z −0,85,
t −1,85 — sous le seuil de surveillance, ses 4 paris de moins de 2 h (1-3)
faisaient le reste. ⚠️ ~0,4 drapeau « contre » sort du hasard à chaque
lecture : un drapeau pèse quand il tient d'une lecture à la suivante.

**4. Se méfier des gros écarts ?** MESURÉ, recommandés depuis le 08-27.
Football : les tranches d'edge de 1,5 à 6 % sont toutes positives (z +0,46
à +1,55) ; à 6 % et plus, 16-17, −2,91 u, 19,3 annoncés (z −1,19, n=33),
dérive −1,87 %. Fantômes `plafond_edge` : basket 1-5, foot 3-1, dérive
moyenne −7,4 % et −6,0 % — le marché part nettement contre ces écarts-là.
Hors football, c'est le BAS de l'échelle qui pèche : edge < 2 %, 9-16,
−8,05 u (z −1,91, n=25). La direction est celle attendue (un très gros écart
est plus souvent un prix de référence faux), mais sur 33 et 10 lignes : RIEN
à changer, le plafond d'edge en fantôme (11-17) mesure déjà exactement cela.

Gardien : `tests/test_marche_ligues.py`.

Un règlement manqué ne retarde pas l'apprentissage : il DÉTRUIT
l'échantillon, parce qu'un signal non réglé finit purgé en `expired`.

### La clôture du tennis était relevée à l'heure AFFICHÉE, jusqu'à 3 h 30 avant le vrai début (2026-10-22)

Symptôme : aucun échec, aucune alerte. Un CLV de tennis mesuré trop tôt sur
environ un match sur cinq.

Cause : l'heure d'un match de tennis chez les fournisseurs de cotes est un
« pas avant » : le match suit le précédent sur le court. Or la capture
s'arrêtait à l'heure affichée (`kickoff >= now` dans
`capture_from_exchange`, `match_time >= now` dans
`fetch_closing_line_candidates`). Le dernier prix enregistré datait donc
d'avant l'heure affichée, et non d'avant le vrai début.

MESURÉ le 2026-10-22 : 27 matchs de tennis (`signals`, 30/09-17/10) contre le
scoreboard ESPN, un jour par requête. Écart médian +15 min, aucun report au
lendemain, mais 5 matchs partis 2 h 20 à 3 h 30 après l'heure affichée
(Sakkari–Kostyuk +155, Li–Osorio +210, Ostapenko–Pegula +140,
Pohankova–Sakkari +205, Sun–Bucsa +165 ; une seconde source annonçait
Sun–Bucsa à +7 h 15 et n'a eu aucune clôture). Pohankova–Sakkari : clôture
relevée à 02:41, match commencé à 06:25. Matchbook sondé le même jour à
10:27 : les matchs en cours portaient leur VRAI début (08:50, 09:11,
09:16…) avec `in-running-flag`, les matchs à venir une estimation à la minute.

Correctif, tennis seul : le coup d'envoi de la capture est l'heure de la
ligne d'exchange appariée (`core/closing_line._kickoff_de_cloture`), retenue
seulement à moins de la fenêtre de jumeau du tennis de l'heure affichée
(`core/match_reel.fenetre_jumeau_min`, 12 h, importée et non recopiée).
Une seconde requête de candidats garde les signaux de tennis actifs jusqu'à
12 h après l'heure affichée, à part de la `limit(100)` des matchs à venir.
Le contrat ne change pas : prix pré-match seulement (Matchbook écarte
déjà les matchs `in-running` et ceux dont le début est passé), et
`now <= kickoff <= horizon`. Une ligne d'exchange sans heure garde l'heure
affichée. La ligne de log `CLOSE HEURE | … — heure exchange HH:MM,
affichée HH:MM` signale chaque recalage.

Ce qui n'est PAS fait : `signals.match_time` reste l'heure affichée (aucune
écriture en base). La purge, le règlement et le dashboard n'ont pas été
touchés : 27 matchs sur 27 étaient réglés. L'appariement Matchbook du tennis
reste `strict_team_match`, sensible à l'ordre des mots (« Wu Yibing » /
« Yibing Wu ») : non mesuré ici. Aucun seuil ne bouge (règle 10).

⚠️ Ne pas étendre `_SPORTS_HEURE_EXCHANGE` à un sport à horaire fixe : un
coup d'envoi de foot passé est un match commencé, quoi que dise la ligne
d'exchange.

Gardiens : `tests/test_closing_line_exchange.py::test_tennis_en_retard_se_cloture_encore_a_lheure_de_lexchange`,
`::test_tennis_exchange_plus_tard_que_la_fenetre_attend`,
`::test_tennis_sans_heure_dexchange_garde_lheure_affichee`,
`::test_tennis_heure_dexchange_hors_fenetre_de_jumeau_ignoree`,
`::test_seul_le_tennis_suit_lheure_de_lexchange`,
`tests/test_closing_line.py::TestCaptureClosingLines::test_le_tennis_passe_lheure_affichee_reste_candidat`.
À relever : les lignes `CLOSE HEURE` et le délai entre clôture et vrai début
(ESPN) sur les matchs de tennis réglés d'ici le 2026-11-16 (revue ATP/WTA 500).

### Le pliage des noms laissait passer le « ı » turc : un match fini restait actif (2026-12-04)

Symptôme : le signal 14091, « Bitlis 1916 Futbol Spor Kulubu vs Kasimpasa
Istanbul » (Turkiye - Turkiye Kupasi, football, marché SOC PS -1.0, sélection
Kasimpasa Istanbul -1.0 @ 1,91 chez 1xbet, émis au scan du 2026-12-03 03:11
UTC, coup d'envoi le 2026-12-03 à 10:00 UTC), encore `active` 25 h après le
coup d'envoi. L'audit du 2026-12-04 à 11:18 UTC (run 47322826724)
journalisait « ALIAS AMBIGU livescore | … | 2 evenements a un seul camp
reconnu (Bitlis 1916 vs Kasımpaşa ; Port FC vs Kashima Antlers) — rien
propose », puis « RETRY LATER … settlement failed, signal left active ».
`ops.py noms` disait la même chose : « AUCUN candidat à deux camps ».

Cause (prouvée) : `core/score_sources._fold` plie par NFKD, retrait des
caractères combinants, puis minuscules. Le « ş » se décompose (s + cédille)
et perd sa cédille ; le « ı » sans point (U+0131) n'a PAS de décomposition
Unicode et survivait. `_fold("Kasımpaşa")` rendait « kasımpasa », que
`strict_team_match` ne rapprochait pas de « kasimpasa istanbul » :
`_apparie("Kasimpasa Istanbul", "Kasımpaşa")` = False, alors que
`_apparie("Kasimpasa Istanbul", "Kasimpasa")` = True. Un seul camp reconnu,
donc rien de réglé. LiveScore publiait bien le match : journée 20261203,
« Turkiye - Turkiye Cup: Qualification », « Bitlis 1916 vs Kasımpaşa »,
statut `FT`, 0-3 (Tr1OR/Tr2OR 0-3). ESPN écrit « Kasimpasa » sans « ı » : le
défaut ne se voit que sur un match que LiveScore est SEUL à lister — ici une
coupe nationale, absente d'ESPN.

MESURÉ le 2026-12-04 :
- trois journées LiveScore football réelles (2026-12-01, 02, 03 : 169 + 163
  + 114 événements, 892 noms de camps) : le « ı » est la SEULE lettre non
  ASCII qui survit au pliage, sur 1 nom (Kasımpaşa). Aucun « ø », « ł »,
  « ß » relevé ;
- rejeu sur la journée LiveScore réelle enregistrée, correctif posé :
  `result_from_livescore` rend 0-3, source `livescore` ;
  `core.settlement.determine_outcome('soccer', 'spreads_away', 'Kasimpasa
  Istanbul -1.0', …, 0, 3)` = WIN.

Correctif : table FIXE `_LETTRES_SANS_DECOMPOSITION = str.maketrans({"ı":
"i"})`, appliquée à la fin de `_fold` (après `.lower()`). Le contrat des
voies de score ne bouge pas : les deux camps, un candidat unique, un match
terminé.

Rien n'a été écrit en base à la main pour le 14091 : il est laissé à
l'audit, qui le règle au premier passage après la mise en production du
correctif — règlement à constater dans le log (« SETTLE livescore »).

Effet sur l'ÉMISSION, dit en clair : `_fold` sert aussi `livescore_connait`
(élargissement du périmètre à LiveScore, décision opérateur du 2026-09-21,
« La porte d'émission était plus stricte que le règlement »). Un match que
LiveScore est seul à lister et dont un camp porte un « ı » y redevient
« connu » à deux camps, donc admissible, comme tout autre match de cet
élargissement. Volume mesuré : 1 nom sur 892 en trois jours.

Ce qui n'a PAS été fait, et pourquoi :
- le 14091 avait été ADMIS au scan par un homonyme : en football
  `run_engine._reglable` se contente d'UN camp sur ESPN (`fixture_connue`,
  `min_sides=1`, sans la règle des restes), et « Kasimpasa Istanbul »
  s'apparie à « Kashima Antlers » (J-League ; ESPN : « Port FC vs Kashima
  Antlers », « JEF United Ichihara-Chiba vs Kashima Antlers »). Compromis
  connu et documenté (un seul camp suffit en football, mesuré le 2026-09-03
  et le 2026-09-15) : NON touché ici. Le règlement, lui, exige toujours les
  deux camps ;
- les autres pliages du dépôt (`core/source_adapter.py`, `core/odds_api.py`,
  `core/match_reel.py`) n'ont pas été modifiés. Ils plient par le même NFKD
  sans table (lu dans le code) ; ce qu'un « ı » y coûte n'a PAS été mesuré ;
- aucune autre lettre ajoutée à la table : seules les lettres VUES sur une
  affiche réelle y entrent.

Le même jour, sans défaut de code : signal 13945, « Greenock Morton FC vs Ayr
United FC » (Scotland - Championship, Under 2.5 @ 1,84, prévu le 2026-12-01 à
19:45 UTC), `closed` sans issue le 2026-12-03 à 09:31 UTC. Le match a été
REPORTÉ : terrain gorgé d'eau, inspection de 14 h 30 (annonce du club
gmfc.net et Greenock Telegraph, « postponed again » — c'était déjà le report
du 24 octobre). Absent d'ESPN `sco.2` le 12-01 (un seul match listé,
Arbroath at Dunfermline) et de LiveScore les 12-01, 02 et 03. Il n'existe
toujours aucun chemin « reporté / abandonné » dans le règlement (voir le
12600 du 2026-11-13 et le 10927 du 2026-10-11, réglés PUSH à la main sur
instruction) : l'issue est une décision opérateur. Décision du 2026-12-04,
sur question : PUSH (remboursé). Écrit à la main à 11:37 UTC par le code de
l'audit (`update_signal_fields` + `log_to_ledger`, pas `settle_signal` : il
n'y a aucun score à injecter) ; la ligne de ledger existante est passée de
`closed` à `PUSH` (promotion de `_ledger_deja_ecrit`), sans seconde ligne.

⛔ N'entre dans `_LETTRES_SANS_DECOMPOSITION` qu'une lettre VUE sur une
affiche réelle, avec le match qui l'a montrée dans le test gardien.
⚠️ « Un seul camp reconnu » chez LiveScore n'est pas toujours un alias ou un
sponsor : comparer d'abord les deux écritures LETTRE À LETTRE (`_fold` des
deux noms).
Gardien : `tests/test_pliage_lettres.py` (`TestPliage`,
`TestContratDeReglement` — deux camps, candidat unique, match terminé —,
`TestPerimetre`, `TestTable`).

### Un pays porte trois noms selon la source : « Czech Republic », « Czechia », « République tchèque » (2026-10-02)

Règle opérateur du 2026-10-02 : « toujours vérifier cet aspect des noms, ainsi
que leur orthographe anglaise et française selon les sources ». Vérification
faite le jour même, sur les journées réelles du 01 au 06/10 (trêve
internationale) : 150 sélections chez ESPN, 157 chez LiveScore, comparées aux
noms relevés en base côté book.

MESURÉ :
- NON appariés par `strict_team_match` : « Czech Republic » (book) / « Czechia »
  (ESPN et LiveScore), « USA » / « United States » (ESPN), « United Arab
  Emirates » / « UAE » (LiveScore), « Kyrgyzstan » / « Kyrgyz Republic »
  (ESPN). Espagne–Tchéquie (03/10), Angleterre–Tchéquie (06/10), EAU–Oman,
  USA–Mexique ne se seraient pas réglés.
- Appariés sans aide : « Turkey » / « Türkiye », « China PR » / « China »,
  « Congo DR » / « DR Congo », « St. » / « Saint », « Bosnia and Herzegovina »
  / « Bosnia-Herzegovina ».
- En français (titres de pages de l'étage web) : 28 noms de pays sur 39
  essayés passent ; 11 refusés (Allemagne, Angleterre, Pays-Bas, Suisse,
  Norvège, Pays de Galles, Écosse, Hongrie, République tchèque, Côte d'Ivoire,
  États-Unis). Aucune source de COTES du pipeline n'écrit en français.
- Tennis : ESPN écrit « Xinran Sun » mais « Bu Yunchaokete » — l'ordre du nom
  n'est pas constant chez une même source. Les trois signaux tennis actifs
  s'apparient ; ESPN date Sun–Bucsa à 07:30 UTC, comme OddsAPI.
- Faux rapprochements sur UN camp : « Australia »/« Austria », « Slovenia »/
  « Slovakia », « Iraq »/« Israel », « England »/« Ireland »… Rejoué sur 129
  matchs de sélections A : AUCUN n'a un autre événement apparié sur les deux
  camps. Le contrat protège, la finesse du nom non.

Correctif : `_ALIAS_PAYS` (`core/score_sources.py`), groupes d'écritures d'un
même pays — nom ENTIER, étage reporté (« U21 », « W »), lue par `_variantes`.
Rejoué avec les noms du book : 129 matchs LiveScore et les 9 affiches ESPN
concernées trouvent chacun UN candidat. Et `python scripts/ops.py noms` :
pour chaque signal actif, combien de candidats à deux camps chez ESPN et
LiveScore, et quels libellés n'en reconnaissent qu'un — lecture seule, hors
budget (`score_sources.diagnostic_noms`, pur).

Ce qui n'a PAS été fait : l'appariement des PRIX (book ↔ sharp) et la garde
des jumeaux comparent toujours par `strict_team_match` seul ; un book qui
écrirait « Czechia » face à un sharp « Czech Republic » perdrait son prix
sharp (signal non émis, jamais faux) — non mesuré, à lire sur les lignes
« SANS SHARP » des scans du 03 et du 06/10.

⛔ Devant tout « introuvable », « non réglable », « sans sharp » ou doublon :
comparer les libellés RÉELS de chaque source avant de conclure à une absence
de couverture (`ops.py noms`).
Gardien : `tests/test_alias_pays.py`.

### `closed` était un score manqué que personne ne comptait ni ne relançait (2026-10-02)

Symptôme : /performance affichait « 100 % résolus ». Le taux de résolution
existe pour montrer le biais de survie ; il ne montrait plus rien.

Cause : `audit_engine.audit_one`, une fois le match vieux de plus
d'`EXPIRE_AFTER_H` et le score introuvable, écrit `closed` quand une clôture
avait été capturée et `expired` sinon. Même fait, deux mots. Or
`perf_view.resolution_rate` rangeait `closed` parmi les « états
intermédiaires » (hors dénominateur) et `core/relance_expires.py` ne lisait
qu'`expired`. Tant que la capture de clôture était rare, presque tout
finissait `expired` ; depuis que l'exchange la sert à chaque tick, les scores
manqués finissent `closed` — comptés nulle part, relancés jamais.

MESURÉ le 2026-10-02 en base : ledger `closed` 41 lignes (août 27, septembre
14, dont 10 recommandées), `expired` 1 ; `signals` `closed` 24 (du 07/08 au
19/09, 5 recommandés), `expired` 0. Sur la fenêtre de trois mois : 976 réglés
sur 1 018 suivis, soit 96 % et non 100 %.

Correctif : `resolution_rate` compte `closed` comme un score manqué (clé
`sans_score` = expirés + clos) ; `relance_expires` reprend les deux états
(`ETATS_SANS_SCORE`) sur `signals` et sur le ledger. Le lot par run ne grossit
PAS : les signaux en prennent la moitié au plus, sous leur propre curseur
(`relance_signaux_cursor`). `db._ledger_deja_ecrit` promouvait déjà une ligne
sans résultat vers un WIN/LOSS : rien à y changer.

Ce qui n'a PAS été fait : aucune ligne `closed` n'a été réglée à la main ; ce
que la relance en récupère reste à mesurer sur les prochains audits.

⚠️ Sans le plafond de moitié et le curseur, les mêmes signaux les plus récents
mangeraient le lot entier à chaque audit et le ledger ne serait plus servi.
⛔ Un état écrit seulement quand le score est introuvable n'est pas
« intermédiaire » : il entre au dénominateur.
Gardiens : `tests/test_relance_expires.py::TestClosedEstReprisCommeExpired`,
`tests/test_mission2_dashboard_quota.py::TestTauxDeResolution`.

### Le club portait un autre NOM chez la source de scores : l'audit stérile nommait le match sans le régler (2026-10-02)

Symptôme : quatre audits en ÉCHEC en 24 h (runs 36849193517, 36907783913,
36937778613, 36990182193), « AUDIT STÉRILE — 0 réglé sur N éligibles ». Le
dernier portait sur deux signaux bet365 : « Dubai United FC vs Hatta SC »
(10636) et « CD Inca vs Municipal Limeno » (10641).

Cause, pour le second : LiveScore AVAIT le match, terminé, sous « Inca Aruba
vs Municipal Limeno » (2-1, `FT`, même ligue, même coup d'envoi). Le club
porte son nom de sponsor chez la source de scores ; `strict_team_match`
refuse « CD Inca » / « Inca Aruba », à raison. La sonde `_journal_alias`
n'a rien proposé : « CD Inca » s'apparie aussi à « China » et « Municipal
Limeno » à « CSD Municipal », donc 5 événements à un seul camp reconnu →
« ALIAS AMBIGU … rien proposé ». Le bon match figurait dans la liste des
trois cités, que personne ne lisait.

MESURÉ le 2026-10-02 (journées LiveScore des 01 et 02/10 relues à la main) :
- « Inca Aruba vs Municipal Limeno » 2-1 `FT` ; rejoué sur cette journée
  réelle avec l'alias, `result_from_livescore` rend 2-1, source `livescore`.
- « Reilac Shiga FC vs Roasso Kumamoto » (1xbet, fantôme, J3) est chez
  LiveScore « MIO Biwako Shiga vs Roasso Kumamoto » — l'ancien nom du club.
  Même mécanisme, pris avant son premier audit.
- « Dubai United FC vs Hatta SC » n'est PAS un problème de nom : la coupe de
  la ligue des Émirats est absente de LiveScore (65 événements le 01/10,
  aucun des Émirats). Sur cette journée la sonde proposait « Dubai United FC
  pourrait être Dominican Republic » : un candidat UNIQUE et FAUX — la raison
  pour laquelle elle ne règle jamais rien. Score lu sur le web : United FC
  3-2 Hatta (FotMob et Flashscore, buts aux 39e, 67e, 82e, 84e, 86e).

Correctif : `_ALIAS_CLUBS` (`core/score_sources.py`), table FIXE lue par
`_variantes` — « CD Inca » ⇔ « Inca Aruba », « Reilac Shiga FC » ⇔ « MIO
Biwako Shiga ». Comme les exonymes, elle AJOUTE une variante au nom servi par
la source ; `strict_team_match` juge comme avant et le règlement exige
toujours les deux camps sur un candidat unique, terminé.

Le signal 10636, qu'aucune source de la chaîne ne porte, a été réglé À LA
MAIN le 2026-10-02 à 12:04 UTC sur instruction de l'opérateur : `settle_signal`
appelé avec le score 3-2 lu sur le web, donc LOSS (Hatta +0.5), une ligne au
ledger — le même code que l'audit, seul le score est injecté.

Ce qui n'a PAS été fait : pourquoi l'émission a admis une coupe que rien ne
règle (le football n'exige qu'UN camp chez ESPN, `_reglable`) n'a pas été
mesuré.

⚠️ L'alias porte sur le nom ENTIER et compte au moins deux mots : un mot nu
(« Inca ») s'apparierait par containment à tout voisin.
⛔ N'entre dans la table qu'un alias VU sur une affiche réelle (ligue,
adversaire, heure) dans les deux écritures — jamais un alias déduit, jamais
un candidat de la sonde promu sans lecture (« Le pont d'alias »).
Gardien : `tests/test_alias_clubs.py`.

### L'Euroleague était payée et jamais réglable : ESPN ne la liste pas (2026-10-01)

Symptôme : à chaque scan qui l'achète, quatre lignes « NON RÉGLABLE | …
(Basketball Euroleague, euroleague_basketball) — ESPN muet sur ce sport
(panne ?), écarté ». Le log disait « panne » ; ce n'en était pas une.

Cause : `score_sources._ESPN_PATHS` donnait `basketball/euroleague` à la
ligue, et `sports_reglables()` la tenait donc pour réglable — la politique
de dépense la payait (3 crédits par achat). Le scoreboard ESPN existe à
cette adresse mais ne liste rien. Et la fenêtre de `scan_windows` ne
couvrait que jeudi et vendredi.

MESURÉ le 2026-10-01 : `basketball/euroleague` → HTTP 200, 0 événement sur
cinq dates, dont le 2026-04-10 (saison passée). Calendrier officiel
2026-27 (`api-live.euroleague.net`) : ouverture le 2026-09-24, 380 matchs
jusqu'au 2027-04-16 ; mardi 89, mercredi 52, jeudi 128, vendredi 111 ;
coups d'envoi de 16 h à 20 h UTC. Deux journées jouées avant la mesure,
achetées le 30/09 à 06:11 et le 01/10 à 09:11 et 13:11 pour un retour nul.
Vérifié aussi, parce que le hockey venait de le montrer : au basket 1xbet
cote une moneyline à DEUX issues, à un centième de Pinnacle (1,26 / 1,27) —
pas de piège du temps réglementaire ici.

Fait : l'API officielle de la ligue règle l'Euroleague
(`score_sources._euroleague_jour`). Elle rend la saison entière en une
requête ; chaque match est remis sous la forme d'un événement ESPN et servi
par `_espn_jour` sous un pseudo-chemin, pour que tout l'étage s'applique
sans copie (deux noms stricts, candidat unique, terminé seulement). Un
match ne règle que si l'API le dit `played` ET que les deux scores sont
posés. Fenêtre de scan étendue du mardi au vendredi. Règle 13 : budget 60
requêtes/jour (1 par run), retrait à la revue du 2026-11-15 si moins de 8
signaux sur 10 sont réglés par cette voie ou si l'API refuse les runners.
Validé en direct : 20 matchs à venir d'OddsAPI sur 20 reconnus réglables,
trois matchs de la journée 1 réglés au bon score (84-86, 78-77, 77-83).
Pas fait : l'Euroleague d'odds-api.io (libellé « International -
Euroleague », sport `basketball`) reste hors périmètre — OddsAPI la sert
déjà avec 1xbet.

⚠️ Les noms : le sponsor change le nom long (« Armani Olimpia Milan » /
« Pallacanestro Olimpia Milano »), le nom court est donc nécessaire ; mais
« Žalgiris » s'apparie à « Paris » (ratio 0,62). `_euroleague_noms_courts`
retire le plus court de deux noms courts qui se ressemblent, dérivé du
calendrier lu — ne pas le remplacer par une liste de clubs.
⚠️ Joignabilité depuis les runners GitHub NON vérifiée (mesure faite depuis
le Codespace) : lire « score_sources[euroleague]: N match(s) lus » au
premier audit.
Gardien : `tests/test_euroleague_scores.py`.

### La purge d'âge expirait un signal que l'audit allait régler (2026-10-01)

Symptôme : un audit en échec « RUN STÉRILE — 2 règlement(s) éligible(s),
AUCUN abouti » (run 36849193517, 10:26 UTC), puis, deux heures plus tard,
l'un des deux signaux disparu de `signals` et posé au ledger en `expired`
— alors que son score était publié.

Cause : `run_engine._purge_old_signals` appliquait DEUX délais à tout
signal actif. Le coup d'envoi (48 h, 96 h quand `settlement_starved_at` est
frais) et, dans la table `purge_rules`, l'âge depuis l'ÉMISSION (« >48h
old », sur `created_at`). Le second gagnait toujours sur un signal émis
tôt, et il ignorait la famine : seule la fenêtre du coup d'envoi était
doublée. Depuis que la zone jouable va jusqu'à T-24 h (2026-09-22), un
signal émis à T-24 h était donc expiré ~24 h après son coup d'envoi, sous
les 36 h de `audit_engine.EXPIRE_AFTER_H` — la purge coupait la fenêtre de
relance de l'audit sans que rien ne le dise. L'archivage, lui, suivait un
troisième filtre.

MESURÉ le 2026-10-01 : signal 10547 (WTA Pékin, Tararudee–Osorio, Over
21.5), émis le 29/09 à 11:21 pour un match annoncé le 30/09 à 02:00 et
joué le 01/10 (ESPN : `STATUS_FINAL`, 6-3 6-3, daté 10:50Z). Reprice de
12:31 : « PURGE | famine de settlement signalée le 2026-10-01T10:27 —
fenêtre portée à 96 h pour ne pas détruire d'échantillon », suivi, deux
lignes plus bas, de « PURGE | 1 signal(s) actifs retirés — >48h old ».
`score_sources.result_from_espn` rejoué à la main sur ce signal le règle
(0-1, décompte 6-12).

Fait : `run_engine._perime` — UNE horloge par signal. Coup d'envoi lisible
→ 48 h / 96 h après lui ; sinon 48 h après l'émission. La purge lit les
actifs émis depuis plus de 48 h, trie en Python, archive et supprime
exactement les mêmes lignes (`in_("id", …)`, toujours scopé
`status='active'`). La règle `created_at` est sortie de `purge_rules`, et
un log dit combien de signaux anciens sont GARDÉS.
Pas fait : la ligne 10547 n'a pas été réécrite à la main — `expired`
n'est pas terminal, `core/relance_expires.py` la règle.
Second défaut, vu en vérifiant ce dernier point : l'audit de rattrapage
(run 36867889783) a bien trouvé le score — « SETTLE espn | … | 0-1 |
décompte 6-12 » — puis rendu « 1 marché indécidable ». `relance_expires
._issue` ne transmettait pas le décompte des JEUX à `determine_outcome`,
que `settle_signal` transmet : un total de tennis expiré restait expiré à
chaque audit, pour toujours. Corrigé (le décompte suit le score).

⚠️ Ne pas remettre de règle de purge sur `created_at` seul « pour le
ménage » : un signal daté appartient à l'audit jusqu'à son terme.
Gardien : `tests/test_purge_horloge.py` (le cas 10547, la famine, et
`TestLaRegleDAgeNEstPasRevenue`) ; `tests/test_relance_expires.py
::test_un_total_de_tennis_se_regle_sur_le_decompte_des_jeux`.

### Le CLV oracle était retiré, son PRIX nourrissait encore la dérive (2026-09-29)

Symptôme : aucun à l'écran. Défaut attrapé en analysant le ledger pour la
question « que peut apporter l'IA ». Une requête de dérive sharp sur
`closing_pinnacle_price` ramenait trois sources : `exchange`, `oddsapi`… et
`oracle`.

Cause : la migration v10_15 (2026-09-10) a mis à NULL le CLV des lignes
`closing_source = 'oracle'`, c'est-à-dire les clôtures DEMANDÉES à l'ancien LLM
(`core/oracle.py`, supprimé le 2026-09-02). Elle a laissé le prix sur la ligne,
exprès (« tout est recalculable »). Dix-sept jours plus tard, la couche
d'apprentissage a cessé de décider sur le CLV pour décider sur la DÉRIVE sharp
(`_derive_stats`, 2026-09-27). Cette dérive se calcule sur le PRIX, sans
regarder la source. Le correctif du 10/09 protégeait la colonne qu'on lisait
alors, pas celle qu'on a lue ensuite.

Mesure : 49 lignes du ledger (02→30/08) et 20 signaux (01→25/08) portaient un
prix de clôture inventé. **Aucun** n'entrait dans les mesures APPLIQUÉES, puisque
datés par signal ils sont tous antérieurs à `CALIBRATION_EPOCH`. Le défaut était
donc latent. Il serait devenu actif au premier recul de l'époque, et il faussait
déjà toute analyse lisant le prix sans filtrer la source.

Correctif : `_derive_stats` écarte `closing_source = 'oracle'` et
`_LEDGER_SELECT` lit la source. `sql/migrate_v10_18_cloture_oracle.sql` archive
les prix dans `meta.closing_oracle_archive_v10_18`, puis met à NULL
`closing_pinnacle_price` et `closing_captured_at`. La provenance `oracle` reste
sur la ligne ; `ai_learning_ledger_archive` n'est pas touchée.

Règle : **une donnée neutralisée l'est dans TOUTES ses colonnes dérivables**,
pas seulement dans celle que le code lit ce jour-là. Le lecteur suivant ne
connaît pas l'histoire (règle 14 : sans prix postérieur OBSERVÉ, rien).

Gardiens : `tests/test_apprentissage_derive.py::TestDerive::test_ignore_une_cloture_oracle`
et `::test_la_source_de_cloture_est_lue`, `tests/test_migration_cloture_oracle.py`
(archive avant effacement, aucune suppression, provenance gardée, plus aucun
écrivain de la source `oracle`).

### Le maximum sélectionné n'est pas une preuve (2026-09-21)

Symptôme : aucun — c'est une erreur d'ANALYSE, attrapée avant d'atteindre le
code. Elle est consignée parce qu'elle s'est produite deux fois dans la même
session, sur deux sujets différents, et qu'elle est la plus facile à refaire.

**Premier cas — trois métriques qui n'en font qu'une.** Mesuré en zone jouable
post-A6 : `spreads_home` +3,13 u et `spreads_away` −6,44 u, avec un CLV réel
(+3,64 contre −0,97) et une calibration (+6,3 contre −23,8 points) qui
concordaient. Conclusion tirée : segmenter le seuil par CÔTÉ. Le test de
réplication en zone FANTÔME — même moteur, même période, données non utilisées
pour la mesure — inverse TOUT : `spreads_home` −11,03 u (perdant démontré),
`spreads_away` +2,67 u, CLV +5,52 (5/5 captures positives), calibration en
miroir exact (−22,9 contre +6,8). Idem sur les totals.

Cause : P&L, CLV et calibration calculés sur les **mêmes 17 lignes** ne sont pas
trois preuves indépendantes — ils sont corrélés par construction. Si les paris
ont perdu, le taux réalisé est bas ET le prix a bougé contre nous ET la
probabilité annoncée paraît surconfiante. Un seul échantillon vu sous trois
angles avait été présenté comme trois tests.

**Second cas — la frontière jouable.** Par bande de délai avant le coup
d'envoi (soccer, post-A6, datation par signal) : 0-30 min −5,7 % d'EV/pari,
30-60 min −21,6 %, 60-120 min **+19,8 %**, 2-4 h +11,4 %, 4-8 h +6,1 %,
8-24 h +18,3 %. Agrégé à la coupure 60 min : ≥60 = 85-45 (+15,16 u), <60 =
49-46 (−13,29 u), écart 13,8 points, z = 2,08. La bande 60-120 min — la
MEILLEURE mesurée — est jetée par `_PLAYABLE_MIN_MINUTES = 120`.

Cause de l'erreur : six bandes regardées, puis la coupure qui ressortait le
mieux choisie comme si elle avait été postulée. Le scan de TOUTES les coupures
de 20 à 300 min montre que z > 1,96 n'apparaît qu'à 40, 60 et 290 (290 = bruit,
53 lignes du côté haut) ; avec 29 coupures testées, Bonferroni exige z ≈ 2,99 et
le maximum est 2,08. La DIRECTION est robuste (z positif aux 29 coupures, de
+1,0 à +2,1), le POINT de coupure ne l'est pas. Et la coupure actuelle n'est pas
mieux justifiée : z = 1,54 à 120 min. Rien n'a bougé.

À retenir, et c'est la règle : **avant de croire une asymétrie, la répliquer sur
des données qui n'ont pas servi à la trouver ; et avant de croire un seuil, se
demander combien de seuils ont été essayés.** Trois vues du même échantillon ne
valent pas trois tests. Un z de 2,0 choisi parmi 29 vaut un z de 1,0 postulé.

Mesure de fond qui recadre tout : le facteur limitant de ce dépôt est la
PUISSANCE STATISTIQUE, pas la stratégie. Trancher la frontière demande ~200
lignes par groupe (80 % de puissance) ; on en a 95 et 130. Les verdicts par
sport demandent 30, seul le soccer les atteint. Le MMA pèse n=2 sur tout le
ledger. À 9,0 lignes réglées par jour, la bonne question n'est jamais « quelle
idée » mais « combien de temps avant de pouvoir trancher ».

**Troisième cas, révélé par le premier run réel de l'instrument lui-même.** La
pré-enregistration fixait la coupure (60 min), la taille requise (200 par
groupe) et la date (2026-10-19) — mais **pas la POPULATION**. Lancée en
production, la section a rendu **z = +1,31** là où la mesure à la main donnait
2,08 : la première portait sur « tous sports, datation par règlement », la
seconde sur « soccer, datation par signal ». Une pré-enregistration qui laisse
la population ouverte n'en est pas une — elle garde la liberté de choisir la
tranche qui arrange, le jour de la décision. C'est le même chemin bifurquant,
déplacé d'un cran, et il a fallu que l'instrument tourne pour qu'il se voie.

Correctif : la population est pré-enregistrée elle aussi (`FRONTIERE_SPORT` =
soccer, seul sport à masse statistique ; zone ≤ `_PLAYABLE_MAX_MINUTES` ;
datation par SIGNAL via `_dater_par_signal`, `created_at` du ledger étant la
date de RÈGLEMENT). Gardiens : un autre sport n'entre pas, la borne haute
s'applique, une ligne réglée après l'époque mais ÉMISE avant est écartée, et
`main()` doit dater par signal avant de mesurer.

Correctif principal : rien n'a été appliqué, et c'est le correctif. À la place,
une expérience PRÉ-ENREGISTRÉE — coupure (60 min), taille requise (200 par groupe)
et date de décision (2026-10-19) fixées à l'avance dans
`core/learning_layer.py`, à côté de la constante qu'elles testent. Le rapport
hebdo rend l'avancement et REFUSE de conclure sous la taille requise. Les
données arrivent gratuitement : les signaux sous 120 min sont déjà émis, réglés
et enregistrés en fantôme. Gardiens : `tests/test_frontiere_jouable.py`, dont
`test_les_chiffres_reels_du_21_09_ne_concluent_rien` rejoue z = 2,08 et exige
« AUCUNE conclusion ».

### 60 % n'est pas un plafond, c'est la calibration (2026-09-27)

Symptôme : l'opérateur voit la réussite « stagner vers 60 % » et demande comment
atteindre 70 %. Aucune panne : c'est une question de LECTURE du chiffre.

Mesure (post-A6, datation par signal, zone jouable, hors shadow, 171 décisifs) :
**60,2 %** réalisé [53 ; 67] pour une `sharp_prob` annoncée de **59,6 %**. Le
moteur tient ce qu'il annonce. Le taux de réussite se règle par la COTE : 75 %
sous 1,50, 52 % à 1,75-2,0, 48 % au-dessus de 2,0. Viser 70 % reviendrait à
jouer des cotes vers 1,45, dont le point mort est déjà à 69 % hors taxe, sans
rien gagner. Le chiffre qui compte est l'écart entre le réalisé et l'annoncé,
puis au point mort : +4,4 % d'EV hors taxe (+7,58 u), et un point mort taxé
d'environ 62 % à la cote moyenne de 1,77.

Découpés par marché, par edge et par sport, les segments « gagnants »
s'INVERSENT sur les fantômes (même moteur, données non utilisées pour les
trouver) : totals_over +27,5 % → −8,5 %, totals_under −13 % → +19,6 %, edge
0-2 +13,6 % → −32 %. Une seule bande tient des deux côtés : cote 1,50-1,75,
zone 37-13 (annoncé 62,6 %, EV +22 %) et fantômes 21-9 (EV +15,5 %). Mais
elle a été lue parmi cinq bandes après coup (voir l'entrée précédente).

Correctif : rien n'a été appliqué à l'émission (règles 10 et 11). À la place,
une hypothèse PRÉ-ENREGISTRÉE dans `core/learning_layer.py` (bloc
`BANDE_COTE_*`). Les bornes sont celles qui ont été vues. La population est
fixée : tous sports, zone jouable, non-shadow, signaux émis dès le 2026-09-28
SEULEMENT, puisque les données de la découverte ne peuvent pas la confirmer. La
mesure se fait contre la `sharp_prob` annoncée et jamais contre une autre bande,
parce que le taux dépend de la cote. Il faut n = 200 (80 % de puissance pour
+10 points). L'échéance est le 2027-01-31, au débit de 1,6 ligne par jour dans
la bande. `scripts/weekly_report.bande_cote` rend l'avancement et refuse de
conclure sous n. Rejouées sans le filtre de date, les lignes de la découverte
donnent z = +1,67 sur n = 50 : aucune conclusion.

Piège évité au passage : le premier jet du titre de section ouvrait un `*`
Markdown sans le fermer. Telegram aurait refusé le rapport ENTIER, comme avec
SUSPECT\_DATA le 2026-09-14. Un gardien vérifie désormais la parité des `*` et
des `_`.

**Décision opérateur, le même jour** : « ne pas attendre 200 paris, proposer ces
signaux, je déciderai de les jouer ». Dans la zone, la bande était DÉJÀ
recommandée : 32 signaux sur 101 depuis le 13/09. Ce qui s'ajoute, ce sont ses
signaux sous T-2h, jusque-là fantômes (13 sur 64 sur la même période).
`run_engine.BANDE_COTE_PROPOSEE` les rend recommandés. Ils sont envoyés sur
Telegram, affichés au dashboard, et réglés en priorité avec le recours web.
Chaque pari de la bande porte « 🎯 tranche 1,50-1,75 » sur Telegram et 🎯 au
dashboard. Rien n'est remplacé : le reste des fantômes sous T-2h, SHADOW_SPORTS
et la borne T-24h ne bougent pas. Les seuils appris (`playable_rows`) et la
mesure pré-enregistrée (zone seule) NE comptent PAS ces paris sous T-2h : leur
population ne change pas en cours de route. En revanche, `is_shadow` passe à
false et /performance les compte désormais parmi les recommandés, ce qui est
exact puisqu'ils sont proposés. Pour les isoler dans une mesure, il suffit de
les dériver : cote dans la bande, `time_to_match_minutes` < 120 et non-shadow.
Aucune colonne n'a été ajoutée (règle 6). Définition unique de la bande :
`core.learning_layer.dans_bande_cote`. Retrait : `BANDE_COTE_PROPOSEE = False`,
sur instruction opérateur.

À retenir : **un taux de réussite se lit contre la probabilité annoncée, jamais
contre un objectif fixe** ; pour « faire mieux », il faut battre l'annonce du
marché, et le taux brut suit la cote qu'on choisit. Gardiens :
`tests/test_bande_cote.py`.

### L'apprentissage jugeait l'edge par lui-même, sur la moitié des preuves (2026-09-27)

Symptôme : aucun visible. La question de l'opérateur (« rendre le ledger plus
intelligent pour octobre ») a fait relire ce que la couche apprend. Trois défauts
sont apparus. Ils la faisaient apprendre PEU, apprendre sur un critère CIRCULAIRE,
ou apprendre sur des étiquettes FAUSSES.

**Moitié des preuves.** `compute_and_save` lisait les 120 dernières lignes par
sport, fantômes compris. Le football était jugé sur 65 paris réglés en zone
(`learning_summary` du 27/09), alors que 130 existaient depuis A6. Correctif :
lecture de toute l'époque (`.gte("created_at", CALIBRATION_EPOCH)`), avec
`_LECTURE_MAX` = 5 000 comme simple garde-fou. L'essai à blanc sur la base du
27/09 juge le football sur 130 paris (IC [55 ; 72] contre [48 ; 71]).

**Critère circulaire.** `clv_pct_real` = cote prise / clôture sharp − 1, donc
≈ l'edge d'ENTRÉE tant que le sharp ne bouge pas. Mesuré sur 301 lignes le 24/09 :
CLV +2,63 % pour un edge d'entrée de +2,73 %, et une dérive du sharp de −0,10 %
(106 hausses, 105 baisses). Tout signal émis a un edge positif, donc « CLV >
+1 % » était vrai par construction : la « descente accélérée, le marché
confirme » jugeait l'edge par lui-même. Correctif : les DÉCISIONS de seuil lisent
`_derive_stats`, soit (1 / sharp_prob) / clôture − 1, dans la même unité et la
même forme. Seule la part que l'edge d'entrée ne contient pas y entre. Le CLV
reste AFFICHÉ (verdicts, rapport hebdo). Premier effet mesuré à blanc : les
handicaps football montrent une dérive de −1,88 % sur 47 lignes, le marché
s'éloigne de nos sélections, et le seuil passe de 1,0 à 1,4. Ce n'est pas un
changement d'émission (plancher `EV_EDGE_FLOOR` 1,5) : c'est le premier
signal réel que ce critère ait jamais porté.

**Étiquettes fausses** (audit du 24/09, restées ouvertes) :
- ESPN réglait `STATUS_FINAL_AET` / `STATUS_FINAL_PEN` sur le score après
  prolongation. `_espn_apres_prolongation` les refuse, et l'étage suivant
  (LiveScore, score à 90 min) prend la main. `STATUS_FINAL_OT` des sports US
  n'est pas touché : la prolongation y compte pour le pari.
- Les totals et handicaps se lisaient sur le PREMIER nombre du libellé :
  « FC Iberia 1999 +0.5 » était réglé sur 1999, donc WIN quel que soit le score.
  `settlement._ligne_du_libelle` lit le DERNIER nombre, avec la regex de la
  capture de clôture (règle 6). Les 365 libellés de lignes en base finissent
  tous par leur nombre. Les 2 lignes d'août touchées (signal 9790, FC Iberia
  1999, WIN ; Amed Sportif U19 +0.5, WIN) ne sont PAS réécrites ici : corriger
  un résultat est une décision séparée (règle 9).

À retenir : **un critère d'apprentissage qui contient déjà la quantité qu'il
prétend confirmer ne confirme rien** ; avant d'ajouter de l'« intelligence »,
vérifier que la couche voit toutes ses preuves et que ses étiquettes sont
justes. Mesure de fond du même jour : sur 326 paris post-A6, le réalisé égale
l'annoncé (187 pour 194,9 attendus, z −0,91) et la pente rendement/edge n'est
pas significative (z +1,16). Il n'existe pas encore de motif fin à apprendre.
Gardiens : `tests/test_apprentissage_derive.py`.

### 36 % des lignes réglées ne portaient aucun CLV, sans qu'on sache pourquoi (2026-09-21)

Symptôme : couverture du `clv_pct_real` à 105/135 en zone jouable (77,8 %) et
73/142 en fantôme (51,4 %) sur les lignes réglées post-A6.

Pourquoi ça coûte plus qu'il n'y paraît : le CLV converge ~3× plus vite que le
résultat (`_CLV_MIN_SAMPLES = 15` contre `_MIN_SAMPLES = 20`) et c'est un
critère de PREMIER rang dans `_decide_threshold`. Une capture perdue coûte donc
davantage qu'une ligne de résultat perdue — et la puissance statistique est le
facteur limitant du dépôt.

Cause de l'aveuglement : `core/closing_line.py` énumérait DÉJÀ quatre causes
possibles dans ses logs (ligne absente de l'échelle, match sans cote exchange,
émission née après la dernière passe, settlement en famine) et **n'en attribuait
aucune**. Impossible de savoir laquelle corriger, donc impossible de corriger.

Correctif : on COMPTE les sept points de non-capture (`CAUSES_NON_CAPTURE`), on
persiste par jour dans `meta` (`closing_causes_YYYYMMDD`, patron de
`source_adapter._SCORECARD_KEY`), et le rapport hebdo nomme la cause DOMINANTE
avec sa part. La correction de la cause viendra APRÈS la mesure, jamais avant.
Instrumentation pure : aucune capture modifiée, compteur hors du contrat de fin,
une panne d'écriture ne lève jamais, un run sans refus ne coûte aucune requête.
Sémantique de VIDANGE (remise à zéro après écriture) parce que `run()` a
plusieurs sorties et que le chemin « zéro match » peut suivre une capture.
Gardiens : `tests/test_closing_causes.py` — toute cause notée est déclarée ET
toute cause déclarée est notée, chaque cause a un libellé français, chaque
sortie de `run()` vidange.

### Les totals et handicaps passaient le coup d'envoi sans prix de clôture (2026-09-08)

Symptôme : run closing line 34269384757 (19:30 UTC) — « 6 signal(s) actifs
(tous marchés) passés kickoff sans clôture », contre 1-2 les jours d'avant.
Les six étaient des totals/spreads du Tier 2 (Dortmund Under 3.5, PS +1.5…),
la part la plus volumineuse des émissions du jour.

Cause : `core/closing_line.capture_from_exchange` ne traitait que le h2h,
au motif (docstring, 2026-08-26) que « le payload d'exchange ne porte pas la
ligne pariée ». C'était vrai alors ; depuis le 2026-08-27 Matchbook, et
depuis ce jour Smarkets, rendent l'échelle ENTIÈRE (`totals.ladder`,
`spreads.ladder`, un barreau par point). `audit_engine` filtrait de surcroît
les candidats de clôture sur `market_key == "h2h"`.

Fait : `_exchange_line_close` retrouve le barreau EXACT de la ligne pariée
(`_selection_point` sur le libellé, LINE_TOLERANCE, `point` pour
spreads_home / `away_point` pour spreads_away — la ligne a déjà été
retournée par `lookup_exchange` quand l'exchange nomme le match à l'envers)
et prend le prix milieu du côté parié ; ligne absente → LINEMOVE, pas de
CLV, jamais un barreau voisin (A6). Les candidats de clôture incluent
totals_* et spreads_*. L'avertissement de stock nomme désormais les vraies
causes (LINEMOVE, CLOSE SKIP) au lieu de « sans voie de capture ».

Mesure attendue : le stock « passés kickoff sans clôture » redescend vers
1-2 sur les runs closing line du 09/09 ; `closing_source='exchange'` sur des
lignes totals/spreads dans `signals`.

Gardiens : `tests/test_closing_line_exchange.py::test_totals_et_spreads_se_cloturent_sur_le_barreau_exact`,
`::test_une_ligne_absente_de_lechelle_ne_donne_pas_de_clv`,
`::test_un_exchange_sans_echelle_ne_cloture_que_le_h2h`.

### Settlement : le score vient d'un CHAMP, plus d'un LLM (2026-08-26)

LE SCORE VIENT D'UN CHAMP, PLUS D'UN LLM (2026-08-26).
`core/settlement.result_from_api_sports` interroge `core/api_sports.fetch_results`
(`/fixtures?date=`) AVANT toute recherche web : déterministe, gratuit, UNE
requête par journée quel que soit le nombre de matchs (cache de run). La
recherche web (Groq `compound-mini` + Tavily) reste en DERNIER RECOURS.
Pourquoi : mesuré le 2026-08-26, le taux de résolution réelle du ledger est
tombé de 65 % (23 août) à 11 % (24-26) parce que les DEUX quotas gratuits ont
lâché ensemble — Tavily au plafond de plan (HTTP 432) et Groq en limite par
minute. Un audit a rendu « 0 settled | 52 skipped », EN VERT. Or la réponse
qui porte les scores était DÉJÀ téléchargée à chaque scan par `fetch_sport`,
qui jette les matchs commencés (`if when < now: continue`).
MESURÉ EN RÉEL le 2026-08-26 contre l'API : 1 requête = 201 fixtures dont
197 terminées avec leur score. Rejoué sur les 17 matchs que l'audit venait
d'échouer à régler : **11 appariés (65 %), 1 refusé pour ambiguïté, 5 non
trouvés** — et c'est un PLANCHER, le test n'interrogeait que 2 journées là
où le code en interroge 3 autour du coup d'envoi. À comparer aux 11 % que
la recherche web obtenait.
⚠️ Appariement par `strict_team_match` sur les DEUX équipes, candidat UNIQUE
exigé : deux prétendants → REFUS. Régler le mauvais match écrirait un
WIN/LOSS faux et DÉFINITIF dans le ledger. On cherche aussi la veille et le
lendemain UTC (un coup d'envoi à 23h30 bascule de journée).
⚠️ Les clés `API_*` doivent être dans le pool `settlement` de `ci_env.py`,
sinon le chemin est INERTE sans erreur. Gardien :
`tests/test_ci_env.py::test_le_settlement_porte_les_cles_de_resultats`.
⚠️ RÉSERVE DE BUDGET TENUE EN NÉGATIF (`SCAN_BUDGET = DAILY_BUDGET −
RESULTS_RESERVE`, 64/16 sur 80). Au premier essai, l'audit s'est heurté à
« budget journalier atteint (80/80) » : les scans avaient tout consommé.
Les SCANS sont donc amputés, jamais la réserve — un scan de plus vaut
moins qu'un résultat de moins. Le total reste sous 80 : le plan fait 100
mais le compte a déjà été SUSPENDU pour dépassement le 2026-08-20, on ne
mange pas la marge. Un 429 pendant un scan cale le compteur à SCAN_BUDGET
et non au plafond, sinon il emporterait la réserve.

### Un audit stérile ALERTE (2026-08-26)

« 0 settled » sortait en `log.info`,
run vert, aucune alerte : la régression du 24 août a vécu deux jours sans
être vue. `_signaler_audit_sterile` envoie un Telegram ET pose
`meta.settlement_starved_at` ; tant que ce marqueur est frais (< 24 h),
`_purge_old_signals` porte sa fenêtre de 48 h à 96 h. Sans ce filet, une
panne de recherche ne retarde pas l'apprentissage, elle DÉTRUIT
l'échantillon : un signal purgé part en `expired`, ligne que
`learning_layer._clv_stats` exclut. Borné à 96 h — au-delà le score n'est
plus retrouvable et laisser gonfler la table créerait une seconde panne pour
en éviter une première. Gardien : `tests/test_settlement_deterministe.py`.

### `expired` n'est plus un état terminal (2026-08-27)

Une ligne passait en `expired` le plus souvent parce qu'on n'avait pas **PU**
chercher — Tavily au plafond de plan, Groq en limite par minute, api-sports
qui ferme l'historique au plan gratuit (« Free plans do not have access to
this date »). Or `fetch_pending` ne sélectionne que `status='active'` : la
ligne ne repassait donc **plus jamais** devant un moteur de recherche. Le
commentaire d'`audit_one` le disait déjà : « a transient rate limit
permanently cost those signals their real WIN/LOSS ».
MESURÉ le 2026-08-27 : **255 lignes** dans cet état (199 au ledger dont le
signal était purgé, 56 signaux), soit **57 % du portefeuille** absent de
/performance — biais de survie pur, puisque `learning_layer._clv_stats`
exclut les expirés. Après recherche manuelle de 137 affiches sur 175, la
résolution est passée de 43 % à 90 % (138 → 351 paris réglés) et le taux de
réussite s'est stabilisé à 59,4 % — il affichait 63,9 % après la première
vague, écart dû aux affiches les plus faciles à trouver, pas au portefeuille.
Outils : `scripts/backfill_expired_results.py` (réparation one-shot depuis
`reports/backfill_scores_2026-08.json`) et surtout `core/relance_expires.py`,
appelé à la fin de CHAQUE audit, qui reprend un lot de lignes expirées et
refait la recherche web.
⚠️ TROIS GARDES À NE PAS DÉFAIRE. (1) La relance passe **après** le settlement
frais : la réserve IA est tenue en négatif depuis le 2026-08-02, un signal du
jour vaut plus qu'un match d'il y a deux semaines. (2) **Curseur tournant**
(`meta.relance_expires_cursor`) : sans lui, 12 lignes/run repasseraient
éternellement sur les 12 mêmes introuvables pendant que les autres ne
seraient jamais retentées. (3) Elle ne **devine** rien : score introuvable ou
marché indécidable → la ligne RESTE expirée et repassera. Un WIN/LOSS faux au
ledger est DÉFINITIF, l'attente ne l'est pas.
⛔ NE PAS SUPPRIMER les lignes expirées résiduelles pour « nettoyer »
/performance : c'est la seule action qui rendrait leur résultat introuvable
pour toujours, et elle fabriquerait exactement le biais de survie qu'on vient
de retirer (règle dure n°9). Elles se résorbent d'elles-mêmes à chaque audit.
Gardien : `tests/test_relance_expires.py`.

### Un plafond appris sur l'ANCIEN moteur était réappliqué au nouveau (2026-08-27)

A6 avait tranché le matin même : « `_EDGE_CEILINGS` : rien à poser », et
« vérifié en base : `meta` ne porte aucune clé de plafond ». Le soir, l'audit
de 19:26 a reposé `edge_ceiling_soccer = 6.0` (écrit à 19:28). Rien dans le
code ne l'en empêchait : `compute_and_save` apprend sur les 120 dernières
lignes du ledger, toutes ANTÉRIEURES à la correction du prix et du pari. Le
constat « soccer au-dessus de 6 % perd » date du 2026-08-02 et d'une unité
que la refonte EV du 2026-08-22 a changée.
Il ne coupait rien ce jour-là — zéro refus `PLAFOND` sur 5 runs, faute de
candidats — mais il aurait mordu dès le retour du flux sharp : une panne
posée d'avance, invisible tant que la source d'amont était éteinte.
Ce que dit la règle 10 est appliqué DANS le code, pas seulement dans la
doc : `CALIBRATION_EPOCH` (défaut 2026-08-27) + `post_correction_rows()`.
Seules les deux sorties que le moteur fait RESPECTER (`edge_ceiling_*` et
`odds_ceiling_*`, lues par `run_engine._EDGE_CEILINGS`/`_ODDS_CEILINGS`) y
sont soumises ; tout le reste de la couche continue de lire le ledger entier,
puisqu'il est loggé et non appliqué.
⚠️ DEUX MOITIÉS, ET LA SECONDE EST CELLE QU'ON OUBLIE : gater les écritures
FUTURES ne retire pas la clé DÉJÀ posée, et cette couche ne fait que des
upserts — le 6,0 serait resté appliqué pour toujours. `_drop_stale_ceiling`
la retire, et ne fait aucun appel quand rien n'est posé (le cas nominal).
⚠️ `post_correction_rows` ÉCARTE une ligne sans date, là où `playable_rows`
CONSERVE l'inconnu. Les deux contrats sont inverses et c'est voulu : l'une
filtre ce qu'on OBSERVE (jeter l'inconnu viderait l'historique), l'autre ce
qu'on IMPOSE au moteur (garder l'inconnu ferait passer l'ancien moteur pour
une preuve).
La borne se lève d'elle-même quand le moteur corrigé aura produit assez de
réglés. Elle ne modifie aucun seuil : elle interdit d'en fabriquer un sur une
mesure périmée.
Gardien : `tests/test_learning_layer.py::TestEdgeCeiling` — les quatre tests
d'époque, dont `test_un_plafond_perime_est_RETIRE_pas_seulement_plus_reecrit`.

### Le même piège côté PLANCHERS : « loggé, jamais appliqué » était faux (2026-08-28)

L'incident du plafond (ci-dessus) s'est rejoué le lendemain, côté seuils —
et il avait survécu à la correction précisément à cause d'un commentaire
faux. f30b317 disait : « les deux plafonds sont les seules sorties de cette
couche que le moteur fait respecter ; le reste est loggé ». CLAUDE.md
répétait « seuils … loggés, jamais appliqués ». Or `run_engine` passe
`threshold_<sport>`/`threshold_seg_*` à `_segment_min_edge`, qui en fait le
`min_edge` de CHAQUE scan. Résultat : `threshold_soccer = 5.6` (appris le
2026-08-24 sur les edges de l'ANCIEN moteur, avant la correction du prix et
du pari) gatait l'émission du moteur corrigé, pendant que le plancher
committé (SPORT_DEFAULTS 1.2 + EV_EDGE_FLOOR 1.5) aurait laissé passer dès
1,5 % d'EV. `threshold_basketball` a même été RE-calculé le 2026-08-28 à
09:25 sur une fenêtre dominée par des lignes pré-époque.
Contexte opérateur, à retenir : la demande était « baisse les seuils, la
perf est à plus de 60 % ». La re-mesure du jour (`replay_ledger_executable`,
390 lignes, 90 % résolues) répond : ROI net de taxe **−12,1 %** au prix
exécutable, bandes à 55-72 % de réussite pour des points morts à 74-78 %
(cotes moyennes 1,34-1,43), aucune bande d'EV ne qualifie. **Un taux de
réussite nu au-dessus de 60 % peut perdre de l'argent** (règle 7) —
MIN_EDGE / EV_EDGE_FLOOR / SUSPECT_EDGE n'ont donc PAS bougé (règle 10).
Ce qui a été fait est l'inverse d'une baisse au doigt mouillé : appliquer
aux planchers la règle d'époque des plafonds. `compute_and_save` ne décide
un seuil que sur `post_correction_rows` ; sous `_MIN_SAMPLES` post-époque,
un seuil POSÉ est RETIRÉ (retour à SPORT_DEFAULTS) — même mécanique de
retrait actif, la couche ne faisant que des upserts. La borne se lève
d'elle-même quand le moteur corrigé a assez de réglés.
Gardien : `tests/test_learning_layer.py::TestSeuilEpoqueRegle10`.

### Le même match réel pesait DOUBLE : deux sources, deux match_id, deux lignes de ledger (2026-09-02)

L'opérateur voyait sur /performance des lignes réglées jamais vues ailleurs ;
en tirant le fil, le diagnostic a trouvé des matchs comptés DEUX FOIS dans
l'historique et dans le n de la couche d'apprentissage. Mécanique : le même
match réel arrivant par deux sources porte deux match_id (uuid OddsAPI d'un
côté, id dérivé des noms d'équipes de l'autre) → deux signaux jumeaux
coexistent, chacun est réglé, chacun écrit sa ligne. Toutes les gardes
d'unicité raisonnaient par signal_id (`ledger_signal_id_uniq`, v10_8,
`_ledger_deja_ecrit`) ou par match_id (index partiel v10_7) — AUCUNE par
match RÉEL.
MESURÉ le 2026-09-02, en base : **47 paires exactes** (même
match/selection/market_type, < 6 jours d'écart) + **7 paires floues**
vérifiées une à une = 54 lignes sur ~540 vivantes (~10 % du n). Aucune paire
WIN contre LOSS — les jumeaux concordent, le biais est un POIDS double, pas
un résultat faux — sauf une paire PUSH contre expired (Hellas Syrou).
3 lignes avaient en outre été réinsérées par l'audit manuel du 2026-09-01
(run 33493462880).
Correctif, deux moitiés :
1. Le FLUX — `core/db.py::_ledger_jumeau_reel`, appelée par `log_to_ledger` :
   clé EXACTE (match, selection, market_type) sur 6 jours ; même règle que
   `_ledger_deja_ecrit`, « le décisif gagne » — entrant décisif sur stocké
   non décisif → PROMOTION de la ligne stockée au lieu d'une seconde ligne ;
   fail-open sur panne de lecture (perdre un résultat réel serait définitif,
   un doublon se rattrape par archivage).
2. Le STOCK — `sql/migrate_v10_10_ledger_dedup.sql` : ARCHIVAGE (règle n°9,
   modèle v10_5), règle générique recalculée pour les exacts + liste d'ids
   MORTE pour les 7 flous, RLS refermée sur l'archive au passage. Le cluster
   Pachuca n'est traité que PARTIELLEMENT : impossible de trancher sur
   pièces si « CF Pachuca vs CD Guadalajara » désigne le féminin ou le
   masculin — on ne devine pas, la paire ambiguë reste. APPLIQUÉE le
   2026-09-02 (ops.py, sur instruction opérateur) : 66 lignes archivées —
   59 par la règle générique (les 47 inspectées + les 3 réinsérées par
   l'audit manuel du 01/09 + 9 ré-insertions de la vague de backfill du
   27/08, vérifiées sur pièces avant application : cote/edge/ttm/issue
   identiques à une ligne du 9-11/08, donc jumeaux, pas des revanches) +
   7 épinglées. Témoins passés : 0 doublon restant, 410 lignes vivantes,
   archive fermée à `anon`.
⛔ L'APPARIEMENT FLOU A ÉTÉ ESSAYÉ ET REJETÉ le même jour, ne pas le
remettre : `strict_team_match` sur les deux noms rendait des faux positifs —
Green Gully U23 apparié aux seniors, Kocaelispor U19 aux seniors, et
« Atletico Junior Barranquilla vs Deportiva Once Caldas » apparié à
« Atletico Nacional vs Deportivo Cali », matchs DIFFÉRENTS aux issues
différentes. D'où la décision : comparaison EXACTE seulement ; les libellés
divergents relèvent du pont d'alias, pas de cette garde.
⚠️ LIMITE ASSUMÉE, deux faces. Les jumeaux à libellés différents
continueront d'entrer tant que le pont d'alias ne converge pas — la garde
n'attrape que la forme majoritaire (47/54). Et les signaux jumeaux restent
ÉMIS en amont (double exposition Kelly le jour du pari) : la dédup à
l'émission a été écartée SCIEMMENT — un faux appariement y supprimerait un
vrai signal, et les doubleheaders MLB rendent la clé (équipes, jour)
ambiguë.
⚠️ RÉVISÉ LE 2026-09-30, sur instruction opérateur : la dédup à l'émission
existe désormais, avec un appariement flou BORNÉ (deux camps, étage, restes,
coup d'envoi à 30 min). Le LEDGER garde sa clé exacte. Voir « Le même pari
annoncé deux fois » juste en dessous.
Invariant ajouté à AUDIT.md §2 : un match réel = UNE ligne de ledger.
Gardien : `tests/test_ledger_jumeaux.py` (10 tests).

### Le même pari annoncé deux fois : deux sources, deux match_id (2026-09-30)

Symptôme : Toronto–Montréal NHL Over 6.5 est parti recommandé DEUX FOIS sur
Telegram le 29/09, à 19:15 puis à 20:31. Deux pertes, la mise Kelly doublée
sur un seul pari : 1,7 point de bankroll sur les 3,8 perdus ce jour-là.
L'opérateur s'en est plaint le lendemain (« les doublons »).

Cause : la limite assumée de l'incident du 2026-09-02, juste au-dessus. Le
premier signal venait d'OddsAPI (« Montréal », 23:10, uuid), le second
d'odds-api.io (« Montreal », 23:00, `oai_72886404`). Trois gardes, trois clés
propres à la source :
  1. l'index unique (match_id, market_key) de `_save` ;
  2. `_sans_contradiction`, qui ne lisait les actifs QUE par match_id — le
     jumeau n'était même pas lu ;
  3. l'empreinte Telegram, par match_id aussi.
Et le tri intra-scan compare le nom exact en minuscules : l'accent suffit.

MESURÉ le 2026-09-30 en rejouant l'appariement sur les 677 signaux en base :
18 paires de jumeaux inter-sources depuis le 21/08, TOUTES le même match réel
(même heure, et issues identiques quand le pari est le même). 14 étaient le
même pari compté deux fois. Aucun faux positif.

Correctif : `run_engine._meme_match_reel` (même match_id, OU même sport + les
deux camps appariés par `strict_team_match` dans un sens ou l'autre + coup
d'envoi à `JUMEAU_FENETRE_MIN` près). `_sans_contradiction` raisonne par
match RÉEL et refuse un jumeau dans une famille déjà tenue, même sur le même
pari : sous un autre match_id, `_save` l'insérerait à côté au lieu de le
rafraîchir. `_actifs_des_matchs` lit en plus les actifs par FENÊTRE de coup
d'envoi sur les sports des candidats. Le refus se lit au log : `JUMEAU  |`.

Pourquoi le flou est acceptable maintenant alors qu'il avait été rejeté le
09-02 : les faux positifs d'alors sont refusés par des règles postérieures
(étage le 09-04, « restes » le 09-13), et l'exigence d'un coup d'envoi à
30 min écarte les doubleheaders. Les quatre cas sont rejoués dans le
gardien.

⚠️ Limites : le stock n'est pas touché (Toronto reste deux fois au ledger,
libellés différents : `_ledger_jumeau_reel` est exacte). Un jumeau dont une
source décale le coup d'envoi de plus de 30 min passe encore.
Gardien : `tests/test_jumeaux_inter_sources.py`.

### Closing line : `capture_from_scan` est morte avec OddsAPI (2026-08-26)

`capture_from_scan` (payload OddsAPI) est MORTE avec OddsAPI —
elle vit dans une branche que `ODDS_API_ENABLED=0` ne franchit plus.
`capture_from_exchange` (2026-08-26) la remplace sur les prix Matchbook que
chaque scan charge déjà, REPRICE compris → `closing_source='exchange'`.
⚠️ ELLE PREND LE DICT DE PRIX BRUT, PAS LES MATCHS ENRICHIS, et c'est tout
l'enjeu : `_enrich_from_exchange` n'écrase `odds_pinnacle` que sur les matchs
SANS prix sharp, or api-sports sert Pinnacle sur 100 % de ses matchs foot et
100 % des signaux sont du foot. Lire le match enrichi stockerait le prix
d'ENTRÉE comme prix de clôture : CLV nul partout, exécution verte, aucune
trace. Football sans prix de nul = REFUS (jamais de repli sur le moneyline :
comparer une entrée DNB à une clôture ML donne un CLV faux et silencieux).
Gardien : `tests/test_closing_line_exchange.py`.

### Un U21 héritait de la couverture ESPN de son club senior (2026-09-04)

Symptôme : des signaux émis comme « réglables » qui ne se règlent JAMAIS. Ils
restent `active` jusqu'à `EXPIRE_AFTER_H` (36 h) et rejouent à chaque audit.

Cause : `core.paim_engine.strict_team_match` (seuil 0,60, containment après
normalisation) appariait `Sheffield Wednesday Reserve U21` →
`Sheffield Wednesday`, `Wigan Athletic U21` → `Wigan Athletic`,
`Manly United FC U20` → `Manly United`. Or la garde de couverture
`core.score_sources.fixture_connue` accepte UN seul nom apparié depuis le
2026-09-03 (`min_sides=1`, tolérance ajoutée pour rattraper le faux négatif
« 1. FC Köln » / « FC Cologne » d'ESPN) : un match de jeunes héritait donc de
la couverture ESPN du club senior et passait le périmètre. Mais
`result_from_espn` exige les DEUX noms (`_espn_paire`) et ne les trouve
jamais.

MESURÉ le 2026-09-04 : `Sheffield Wednesday Reserve U21 vs Wigan Athletic U21`
(England Amateur - U21 Professional Development League) émis à 04:46, donc
APRÈS la garde de périmètre du 09-03. 10 signaux `active` derrière leur coup
d'envoi, le plus vieux avec un kickoff au 2026-09-02 16:00.

Fait : `strict_team_match` compare d'abord l'ÉTAGE du club (`_niveau` :
catégorie d'âge U17–U23, réserve/II/B, féminines) et refuse d'emblée deux
étages différents, quelle que soit la ressemblance. Le marqueur d'étage est
ensuite RETIRÉ avant la comparaison des noms (`_sans_etage`), sinon il casse
le containment qui marchait sans lui : « Lyon » ⊂ « Olympique Lyonnais » est
vrai, « Lyon U19 » ⊄ « Olympique Lyonnais U19 » ne l'est plus.

⚠️ Le correctif est dans la primitive PARTAGÉE, donc il vaut aussi côté COTES
(harvester, matchbook, `exchange_match`, run_engine) — et c'est là qu'il
compte le plus : apparier un U21 au match senior lierait le prix d'un match
aux cotes d'un autre. Vérifié qu'il ne change RIEN au cas Köln/Cologne (déjà
False avant : c'est la raison d'être de `min_sides=1`).

Gardien : `tests/test_score_sources.py::TestLEtageDuClubNestJamaisHerite`.

### Le repli TheSportsDB brûlait son budget sur des matchs irrécupérables (2026-09-04)

Symptôme : `AUDIT STÉRILE — 0 réglé sur 15 éligibles`, deux fois le
2026-09-03 (runs 33745407441 à 10:38 et 33774472425 à 15:45).

Cause : `core.score_sources.fetch_score` essaie MLB statsapi, puis ESPN, puis
TheSportsDB en DERNIER étage — donc tout signal qu'ESPN ne couvre pas y tombe.
Comme un échec de règlement laisse la ligne `active` jusqu'à `EXPIRE_AFTER_H`
(36 h) et que l'audit tourne toutes les 6 h, chaque signal irrécupérable y
consommait ~6 requêtes sur un budget journalier de 150 (`TSDB_DAILY_BUDGET`).

MESURÉ : `meta.quota_tsdb_results_20260903 = 150` (saturé) dès 10:38 ;
`…_20260904 = 99` dès 02:51 pour seulement DEUX audits. Les lignes coupables
sont des divisions que personne de gratuit ne couvre — Finlande Kakkonen,
Bulgarie Vtora Liga, U20 NSW, Coppa Italia Serie C, Cupa României. ESPN, lui,
était à 22/200. Le gaspillage ne coûtait pas seulement : il BLOQUAIT le
règlement de matchs parfaitement réglables.

Fait : `TSDB_RETRY_WINDOW_H = 12` (`core/audit_engine.py`). Au-delà de 12 h
après le coup d'envoi, le repli TheSportsDB n'est plus tenté
(`fetch_score(..., tsdb_ok=False)`) — une source qui n'a pas publié le score
en 12 h ne le publiera pas au 6e essai. Pas fait, et dit : ESPN et MLB
statsapi, larges, continuent seuls jusqu'à l'expiration, donc AUCUNE voie de
règlement n'est perdue, seulement des requêtes gaspillées ; un signal
indatable garde son repli.

⚠️ `TSDB_RETRY_WINDOW_H` doit rester bien SOUS `EXPIRE_AFTER_H` (36) :
au-dessus, le réglage n'aurait aucun effet.

Gardien : `tests/test_audit_retry.py::TestLeRepliTheSportsDBEstBorne`.


### L'audit tirait aux mauvaises heures, et ESPN seul ne suffisait pas (2026-09-05)

Symptôme : sur les 17 signaux émis le 4 septembre, UN SEUL avait un résultat
au matin du 5. Les 9 recommandés — dont PSG-Monaco, Betis-Real Madrid,
Ipswich-Liverpool — étaient encore `active`, coup d'envoi passé depuis 5 h.

Trois causes empilées, mesurées :

  1. **La cadence tirait à côté des vagues.** `0 */6` posait un tick à 00:00
     UTC, quand 1 % seulement des paris du jour sont réglables. Mesuré sur
     131 signaux recommandés : un pari devient réglable à
     KO + `SETTLEMENT_GRACE_H` (4 h), et ces heures se massent en trois
     vagues UTC — 02-06 (42 % du total), 13-14, et 20-23 (30 %). La vague du
     soir attendait donc l'audit de 00:00 le LENDEMAIN. Le dernier audit
     livré datait de 20:14, quand les matchs de 19:00 étaient encore à +1 h,
     sous la grâce : `1 settled | 11 skipped`.
  2. **TheSportsDB saturé trois jours d'affilée** — `meta.quota_tsdb_results`
     à 150/150 les 02, 03 et 04 septembre, ce dernier dès 10:33. Les trois
     audits de 10:33, 14:40 et 15:43 sont sortis en ÉCHEC (`RUN STÉRILE —
     9 règlement(s) éligible(s), AUCUN abouti`).
  3. **Le retard du scheduler par-dessus.** Les 4 crons du 4 septembre ont
     été livrés à 02:50, 10:33, 15:43 et 20:14 — de +2 h 50 à +4 h 33.

Fait :

  - cadence `0 */6` → **`45 */3 * * *`** (00:45 … 21:45 UTC). Attente
    maximale ramenée de 6 h à 3 h sur chaque vague ; minute 45 pour éviter le
    verrou `predator-signals-write` (scan tire `standard` à :03, `reprice`
    à :25). Cadence gardée **RÉGULIÈRE** : le chien de garde surveille
    `audit.yml` par FRAÎCHEUR, ce qui n'a de sens que si l'écart entre deux
    ticks est constant — un cron « aux bonnes heures » mais irrégulier
    imposerait le mécanisme de CRÉNEAUX de `scan.yml`. `stale_min` 370 → 190,
    Worker redéployé.
  - ⚠️ `TSDB_RETRY_WINDOW_H` 12 → **8** DANS LE MÊME GESTE. Ces deux nombres
    se MULTIPLIENT : fenêtre ÷ cadence = essais TheSportsDB qu'un match
    irrécupérable dépense sur le budget de 150/jour. 12/6 valait 2 essais ;
    laisser 12 avec une cadence de 3 h en aurait fait 4, sur un budget déjà
    saturé. 8/3 rend les 2 essais d'avant. Doubler la cadence sans toucher
    ici aurait racheté du délai avec la famine qu'on venait de corriger.
  - **LiveScore intercalée entre ESPN et TheSportsDB**
    (`core.score_sources.result_from_livescore`). ESPN est large mais pas
    universel : `soccer/all` rend **115** événements pour le 2026-09-04,
    LiveScore **273** — et les 158 de différence sont exactement les lignes
    qui tombaient sur le troisième étage. UNE requête couvre toute la journée
    d'un sport, d'où sa POSITION : ce qu'elle règle est autant de budget
    épargné à TheSportsDB. Le premier audit qui l'embarque a réglé **12
    lignes** (6 + 6 à la relance des expirés) pour **6 requêtes LiveScore**,
    dont Vihren Sandanski 4-1 Etar (Bulgarie Vtora Liga, listée comme non
    réglable) et Bali United 2-1 PSS Sleman (Indonésie, absente d'ESPN).
    Actifs en souffrance : 22 → 6.

⚠️ SEUL « FT » RÈGLE sur cette voie. LiveScore publie aussi « AP » (après
tirs au but) : `Tr1`/`Tr2` peuvent y porter le score de la SÉANCE et non
celui du temps réglementaire, le seul que mesurent nos marchés 1X2 et
totaux. Ces matchs continuent vers ESPN et TheSportsDB.

⚠️⚠️ UN SCRIPT DE DIAGNOSTIC PARTAGE LES COMPTEURS DE PRODUCTION. Mesuré
à la dure le 2026-09-05 : les scripts d'analyse lancés depuis le Codespace
importaient `scripts/ops.py`, qui charge le fichier de credentials local —
donc `SUPABASE_SERVICE_KEY` — et `core.daily_quota` a écrit leurs ~250
requêtes dans `meta.quota_livescore_results_<jour>`. Résultat : **120/120
atteint pour la JOURNÉE**, et deux audits de production sortis en
`RUN STÉRILE` avec « budget journalier atteint (120) — requête sautée », sur
une source qui fonctionnait parfaitement. Le compteur a été remis à la
consommation réelle de production (`ops.py supabase meta-set
quota_livescore_results_<jour> 6`).
La leçon n'est pas « LiveScore est fragile », elle est plus large : une sonde
manuelle qui importe le code du dépôt DÉPENSE LES BUDGETS DU PIPELINE. Sonder
une source en direct depuis un poste de dev se fait avec `urllib`/`curl` nu,
jamais par `core.score_sources`.

⚠️ LiveScore LIMITE LE VOLUME, pas seulement les rafales. Mesuré le
2026-09-05 en analysant le résidu : ~30 requêtes enchaînées → **HTTP 403** sur
toutes ; le blocage retombe en une minute ou deux. Mais après ~250 requêtes
dans la journée depuis la même IP, un espacement de **12 s ne suffisait plus**
— 403 sur les six journées demandées, alors que le même endpoint répondait 200
une minute plus tôt. C'est donc un quota par IP sur une fenêtre large, et non
un simple anti-rafale.
Conséquences : (1) le chemin de PRODUCTION reste sous la limite — cache de run
par (sport, jour), au plus 3 jours par audit, 6 requêtes au premier run réel,
~48/jour à 8 audits ; un 403 dégrade proprement en `None` + warning et la
ligne repasse au tour suivant. (2) TOUTE exploration hors ligne fausse sa
propre mesure : elle conclut « ligue non couverte » sur des ligues couvertes.
C'est l'erreur commise ici, deux fois, avant de la nommer — et la raison pour
laquelle la sonde d'alias MESURE DEPUIS LE RUNNER au lieu du poste de dev.

⚠️ Le PÉRIMÈTRE SPORTIF NE BOUGE PAS : `sports_reglables()` est inchangée.
Cette voie règle mieux ce qui est DÉJÀ émis ; ouvrir un sport ou une ligue à
l'émission engage des crédits OddsAPI et reste une décision opérateur
(règle n°11).

Sondées le même jour depuis Azure (même classe d'IP que les runners), et
écartées : **SofaScore 403** (morte comme nowgoal), **FotMob 404**
(en-tête signé désormais requis), **football-data.org** (~12 compétitions =
sous-ensemble strict d'ESPN), **OpenLigaDB** (Allemagne seule), **NHL
officiel** (1 seule ligne hockey au ledger). ⚠️ `www.livescore.com/robots.txt`
porte `Disallow: /api/` ; l'hôte de l'API publique est différent et ne sert
aucun robots.txt — zone grise assumée par décision opérateur, comme odds500.

CE QUI RESTE, mesuré le 2026-09-05 sur les 281 compétitions que LiveScore
liste en 3 jours, se range en DEUX classes — et aucune des deux n'appelle un
LLM :

  - **NOMS divergents.** « Truong Tuoi Dong Nai FC vs The Cong - Viettel FC »
    ne se réglait pas ; le match EST chez LiveScore, sous
    « Binh Phuoc 0-2 Viettel » (Vietnam - V-League, `ft`) — le club porte son
    nom de sponsor. C'est un problème de nom, pas une source manquante.
    ⚠️ Ne PAS confier cet apprentissage à un LLM : mesuré le 2026-08-28, le
    slate de confiance a appris QUATRE alias FAUX sur cinq. Et `team_aliases`
    (le MODULE) est parti le 2026-09-03 avec odds500 ; le ressusciter pour un
    besoin qu'on n'a pas encore chiffré serait la panne n°6 à l'envers.
    D'où `_journal_alias` (2026-09-05) : quand LiveScore a la ligue et
    qu'exactement UN camp s'apparie, la ligne est JOURNALISÉE
    (« ALIAS CANDIDAT livescore | … NON APPLIQUE ») et rien d'autre. Zéro
    requête en plus (relecture du cache de journée déjà chargé), zéro risque
    d'écriture fausse, et au bout de quelques jours une liste de candidats
    MESURÉE depuis l'IP des runners — la seule qui compte — au lieu d'un
    dictionnaire écrit à l'aveugle. Se relit par
    `gh run view <id> --log | grep "ALIAS CANDIDAT"`.
    Le dédoublonnage par `Eid` n'est pas cosmétique : les journées LiveScore
    SE CHEVAUCHENT autour de minuit UTC (NYCFC-Nashville, coup d'envoi 23:30,
    apparaît dans la liste du 09-04 ET du 09-05), et sans lui la sonde
    resterait muette précisément sur les matchs tardifs.
  - **FOOTBALL DE JEUNES.** LiveScore ne liste AUCUNE compétition U19/U20/U21
    sur ses 281. Aucune source gratuite ne les publie. Un LLM ne pourrait
    qu'INVENTER le score — « une génération plausible, pas une observation »,
    la raison même de la suppression d'`oracle.py`. Le remède n'est pas une
    source, c'est de ne pas ÉMETTRE ces matchs : le correctif d'étage du
    2026-09-04 le fait déjà (9 signaux jeunes avant lui, 0 sur les 13 signaux
    émis depuis).

Ce qui RESTE non réglable est une longue traîne, pas un trou de source : 33
lignes `expired` sur 473 au ledger, réparties sur 12 ligues (Cupa României,
Esiliiga B, Kakkonen, U20 NSW, Coppa Italia Serie C, U19 tchèque…). Les 5
`expired` en MLB datent toutes du 2026-08-25, AVANT l'existence de
`core/score_sources.py` — ce n'est pas un défaut d'appariement statsapi.

Gardiens : `tests/test_score_sources.py::TestLiveScore` (dont
`test_les_tirs_au_but_ne_reglent_pas`, `test_letage_du_club_nest_pas_herite`,
`test_le_perimetre_sportif_ne_bouge_pas`),
`TestBudgetsEtChaine::test_livescore_passe_avant_thesportsdb`,
`tests/test_watchdog_worker.py`, `tests/test_documentation.py`.


### « Le taux de pertes ne fait qu'augmenter » : l'époque était datée par le règlement, pas par le signal (2026-09-11)

Symptôme (opérateur) : la courbe de réussite « ne fait que baisser » depuis
la correction A6 du 27/08.

Mesuré (recommandés jouables, `ai_learning_ledger ⋈ signals`, Wilson 95 %,
point mort à taxe 0) :
- par date de SIGNAL, le cumul post-A6 est **42-28** (60 % pour 58 % de
  point mort, −0.27 u à mise plate) : l'équilibre, pas une pente. Ce qui se
  voit est une **cassure sur trois jours**, 08-10/09 : 10-16 (38 %, Wilson
  [22 ; 58], PM 54.8 %, −8.1 u) — Fisher p = 0.01 contre les dix jours
  précédents, mais P(≤ 10 sur 26 | au point mort) = 0.07. Différent
  d'avant, pas prouvé perdant.
- **Artefact de mesure** : `ai_learning_ledger.created_at` est la date du
  RÈGLEMENT. 131 lignes réglées les 27-28/08 (vague de backfill) portaient
  des signaux du 7 au 26 août — l'ancien moteur — et passaient pour
  post-époque dans `post_correction_rows()` ; en zone jouable elles font
  26-6 (81 %) et posent un faux plateau en tête de toute courbe lue par
  date de ligne. 30 d'entre elles n'ont plus de signal du tout (purgé avant
  la règle d'archivage n°9), ni dans `signals` ni dans `signals_archive`.
- **Artefact de mise** : la tranche 08-10/09 fait −13.35 % de bankroll en
  Kelly, dont −9.95 % sur trois Youth League (Barcelona U19 : Kelly 8.25 %,
  cote 1.13, edge 8.6 % calculé contre un `pinnacle_price` 1.04 qui est le
  prix des SENIORS — l'incident « U19 réglé sur les seniors »). Sans elles :
  −3.4 %. Les jeunes sont hors périmètre depuis le 08/09.
- Le règlement n'est PAS en cause : 23 LOSS sur 25 et 6 PUSH sur 6
  recalculés depuis le score (LiveScore, MLB statsapi, ESPN) ; 2 non
  vérifiables (Copa Bolivia). Pas de différence 1xbet / bet365, ni par
  marché, ni par bande d'edge ou de cote.
- Indices, non démontrés (aucun segment à n ≥ 30) : créneau de création
  19-23 UTC **2-10** (MLB totals, Amériques, jeunes ; seul segment dont la
  borne HAUTE de Wilson passe sous le point mort) ; bande sharp_prob < 0.55
  réalisée à 36 % (n=22) ; CLV réel moyen +1.5 % pour 3.8 % d'edge annoncé
  (n=16, corrélation edge↔CLV −0.29) ; depuis le 08/09 la cote moyenne
  passe de 1.62 à 1.9 (paris plus proches du pile-ou-face).

Fait : `core/learning_layer._dater_par_signal` pose `signal_created_at`
(lu dans `signals`, puis `signals_archive`) sur chaque ligne du ledger ;
`post_correction_rows` date par le signal quand la clé est là, écarte une
ligne non datée, et ne lit `created_at` que pour les lignes que personne
n'a datées (synthétiques). Une lecture qui échoue écarte, en le disant.
Sans effet sur les plafonds et seuils appliqués ce jour (la fenêtre des 120
dernières lignes de chaque sport est déjà toute post-époque par signal) :
c'est l'avenir de la mesure qui est protégé, pas le présent corrigé.

⚠️ Aucun seuil touché (règle 10) : rien n'est démontré à n < 30. Refaire
la table quand la tranche post-08/09 dépasse 30 recommandés jouables. Le
ledger ne stocke AUCUN score : rejouer une issue exige une requête externe
— une colonne score + source de règlement est la suite naturelle (schéma).
`_top_band_verdict` pose encore un plafond sans test statistique (n=5) :
à revoir après le gel, le plafond n'a écarté aucune ligne depuis le 10/09.
→ Corrigé le 2026-09-15, voir l'entrée suivante.

Gardiens : `tests/test_learning_layer.py::TestDatationParSignal` (date du
signal préférée, archive consultée pour les manquants seulement, lecture en
échec = écartée, rejeu du backfill du 27-28/08 : 40 WIN d'août ne comptent
plus, les 10 lignes du moteur courant si).

### Audit 72 h : faux règlement Juvenil, paris opposés, cliquet des seuils, rapport hebdo perdu (2026-09-15)

Demande opérateur : « comment s'est comporté predator ces dernières 72h ?
vérifier les doublons et les signaux sans résultat », puis « règle tout »
avec la capture du digest de 19:32. Pipeline sain (24/24 créneaux standard
et d'audit servis), mais six défauts de DONNÉES, tous mesurés en base.

1. **Faux règlement.** 10198/10199, « Real Valladolid CF vs Real Sociedad »,
   Division de Honor **Juvenil** (U19, 09-13 10:00), réglés par ESPN sur
   « Real Oviedo at Real Valladolid 0-3 » (seniors, 14:15Z). Deux causes :
   `_LIGUE_JEUNES` ignorait « juvenil » (même fuite que l'incident U19 du
   08/09), et `strict_team_match("Real Sociedad", "Real Oviedo")` était VRAI
   (ratio global 0,75 : le mot « real » compté comme preuve). Mesuré sur
   les 972 noms réels du dépôt : l'ancien ratio appariait **425 paires de
   clubs différents** partageant un mot — Sheffield United/Wednesday,
   Manchester/Newcastle United, Atletico Nacional/Tucuman, AS Monaco/Roma,
   Seattle Mariners/Sounders. Correctif : le mot commun retiré, les restes
   pleins (> 3 lettres) doivent se ressembler ; la règle ne peut que
   REFUSER ce que le ratio acceptait (seule, elle créait « San Martin San
   Juan » ≈ « San Martín Burzaco »). Un reste court est un sigle (« CSD
   Macara » / « Deportivo Macara ») et garde l'ancien ratio. ⚠️ LIMITE
   ASSUMÉE : une translittération (« Hapoel Acre » / « Hapoel Akko ») n'est
   plus appariée — indiscernable de Sociedad/Oviedo par les chaînes ; elle
   attend au lieu d'être réglée, conformément à la doctrine du règlement.
2. **Paris opposés d'un scan à l'autre.** Santa Cruz 0.0 (16:16) puis
   Recoleta +0.5 (18:24), même match, même book, tous deux recommandés et
   montrés par le digest ; Shelbourne en h2h ET en handicap 0.0 (le même
   pari). `_keep_best_side` n'arbitre qu'intra-scan et l'index (match_id,
   market_key) laisse coexister `spreads_home`/`spreads_away`.
   `run_engine._sans_contradiction` : un pari par (match_id EXACT, famille
   côté|total), le premier arrivé tient ; un h2h qui changerait de camp
   sous la même clé est refusé (`_save` aurait réécrit le pari annoncé).
3. **Cliquet des seuils.** `threshold_seg_baseball_totals` à **4,6** : +0,4
   à chaque audit (toutes les 3 h) sur le MÊME n=20, en partant du seuil
   qu'il venait de bouger — 0 MLB jouable le 14/09. Aucune ligne LEARN dans
   les logs d'audit (logger jamais configuré dans ce job) : invisible.
   Correctif : `meta.learning_bases` garde l'empreinte de l'échantillon du
   dernier mouvement ; même empreinte = hold. Logger « LEARN » branché dans
   `core/audit_engine.py`.
4. **Plafond sur n=5.** `edge_ceiling_soccer=6.0` APPLIQUÉ, posé parce que
   la bande haute gagnait MOINS que la meilleure — alors que la bande 4-8 %
   gagnait à 71 % pour ~58 % requis. Une bande n'entre plus dans la série
   que sous son point mort, et la série doit peser `_CEILING_MIN_N`=10.
5. **Règle 7 au digest.** « win rate 50% < rentabilité 51% (n=20) »,
   « perd plus souvent (71%, n=7) » : raisons de seuil et diagnostic de
   bandes rendent désormais IC95 + point mort (`_lecture_stats`). Et
   « ⚠️ retrait proposé » du football (mise plate +9,86 u) à chaque digest
   sur un intervalle qui CHEVAUCHE le point mort : `non_demontre` ne propose
   plus de retrait, seule une perte prouvée le fait.
6. **Rapport hebdo perdu.** Lundi 13:43, Telegram HTTP 400 (« can't parse
   entities », octet 1056 = le `_` de SUSPECT_DATA), job VERT. En plus : CLV
   affiché ×100 (« +434.0% »), n du rapport (200 lignes sans époque, 57) ≠ n
   du verdict (39). Correctif : `\_`, repli en texte brut sur refus de mise
   en forme, sortie 1 si rien n'est parti, CLV en points, chiffres du
   verdict (le job n'a que la clé anon, qui ne lit pas `signals_archive`).

Données : `sql/migrate_v10_16_faux_reglement_et_jumeaux.sql` archive les
lignes de ledger 10198/10199 (faux règlement, signaux passés `closed` sans
issue) et 10219/10182 (jumeaux inter-sources à libellés différents, ids
vérifiés un à un — jamais de règle floue), et retire le seuil gonflé.
⚠️ À appliquer APRÈS le déploiement : l'ancien code relancerait le cliquet.
Pas touché : les 4 signaux clos sans score (Azerbaïdjan, Copa Uruguay, coupe
d'Islande, Singapour — ligues sans source de score, gel des sources) ; la
dépense OddsAPI (plafond par créneau à 0 dans 15/24 scans : décision
opérateur).

REJEU APRÈS LIVRAISON (même jour, demande opérateur « plus de signaux ou
moins de résultats ? ») — sources publiques rejouées hors quotas :
- Règlement, 253 signaux du 01 au 14/09 : 235 candidats uniques avant, 231
  après. Perdus : 10198/10199 (faux règlement évité) et DEUX vrais :
  « Slavia Praha » / « Slavia Prague », « FC Hegelmann Kaunas » /
  « Hegelmann Litauen » (exonymes : ils attendent au lieu d'être réglés).
- Cotes (Smarkets, 213 événements) : 228 appariements retirés, 3 du même
  club (Athletic Club/Bilbao, Deportivo La Coruña, Real Potosí), le reste
  d'autres clubs (Cubs/White Sox, Mets/Yankees, Real Madrid/Atlético…).
- ⚠️ Effet NON prévu, corrigé : le test de COUVERTURE ESPN à l'émission
  (`fixture_connue`, un nom suffit) vivait de faux rapprochements (« Galway
  United » ≈ « Leeds United ») ; la règle des restes y retirait 8 matchs sur
  193 (−4 % du foot) dont 10 lignes que LiveScore réglait JUSTE. Le test de
  couverture compare désormais sans la règle des restes (`restes=False`) :
  volume d'émission identique à avant ; règlement et cotes restent stricts.
- Volume (mesuré sur les 26 derniers jours, n < 30 partout, rien de
  démontré) : garde « un pari par match » ≈ −1 recommandé/semaine ; seuil
  MLB totals 4,6 → 1,4 ≈ +6,5 recommandés/semaine ; plafond soccer ≥ 6 %
  retiré ≈ +4 recommandés/semaine (bande 5-4-2, +0,31 u, pas une perte
  prouvée). Les 4 signaux clos sans score (recherche web, deux sources
  chacun) étaient tous PERDUS, dont le recommandé 10141 (Moik Baku −0.5,
  1-1) — passés LOSS sur instruction opérateur (`sql/migrate_v10_17`,
  appliquée le 2026-09-15). Exonymes perdus rétablis dans `_ABBREVS`
  (prague→praha, hegelmann litauen→hegelmann kaunas).
- Latent, non corrigé : `determine_outcome` règle une ligne en quart
  (±0.25/±0.75) en WIN/LOSS plein au lieu d'un demi ; aucune émise depuis le
  2026-08-02 (égalité exacte de ligne avec l'exchange).

Gardiens : `tests/test_incident_2026_09_15.py` (noms, jeunes, paris opposés,
cliquet, plafond, règle 7, rapport hebdo) ;
`tests/test_score_sources.py::TestTheSportsDB::test_une_translitteration_ne_regle_plus_limite_assumee`.

### ESPN refuse la PLAGE de dates : un HTTP 400 lu comme « sport non couvert » a fermé l'émission 47 h (2026-09-17)

Symptôme, côté opérateur : scan après scan, « Aucun pari recommandé · N
matchs analysés » sur Telegram, et l'alerte de contenu de scan « PÉRIMÈTRE —
11/41 marchés vivants réglables, 30 écartés (73 %) : ESPN muet sur ce sport
(panne ?) ×30 » (06:15 UTC le 17/09), puis 9/47, 38 écartés (81 %) à 13:15.
En parallèle le workflow « Predator Audit » sortait en ÉCHEC en boucle (runs
35217894332, 35219111520, 35239664692, 35251634098, 35261357813 le 17/09) :
« AUDIT STÉRILE — 0 réglé sur 1 éligibles », puis « RUN STÉRILE [audit] » de
`core/run_contract.py`.

Cause mécanique : ESPN a cessé d'accepter la PLAGE de dates sur son
scoreboard public. `core.score_sources._espn_events` demandait
`…/scoreboard?dates=AAAAMMJJ-AAAAMMJJ&limit=1000` (fenêtre veille→lendemain
construite par `_espn_fenetre` / `_espn_fenetre_entre`) : ESPN répond HTTP
400. `_get_json` rend None sans lever (contrat du dépôt), donc
`fixtures_espn` rend `[]` — que `run_engine._reglable` lit comme « ESPN
muet », c'est-à-dire REFUS de tout le sport à l'émission ; et
`result_from_espn` ne voyait plus aucun événement, d'où l'audit stérile. Le
tennis, lui, se lisait déjà jour par jour depuis le 2026-09-05
(`_espn_par_jour`) parce que la plage n'y rendait rien : l'avertissement
était là, il n'a pas été généralisé.

MESURÉ le 2026-09-17 depuis ce Codespace — donc PAS un refus d'IP des
runners : `dates=20260916-20260919` → HTTP 400 sur soccer/all,
basketball/nba, basketball/wnba, baseball/mlb ; `dates=20260917` → HTTP 200,
105 événements pour soccer/all, 9 pour baseball/mlb. DATATION par les logs
GitHub Actions : scan standard du 15/09 21:11 UTC (run 35024134013) = 0
erreur 400 ; run 35028384277 du 15/09 21:56 UTC = la première 400. Environ
47 h de dégradation. VOLUME (table `signals`) : 14 à 22 signaux émis par jour
du 11 au 15/09 (5 à 15 recommandés), 4 émis le 16/09 (2 recommandés), 1 émis
le 17/09 (1 recommandé). Après correctif, même fenêtre relue en vrai : 310
événements soccer sur 3 jours, et les matchs écartés le soir même (« Malaga
vs Villarreal », « Flamengo-RJ vs Independiente del Valle ») repassent le
test de couverture.

Fait : lecture ESPN JOUR PAR JOUR pour TOUS les chemins (`_espn_jour`,
nouvelle fonction ; `_espn_par_jour` supprimée — le cas tennis devient la
règle) ; cache de run par (chemin, JOUR) et non par fenêtre, l'audit ouvrant
une fenêtre par date de match, les fenêtres voisines partagent désormais
leurs jours ; dédoublonnage des événements rendus par deux jours voisins
(ESPN date au fuseau américain) par id d'événement, et par id de competition
pour les tournois ; l'événement du cache n'est plus muté (copie) puisqu'il
sert à plusieurs fenêtres. Budget : `ESPN_DAILY_BUDGET` 400 → 1200, chiffré
sur les compteurs `quota_espn_results` (61 à 76 requêtes/jour en lecture par
plage du 12 au 17/09, pointe à 317 le 09-07 avec l'US Open déjà lu jour par
jour) — une fenêtre de 3 jours coûte désormais 3 requêtes, soit ~650 le jour
le plus chargé, et 1200 laisse le double tout en arrêtant une boucle folle
(≈30 par run sur les ~40 runs quotidiens). Économie au passage : les sports
réglés HORS ESPN (baseball → MLB statsapi) ne font plus payer leurs fixtures
à l'émission — `core.score_sources.SPORTS_SANS_ESPN`, liste unique lue aussi
par `run_engine._reglable` (règle 6) ; c'était une requête par jour et par
run pour rien, ~100/jour sur 32 runs.

Pas fait : aucun seuil, aucune source, aucun périmètre touché ; la fenêtre
veille→lendemain est conservée telle quelle (ESPN date au fuseau américain,
la resserrer demanderait une mesure qui n'a pas été faite).

⛔ Ne JAMAIS reconstruire une URL ESPN avec `dates=A-B` pour « économiser des
requêtes » : c'est un HTTP 400, donc un sport entier écarté à l'émission et
un audit stérile, sans aucune erreur visible ailleurs que dans le log.
⚠️ Second piège : une panne de source lue comme « refus » est SILENCIEUSE
côté cadence — les runs restent verts, seul le ratio du bilan PÉRIMÈTRE l'a
dit. L'alerte de contenu de scan (2026-09-10) a fonctionné : c'est elle qui a
mis l'opérateur sur la piste.
Gardiens : `tests/test_score_sources.py::TestESPN::test_jamais_une_plage_de_dates`
(toute URL ESPN porte un jour de 8 chiffres, tous sports, fenêtre avec et
sans date), `::TestESPN::test_une_requete_par_jour_et_par_chemin` (cache par
jour partagé entre fenêtres voisines),
`::TestESPNTennisParJour::test_un_sport_dequipe_se_lit_aussi_jour_par_jour`,
`tests/test_perimetre.py::TestESPNFixtures::test_fixtures_espn_un_jour_par_requete_sans_doublon`,
`::test_les_fixtures_dun_sport_regle_hors_espn_ne_sont_pas_payees`.

### Un total réglé sans compter : le 1-0 du tennis rendait tout « Moins de » gagnant (2026-09-17)

L'opérateur montre un coupon 1xbet (n° 87078741889, système 4/7 du 11/09)
dont deux barreaux gagnants sont des TOTAUX de jeux au tennis, et demande ce
que le pipeline en sait. Le ledger en contenait trois, réglés : « Under
34.5 » WIN (Zverev–van de Zandschulp), « Under 39.5 » WIN (Shelton–
Tsitsipas, fantôme), « Over 22.5 » LOSS (Sabalenka–Pegula). Aucune alerte,
aucun log suspect — et c'est tout le problème.

Cause : ESPN ne publie pas de score chiffré pour un match de tennis ni pour
un combat, seulement un drapeau `winner` — d'où le 1-0 / 0-1 de
`core.score_sources._espn_candidat`. Ce couple arrivait tel quel dans
`core.settlement.determine_outcome`, dont la branche des totaux calcule
`total = home_score + away_score` : **1 + 0 = 1**, comparé à la ligne. Donc
TOUT « Moins de » sortait WIN et TOUT « Plus de » sortait LOSS, quelle que
soit la ligne et quel que soit le match. Ce n'était pas théorique : le
pipeline ACHÈTE ces marchés (`core.odds_api._MARKETS_BY_SPORT["tennis"] =
"h2h,totals"`) et les émet.

MESURÉ le 2026-09-17 : `determine_outcome('tennis','totals_under','Under
34.5','A','B',1,0)` rend WIN, et `('tennis','totals_over','Over 22.5',…,1,0)`
rend LOSS. Jeux RÉELS relus chez ESPN (`linescores` des scoreboards
tennis/atp et tennis/wta) : Shelton–Tsitsipas 6-2 6-3 6-4 = 27 jeux,
Zverev–van de Zandschulp = 27, Sabalenka–Pegula 7-5 6-2 = 20. Les trois
issues du ledger étaient donc JUSTES — par COÏNCIDENCE : les lignes étaient
hautes (34.5, 39.5) et le Under y était favori. Une ligne basse aurait été
enregistrée gagnante à tort.

Fait, sans nouvelle source ni clé — ESPN publie les jeux set par set :
`_espn_decompte` les somme et rend None si un camp n'a pas de `linescores`
(on ne complète pas un décompte) ; `result_from_espn` rend ce `decompte` à
côté du score et le log l'affiche ; `settlement._paire_comptable` exige le
décompte pour un TOTAL ou un HANDICAP dès que le sport est dans
`SPORTS_SCORE_DRAPEAU` (tennis, mma), et rend UNKNOWN sans lui. Le h2h garde
le drapeau : en tennis le vainqueur du match peut avoir MOINS de jeux que son
adversaire (6-0 6-7 6-7), donc on ne déduit jamais un vainqueur d'un
décompte, ni l'inverse. SÛR PAR CONSTRUCTION : les appelants qui ne savent
pas compter (`core/relance_expires.py`,
`scripts/backfill_expired_results.py`) rendent UNKNOWN au lieu d'inventer.

Pas fait : aucune ligne du ledger corrigée, les trois étaient justes
(vérifié). Le périmètre d'émission n'est pas touché — un total tennis reste
émis, et s'il manque un jour ses `linescores` il restera UNKNOWN puis
expirera, au lieu d'être faux.

⛔ Un marché de COMPTE (total, handicap) ne se règle qu'avec un DÉCOMPTE ;
sans lui, UNKNOWN. ⚠️ Ne jamais faire passer un drapeau de vainqueur pour un
score. Le piège tenait à son invisibilité : trois issues justes, aucun log,
et la signature « tous les Under gagnent » ne se voit qu'en regardant la
colonne entière.
Gardien : `tests/test_totaux_tennis.py` (UNKNOWN sans décompte pour tennis et
mma, total et handicap ; issues justes avec les jeux ; PUSH sur la ligne
pile ; h2h inchangé même avec un décompte contraire ; rejeu des trois lignes
du ledger ; somme des `linescores` ; non-régression foot/basket).

### Le budget de scan allait aux ligues BAVARDES, pas aux mieux mesurées ; baseball retiré (2026-09-17, décision opérateur)

Décision opérateur chiffrée, pas une panne. Chiffres HORS TAXE (TAX_RATE=0,
décision opérateur — règle 11).

Ce qui a été mesuré, sur les recommandés JOUABLES post-A6 :

- **baseball** 14-16 (46,7 %) pour un point mort à 53 % → −3,56 u en mise
  plate. La perte est concentrée sur `totals_under` (5-11, −6,13 u) quand
  `totals_over` rapporte +2,70 u et le h2h est à plat (4-3, −0,13 u). Par
  ligue : MLB 13-16 (−4,23 u), KBO 1-0. Le fantôme baseball du 2026-08-04
  (48 paris, 42 % pour 56,5 % requis) avait été levé le 2026-09-01 avec une
  promesse écrite dans `run_engine.py` : « à réévaluer après 30 réglés
  post-CALIBRATION_EPOCH ». Les 30 étaient faits, et deux moteurs différents
  donnaient le même verdict.
- **foot Big 5** 25-5 (83 %), borne basse de Wilson 66 % pour un point mort à
  61 %, +10,17 u — le SEUL segment du livre dont la borne BASSE passe le
  point mort. Hors Big 5 : 29-20 (59 %), +1,11 u, rien de démontré. n=30, à
  relire à 60 réglés.

Ce qui coinçait, mécanique : le plafond d'un scan de fond vaut `allocation ×
créneaux dus/8 × BACKGROUND_SHARE` — 48 crédits au créneau de 19:11 le 17/09
pour 53 engagés. Les ligues peuplées en trop sont refusées, et l'ordre de
paiement était `populated.sort(key=nombre de matchs, reverse=True)` : MLB et
ses 9 matchs (2 crédits) passaient devant La Liga et ses 2 matchs (3
crédits). Le scan de 19:11 a ainsi sauté EPL, Bundesliga, Serie A et Ligue 1.
Dépense du baseball, mesurée : MLB payé dans 5 des 6 scans standard relus du
17/09, plus NPB et KBO au créneau de 06:11 → ~14 crédits sur les 53 engagés
(compteur `oddsapi_spent_day`), soit ~26 % de la dépense réelle pour ~15 % du
volume de signaux. Refus comptés sur les scans standard des 16 et 17/09
(motif « rythme ») : Libertadores 6, NFL 6, AFL 5, NCAAF 5, **La Liga 4**,
NPB 4, KBO 4, Brasileirão 3, Serie A 2, Bundesliga 2, Ligue 1 2, EPL 1.

Fait : les trois clés baseball quittent `SPORT_KEYS` et sont inscrites dans
`core.odds_api.LIGUES_RETIREES` avec date, motif et critère de réouverture ;
`SHADOW_SPORTS = {"baseball"}` EN PLUS, parce que les sources soft
(odds-api.io, Smarkets) peuvent encore présenter un match et qu'il
redeviendrait recommandable sans décision. Le fantôme a été choisi CONTRE
`RETIRED_SPORTS`, qui aurait effacé le baseball de toutes les vues
(`core/perf_view.py`) et caché la perte qu'on venait de mesurer. Rien n'est
supprimé : les 41 lignes réglées restent, le règlement continue (MLB
statsapi), les fenêtres favorables de `core/scan_windows.py` sont conservées
et annotées pour une réouverture. Et l'ordre de paiement suit désormais le
RANG DE FAMILLE dérivé de l'ordre de `SPORT_KEYS` (`DEBUTS_DE_FAMILLE`, huit
noms — pas une seconde liste de ligues), le volume ne départageant plus que
DANS une famille : la logique d'origine (un 422 coupe sur la ligue la moins
fournie) survit là où elle a du sens. Big 5 premier, coupes d'Europe ensuite.

⚠️ Le « trou de périmètre » soupçonné le soir même N'EN EST PAS UN, vérifié le
2026-09-17 : `run_engine._reglable` accepte TOUT le baseball au motif « MLB
statsapi », or statsapi ne couvre que la MLB, ESPN n'a AUCUN chemin KBO ni NPB
(`baseball/kbo` et `baseball/npb` rendent HTTP 400 — mesuré) et LiveScore est
limité au football (`_LS_SPORTS`). Mais TheSportsDB, lui, connaît la KBO :
les DEUX signaux KBO jamais émis (Hanwha–KT Wiz du 15/09, Lotte–SSG du 16/09)
sont réglés, le second à l'audit de 21:44 le 17/09 — « SETTLE thesportsdb |
Lotte Giants vs SSG Landers | 1-4 | Korean KBO League », par la voie de
RELANCE DES EXPIRÉS, ~36 h après le coup d'envoi. Le défaut réel est donc un
DÉLAI, pas une perte : la chaîne de premier choix saute TheSportsDB sous
contrainte de budget (« repli non tenté — fenêtre de repli dépassée »), et
c'est la relance des expirés qui finit le travail. Décision du 2026-09-17 :
on ne corrige pas — coût mesuré nul (2 signaux sur 2 réglés), et la garde
tient sa promesse. À rouvrir si un sport entre avec des ligues que même
TheSportsDB ne connaît pas.
⚠️ L'ordre de `SPORT_KEYS` est désormais PORTEUR — il décide où part le budget
quand le plafond refuse. La première place du Big 5 tient à une mesure à
n=30 : elle tombe si la mesure tombe.
Gardiens : `tests/test_ordre_de_depense.py` (priorité avant volume, volume
dans la famille, familles dérivées de l'ordre déclaré, aucune clé baseball,
lignes baseball toujours réglables, fenêtres conservées cohérentes avec les
retraits), `tests/test_shadow_mode.py`, `tests/test_odds_api_preflight.py`.

### Un audit réglait son unique éligible, puis se déclarait STÉRILE et sortait en échec (2026-09-17)

Symptôme : l'audit 35278342520 (21:44) sort en ÉCHEC avec « AUDIT STÉRILE —
0 réglé sur 1 éligibles », alerte Telegram partie, `meta.settlement_starved_at`
posé (donc purge retardée) — alors que le même run, quelques lignes de log
plus bas, avait réglé ce signal : « SETTLE thesportsdb | Lotte Giants vs SSG
Landers | 1-4 | Korean KBO League ». Le run avait fait son travail et
affirmait le contraire.

Cause : le verdict de stérilité se posait AVANT `_relancer_expires`, et sur
ses seuls compteurs frais. La chaîne de premier choix avait refusé
TheSportsDB à ce signal (`_tsdb_encore_utile`, fenêtre de repli dépassée —
comportement voulu, le budget TSDB est étroit), donc le règlement frais
échouait par POLITIQUE, pas par panne ; la relance, elle, a le droit d'y
aller, et l'a fait. La docstring de `_relancer_expires` disait « ni entrer
dans le contrat de fin, qui juge le settlement frais » : raisonnement juste
pour ses ÉCHECS, faux pour ses RÈGLEMENTS.

Fait : `_relancer_expires` rend son compte-rendu, le verdict et l'alerte sont
posés APRÈS elle, sur `regles_du_run = frais + signaux + ledger`. Un
règlement, d'où qu'il vienne, prouve que la chaîne de scores répond.

⚠️ ASYMÉTRIE VOULUE, et c'est tout le correctif : les ÉCHECS de la relance
restent hors du contrat. Son lot contient par construction des lignes que
personne ne peut régler (Kakkonen, Vtora Liga, U20 NSW…) ; les compter
peindrait chaque audit en rouge pour toujours. Un run qui ne règle RIEN reste
donc stérile : la leçon des 24-26 août (deux jours de vert avec les deux
quotas de recherche à terre) et celle du 06-09 (un fantôme seul n'est pas un
éligible) sont intactes.

VÉRIFIÉ AVANT DE LIVRER, sur les logs du 15 au 17/09 : pendant la panne ESPN,
la relance n'a rien réglé du tout — un seul `SETTLE` en trois jours, celui de
21:44. Ce correctif n'aurait donc PAS masqué la panne. Le trou théorique qui
reste — sources mortes ET émission fermée, donc plus aucun éligible frais
pendant 36 h — est couvert par l'alerte de CONTENU du scan (2026-09-10), pas
par ce contrat ; c'est écrit dans le chemin « rien de frais à régler ».
Gardiens : `tests/test_audit_priorite.py` (le scénario du 17/09 ; une ligne
de ledger réglée compte aussi ; les échecs de la relance ne sauvent rien ;
une relance muette ne casse pas l'audit), `tests/test_contrat_de_fin.py`
(câblage du total du run, verdict posé APRÈS la relance).

### On ne paie plus un sport qu'on ne sait pas régler : la boxe sort (2026-09-17)

`boxing_boxing` vivait dans `SPORT_KEYS` alors qu'ESPN n'a AUCUN chemin de
boxe — `boxing/boxing` rend HTTP 400, mesuré. Donc
`score_sources.sports_reglables()` excluait la boxe, donc `SpendPolicy`
refusait déjà de la payer : 0 signal de boxe émis depuis toujours, 0 crédit
dépensé, et un pré-vol gratuit brûlé à chaque scan (32 runs/jour). Le coût
était presque nul ; le mensonge de la liste, lui, est exactement ce que la
règle 6 interdit.

Fait : la clé rejoint `LIGUES_RETIREES` (date + raison), sa fenêtre favorable
est conservée et annotée, `odds_api.sports_payes()` dérive de `SPORT_KEYS`, et
un INVARIANT neuf rend la classe de bug impossible : `sports_payes() <=
sports_reglables()`. Un sport acheté sans voie de règlement est un crédit
perdu deux fois — on paie la cote, puis on ne saura jamais si le pari était
bon. Le test tombera le jour où une source de boxe apparaît : c'est voulu, il
dira alors de rouvrir la ligue.

CE QUI A ÉTÉ MESURÉ PUIS REFUSÉ le même jour, pour que la question ne revienne
pas :
- **Ajouter `mma/pfl` et `mma/bellator` à `_ESPN_PATHS`.** Les deux chemins
  EXISTENT chez ESPN (HTTP 200), et la clé `mma_mixed_martial_arts` est
  vendue « UFC/PFL/Bellator » — on croyait donc payer des cartes qu'on ne
  saurait pas régler. Mesure sur 7 jours (11→17/09) : UFC 18 combats sur
  2 cartes, **PFL 0, Bellator 0**. Et dans les scans du 16-17/09, pas une
  seule ligne payée `mma_mixed_martial_arts`, pas un seul refus « non
  réglable » en MMA, 1 seul signal MMA dans toute la base (« UFC Fight
  Night »). Deux requêtes ESPN de plus par jour pour zéro couverture
  mesurable : non.
- **Rebattre l'ordre des familles de dépense.** Mesuré par famille sur les
  recommandés jouables post-A6 : Big 5 25-5 (+10,17 u, DÉMONTRÉ), coupes
  d'Europe achetées n=6 (4-2, +1,90 u), Amérique du Sud achetée n≈4, Amérique
  du Nord n=0. Hors Big 5, tous les échantillons sont à n≈6 : rien ne
  distingue les familles 2, 3 et 4, donc les bouger serait du bruit. À
  relire à 60 réglés.
- **Allonger `SETTLEMENT_GRACE_H` (4 h) par sport.** Aucun dégât mesuré : le
  tennis règle 5/5, le baseball 42/43, et une tentative trop tôt ne coûte
  qu'un passage — l'audit repasse toutes les 3 h. On ne touche pas ce qui
  mesure juste.
- **Faire remonter la NFL.** Saison ouverte depuis le 2026-09-10
  (`SEASON_OPENS`), matchs présents, refusée 6 fois en deux jours par le
  plafond — et **0 signal NFL depuis toujours**. Aucune mesure ne justifie de
  lui donner la place d'une famille mesurée.

### Le tennis gagnait 70 % et son seuil montait : le cliquet des seuils et la dérive biaisée (2026-10-29)

Symptôme : `threshold_tennis` à 6,0 (le plafond dur), `threshold_seg_tennis_totals`
et `threshold_seg_soccer_spreads` aussi, `threshold_soccer` à 4,0. Le tennis est
passé d'environ 10 signaux par semaine à 1-4 depuis le 19/10, edge minimum émis
6,1 %. Il gagnait pourtant 26 sur 37 en zone (70 % [54 ; 83], point mort 55 %,
annoncé 59 %, z +1,45).

Mesure (ledger post-époque, daté par signal, 692 réglés dont 436 recommandés
en zone) : le moteur annonçait 58,4 % et réalisait 58,7 % (z +0,14), +18,9 u
pour +17,1 attendus. L'edge n'apporte rien au-delà de `sharp_prob` (z ≈ 0 dans
chaque bande). Presque tous les « motifs » de segment s'inversent entre la zone
et les fantômes (football sous 4 % : gagnant en zone, perdant en fantômes).

Deux causes, rejouées avec le vrai code sur le vrai ledger :
1. **Cliquet structurel.** `_decide_threshold` ajoutait +0,4 dès que la
   réussite CUMULÉE passait sous le point mort, et rejouait la décision à
   chaque ligne neuve. L'empreinte du 2026-09-15 ne bloquait que le même
   échantillon. La descente exigeait une preuve à 95 %. Simulé : un sport
   à +5 % d'edge réel finit au plafond dans 51 % des cas en 60 paris.
2. **Dérive biaisée.** La règle « dérive < −1 % sur ≥ 15 lignes → ↑ sans
   attendre le win-rate » a poussé le tennis (−1,45 %). Sur 617 clôtures, la
   dérive moyenne vaut −0,64 % (t −2,70) alors que les gagnés collent au prix
   d'ENTRÉE (329 pour 329,4 annoncés, 327,3 à la clôture ; log-loss 0,652
   contre 0,649). La clôture est le milieu arithmétique back/lay d'un
   exchange, non dévigé, et elle est comparée à un prix d'entrée venu d'une
   autre source : une part de la « dérive » est la fourchette. La corrélation
   entre la dérive et le résidu (résultat − annoncé) vaut r +0,076 (t +1,8).

Correctif (instruction opérateur du jour) :
- `_verdict_seuil` / `_cible_seuil` : un seuil devient une FONCTION de la
  preuve, sans mémoire. Il vaut le défaut, sauf perte prouvée (plafond dur)
  ou gain prouvé (défaut − 0,5). La preuve est le réalisé CONTRE L'ANNONCÉ
  (`calibration_stats`, |z| ≥ 1,96), ou Wilson contre le point mort.
- Les fantômes du même sport servent de contre-épreuve : s'ils contredisent
  (n ≥ 10), le motif n'est pas retenu ; s'ils vont dans le même sens, ils
  s'ajoutent à la preuve.
- `_mouvement_permis` : 20 réglés neufs entre deux mouvements. Les bases
  passent en `learning_bases_v2`, ce qui réévalue en un audit chaque seuil
  hérité.
- `_derive_excedent` : la dérive se lit contre la référence commune du
  ledger (−0,62 %) et ne sert plus que de frein à un abaissement (t ≤ −2).
- `_calibration_flag`, les pas `_STEP_UP`/`_STEP_DOWN` et `_CLV_STRONG`
  disparaissent.

Effet attendu au premier audit, rejoué à blanc : tous les verdicts sont
NEUTRES, donc tous les seuils hérités reviennent au défaut. Tennis 6,0 → 2,0,
football 4,0 → 1,2 (plancher effectif `EV_EDGE_FLOOR` 1,5), basket 2,5 → 1,5,
et les segments `soccer_spreads`, `soccer_totals` et `tennis_totals` retirés.
Les plafonds d'edge (football 6 %, basket 4 %) ne changent pas. Le volume
remonte : à relire, en zone, sur les réglés postérieurs au 2026-10-29.

Au passage, point 4 de la même mesure : quatre colonnes du ledger n'avaient
jamais reçu une valeur (`sharp_divergence_std`, `ai_confidence_score`,
`news_sentiment_score`, `bookmaker_adjustment_speed_seconds`), et
`consensus_score` vaut 100 partout. L'écart Pinnacle–exchange que
`_enrich_from_exchange` mesurait puis jetait part désormais avec le signal
(`sharp_divergence_pts`, sql/migrate_v10_22, appliquée AVANT le déploiement).
sql/migrate_v10_23 retire les quatre colonnes mortes, après déploiement, avec
une garde qui refuse si l'une d'elles a reçu une valeur.

Question annexe tranchée le même jour : une IA ferait-elle mieux ? En
walk-forward sur les 692 réglés (5 blocs, 416 prédits hors échantillon), une
régression logistique (log-loss 0,673) et un gradient boosting (0,698)
prédisent MOINS bien que `sharp_prob` seule (0,664). Filtrer les recommandés
avec eux retire des paris sans gain mesurable : +8,7 u et +7,8 u, contre
+10,0 u pour tout jouer. Il n'existe pas encore de motif fin à apprendre :
c'est la taille d'échantillon qui limite, pas l'intelligence de la règle.

À retenir : **un seuil qui se règle par pas et se rejoue à chaque ligne neuve
est une marche aléatoire à dérive montante** ; un seuil doit dépendre de la
preuve, jamais de sa propre valeur précédente. Et **une mesure biaisée de la
même façon pour tous les segments ne dit rien d'un segment** : la lire contre
sa moyenne commune. Gardiens : `tests/test_seuils_sans_cliquet.py`,
`tests/test_ecart_sharp.py`, `tests/test_incident_2026_09_15.py::TestCliquet`.

### Le seuil tennis décidé par l'opérateur, défait par l'audit trois semaines plus tard (2026-12-12)

Symptôme : « je n'ai pas beaucoup les signaux de nfl et hockey ainsi que
tennis ». Les logs de scan affichaient `tennis=2.00%` depuis le 12-07, alors
que l'opérateur avait fait poser `meta.threshold_tennis = 1.5` le 11-17.
`ops.py status` n'en disait rien : sa section « Seuils » est vide quand aucune
clé n'est posée.

Cause : la clé avait été posée À LA CIBLE du verdict du moment (« gain
prouvé » → défaut − 0,5). L'audit du 12-07 a rendu « neutre » — Wilson bas
56 % contre un point mort à 57 %, n=57 — et `_poser_ou_retirer` a retiré la
clé, comme prévu pour un seuil appris. Deux paris plus tard (12-12, n=59) le
verdict était de nouveau « gain », mais la règle des 20 réglés neufs gelait le
seuil à 2,0 jusqu'à ~77 réglés. Rien n'a dysfonctionné : une décision
opérateur avait été rangée là où vit un seuil APPRIS.

Mesure (247 scans standard, 11-18 → 12-12, paris distincts refusés sur leur
EV, meilleur EV vu) : tennis 451 refusés dont 0 entre 1,5 et 2,0 % ; hockey
439 dont 1 ; NFL 256 dont 0 au-dessus de 1,0 %. Le frein est le prix de 1xbet
(EV médian −3 à −5 %), pas la barre. Ce que vaut la tranche : envoyés à
1,5–2,0 % d'EV, tous sports, post-époque — 179-114, 61 % [IC95 55–66] pour un
point mort à 57 %, +15,3 u (n=293). Sous 1,5 %, les refus de justesse font
30-22, −2,9 u : le plancher `EV_EDGE_FLOOR` ne bouge pas.

Correctif (décision opérateur, « ok appliquer 1,5 ») : `SPORT_DEFAULTS` du
tennis et du hockey à 1,5 — le défaut, pas une clé meta. Un verdict neutre
retombe désormais sur 1,5 ; une perte prouvée remonte toujours seule à 6,0.

À retenir : **une clé `threshold_*` appartient au mécanisme, qui la retire dès
que son verdict change ; une décision opérateur sur un seuil se pose dans
`SPORT_DEFAULTS`**. Et pour connaître le seuil d'un sport, lire la ligne
`Dynamic thresholds` du log de scan, pas la table `meta` (vide quand le défaut
vaut) — en sachant qu'elle imprime la valeur CHARGÉE : le seuil appliqué est
`max(valeur, EV_EDGE_FLOOR)`, un `soccer=1.20%` ou un `tennis=1.00%` y valent
1,5. Effet de bord relevé à la relecture : la bande des refus de justesse suit
le seuil (tennis et hockey : 1,0–2,0 → 0,5–1,5 %), `ops.py justesse` additionne
les lignes d'avant et d'après.

Trouvé au passage, corrigé le même jour : `/ledger` affichait ses seuils depuis
une table recopiée à la main (`_DEFAULT_T` : football 2,5, tennis 1,8, NFL
2,0) quand le scan appliquait 1,5 — *Listes qui divergent*. La page lit
désormais `learning_layer.seuil_affiche` (défaut du moteur, borné au
plancher ; « hors scan » pour un sport retiré). Gardien :
`tests/test_seuils_decision_2026_12_12.py`.

### Audit général du 2026-10-29 : jumeaux sans date, retournement d'exchange, nul NFL, droits publics, taxe

Demande opérateur : « auditer le code, les principes, les mécanismes, les
procédures ». Méthode : contrôles de cohérence en base, re-règlement d'un
échantillon, contre-vérification entre deux sources, calculs vérifiés à la
main, conseillers Supabase, test de fumée du dashboard, relecture ciblée des
chemins qui décident d'un WIN/LOSS ou d'une émission.

**Ce qui tient** (mesuré, pas supposé) :
- Règlement reproductible : 247 sur 247 paris des 21 derniers jours re-réglés
  à l'identique (2 introuvables aujourd'hui).
- Scores ESPN et LiveScore concordants sur 150 matchs couverts par les deux.
- Dévig (3 méthodes), DNB, EV, Wilson, point mort et Kelly justes contre des
  valeurs calculées à la main.
- En base : aucun doublon actif, aucune cote ou probabilité aberrante, aucun
  edge au-dessus de MAX_EDGE, aucun CLV sans prix de clôture (règle 14),
  aucun signal actif oublié.
- Dashboard : toutes les routes, aucune fuite de gabarit, menus identiques.

**Défauts corrigés** :
1. **Jumeaux de ledger sans date** (`db._ledger_jumeau_reel`). La clé
   (match, sélection, marché) sur 6 jours de RÈGLEMENT confondait deux matchs
   différents entre les mêmes équipes, et le second résultat disparaissait.
   Deux cas mesurés : 10184 (Giants–Padres, 12/09 au soir, Over 7.5, WIN),
   avalé par 10162, le match de la veille ; 10072 (Dortmund–Villarreal senior,
   WIN), avalé par 10064, le U19 du matin. Correctif : coups d'envoi lus dans
   `signals`/`signals_archive`, fenêtre `match_reel.fenetre_jumeau_min`
   (celle de l'émission) ; heure inconnue → on écrit.
2. **`flip_exchange_prices`.** `row["2"]` levait sur une ligne d'exchange sans
   moneyline. Trois scans standard PAYÉS sont tombés le 09/10, un quatrième
   le 13/10 (`meta.scan_crash`). Le correctif du 10/10 n'avait protégé qu'un
   appelant (`odds_api._apparie`). La fonction perdait aussi `commence_time`,
   ce qui neutralisait, pour tout match tennis retourné, la clôture sur
   l'heure réelle et le contrôle « même match à 12 h ».
3. **Un sport faisait tomber le scan** (`harvester.fetch_matches`). Chaque
   sport est désormais isolé, et le run sort quand même en ÉCHEC à chacune de
   ses sorties (`run_engine._echouer_si_recolte_partielle`, motif dans
   `meta.scan_crash`).
4. **Nul en moneyline à deux issues réglé LOSS.** Le re-règlement l'a
   trouvé : 10963, Commanders–Giants 27-27, RECOMMANDÉ, 1xbet 1,72, au
   ledger en LOSS, alors qu'un nul rend la mise. Le côté d'un total se lit
   désormais dans `market_key`, et un libellé illisible donne UNKNOWN au lieu
   de LOSS.

**Corrigés le même jour en base, sur instruction opérateur (« corriger l'ensemble ») :**
- `sql/migrate_v10_25_corrections_audit.sql`, avec copie préalable de chaque
  valeur dans `meta.correction_archive_v10_25` :
  - `time_to_match_minutes` recalculé depuis la CRÉATION pour 66 lignes
    (signaux du 24/08 au 02/09, calculées depuis le dernier rafraîchissement
    avant le correctif du 03/09) ;
  - `is_shadow` aligné pour les 11 lignes que ce délai faux avait fait passer
    pour fantômes ; signal 9824 (émis à T-2h00) remis en zone ;
  - 10963 passé en PUSH (ledger et signal) ;
  - 10072 et 10184 réinsérés.
  Ledger : 1 357 → 1 359 lignes, plus aucun délai ni drapeau discordant.
- `v10_24` et `v10_26` : `anon` et `authenticated` n'ont plus que SELECT
  partout (TRUNCATE, écritures et séquences retirés, `meta` comprise) ; vues
  en `security_invoker` ; fonctions héritées non exécutables. Vérifié avec la
  clé anon : lecture 200, écriture 401, `demander_scan` opérationnel.
- `core/meta_retention.py` : l'audit retire les clés datées (`quota_*`,
  `oddsapi_demande_*`, `closing_causes_*`, `mesure_books_*`) de plus de
  60 jours. Les historiques relus par le code ne dépassent pas 7 jours.

**Principe — le constat qui pèse le plus** : sur les 436 recommandés
post-époque, l'EV annoncée vaut +3,9 % hors taxe et −5,2 % après la retenue
de 20 % sur les gains. Seuls 18 paris sur 436 avaient une espérance positive
pour l'opérateur, et le réalisé fait +18,9 u hors taxe contre −20,9 u après
taxe. Le plancher d'émission (`EV_EDGE_FLOOR` 1,5 %) est exprimé hors taxe,
alors qu'à cote 1,85 il faut environ +10 % d'EV hors taxe pour être neutre
après taxe. `TAX_RATE` reste une décision opérateur (règle 11) : rien n'a été
changé, le constat lui est remis.

À retenir : **une clé de dédoublonnage qui ignore le moment de l'événement
confond les événements répétés** ; **une correction posée chez UN appelant
laisse la cause vivante chez les autres** ; et **re-régler un échantillon
contre la chaîne de production** est le contrôle qui a trouvé le nul NFL.
Gardiens : `tests/test_ledger_jumeaux.py`, `tests/test_audit_general_2026_10_29.py`.

### Telegram simplifié : paris + encore jouables, résultats, bilan, alertes techniques, lundi (2026-10-29, décisions opérateur)

Demandes du jour, dans l'ordre : « mon Telegram est surchargé de données qui
me servent à rien, j'aspire à plus de simplicité » ; « les signaux à jouer,
les résultats après chaque audit, les gains/pertes du jour précédent, par
exemple 22/11 4 gagnés 1 perdu taux 80 %. Simple, lisible » ; puis « garde
les alertes de problèmes techniques et le rapport du lundi, mentionne
toujours les paris encore jouables ».

Ce qui part désormais :
1. **paris à jouer** (`run_engine._telegram_signals`) : match, heure,
   sélection @ cote, book, et l'avertissement « hors 1xbet » — plus de valeur,
   de favori ni de tranche ;
2. **paris encore jouables**, TOUJOURS, en fin du message des paris et du
   message des résultats (`core/telegram_bilan.section_encore_jouables`).
   Un scan standard sans nouveau pari les rappelle ; s'il n'y a ni l'un ni
   l'autre, rien ne part. **Depuis le 2026-10-31, le NOMBRE seul**
   (« ⏳ Encore jouables : N ») : la liste détaillée — jusqu'à 25 lignes
   répétées à chaque scan et chaque audit, 26 paris le samedi 31/10 —
   surchargeait le message (« donner nombre mais pas détails ») ;
3. **résultats** de chaque audit (`annoncer_resultats`), ✅ ❌ ↩️ ;
4. **bilan de la veille** (`annoncer_bilan_veille`), au premier audit à partir
   de 06:00 UTC, une seule fois par jour (`meta.bilan_veille`, envoi raté =
   retenté). Il est placé dans l'AUDIT et non dans `reports.yml`, dont les
   déclenchements sont irréguliers et parfois doublés (01:31 et 01:33 le
   28/10) et qui n'a qu'une clé en lecture ;
5. **alertes techniques** (`run_engine._journaliser_alerte` : journal ET
   Telegram ; audit stérile ; `run_rapport` réduit à moteur muet, créneau
   standard non servi et base injoignable) ;
6. **rapport du lundi** (inchangé).

Ne partent plus : le digest 🆕/⏳ toutes les 2 h (il doublait le scan), le
résumé d'apprentissage quotidien, « N matchs analysés · écartés ».

Le « taux » nu du bilan est une exception VOULUE à la règle 7, pour ce seul
message : l'opérateur l'a demandé tel quel. Les analyses gardent Wilson.

Défaut trouvé en vérifiant le scan de 13:10 : l'alerte « pool OddsAPI sous
20 % » partait en Markdown, et le « _ » de `core/scan_windows` ouvrait un
italique jamais fermé. Telegram l'a refusée (HTTP 400 « can't parse
entities ») le 28/10 puis le 29/10 : elle n'a JAMAIS été reçue, alors que
l'horodatage de déduplication était posé. `run_engine._telegram` renvoie
désormais tout refus de mise en forme en texte brut.

Gardiens : `tests/test_telegram_format.py`, `tests/test_rapport_alertes.py`,
`tests/test_engine_circuit_breaker.py::test_une_alerte_technique_part_sur_telegram`.
`tests/test_telegram_format.py::TestMarkdownRefuse`.

Autre défaut, trouvé en vérifiant l'audit de 13:40 : un audit SANS pari en
attente sortait avant la couche d'apprentissage et la purge de `meta`. Le
seuil corrigé à midi (règle sans cliquet) restait donc non appliqué jusqu'au
prochain audit qui avait quelque chose à régler, et rien n'avait été appris
depuis 04:31. `audit_engine._apprendre_et_entretenir` tourne désormais à
chaque audit, vide compris
(`tests/test_audit_general_2026_10_29.py::TestRetentionMeta::test_un_audit_vide_apprend_aussi`).

### Le rapport hebdo dépassait 4096 caractères : refusé en bloc deux lundis de suite (2026-11-10)

L'opérateur ne recevait plus le rapport du lundi. Le job `hebdo` de
`reports.yml` sortait bien en ÉCHEC (c'est le correctif du 2026-09-15 qui le
rend rouge), mais rien ne le signalait ailleurs que dans l'onglet Actions :
trouvé le 10/11 en répondant à « comment se porte predator ».

Cause : `scripts/weekly_report._send` envoyait le rapport en UN message.
Telegram refuse au-delà de 4096 caractères (HTTP 400 « Bad Request: message
is too long ») ; le repli en texte brut ne couvre que le refus de mise en
forme (« parse entities »), donc l'envoi rendait False d'emblée. Le rapport
a grossi section après section (par ligue, frontière jouable, bande de cote,
causes de non-capture) sans que rien ne mesure sa longueur.

MESURÉ le 2026-11-10 dans les logs : run 41485717155 (02/11 16:52) —
5 432 caractères, refusé ; run 42662707525 (09/11 17:14) — 5 703
caractères, refusé. Le texte du 09/11, rejoué dans `_decouper`, part en
deux messages de 2 879 et 2 821 caractères, aucune ligne perdue.

Fait : `_decouper` coupe ENTRE deux sections (ligne vide), à défaut entre
deux lignes, à 3 800 caractères — la marge de `run_engine._telegram_signals`.
`_send` envoie chaque morceau ; un seul refus rend False et le job échoue.
PAS fait : raccourcir le rapport. L'opérateur a demandé de le garder tel quel
(2026-10-29, « garde le rapport du lundi ») ; retirer des sections reste sa
décision.

Vu dans le même log, SANS effet mesuré : « permission denied for table
signals_archive » dans `_dater_par_signal`. La clé de lecture du job n'a pas
de droit sur l'archive (voulu, `sql/migrate_v10_11_rls_signals_archive.sql`).
Sur les 1 000 lignes de ledger lues par le rapport, 999 se datent dans
`signals`, 0 dans l'archive seule, 1 est introuvable : c'est cette dernière
qui déclenche la lecture refusée. Rien à corriger tant que l'archive ne porte
aucun signal du ledger lu.

⚠️ Toute section ajoutée au rapport allonge un message : c'est le découpage
qui absorbe, pas une limite à surveiller à la main.

Gardiens : `tests/test_hebdo_decoupage.py::TestDecouper`,
`tests/test_hebdo_decoupage.py::TestEnvoi`.

### Tennis et hockey : seuls les tableaux ATP/WTA et la NHL étaient réglables (2026-11-10, décision opérateur)

Demande du jour : « pourquoi le tennis est très pauvre en signaux ainsi que
le hockey ? », puis « inclus les autres ligues de tennis et de hockey »
(règle 11 : instruction explicite). Elle LÈVE, pour ces deux sports, la
consigne du 2026-10-08 de ne plus chercher à couvrir Challengers et ligues
mineures.

Cause du volume faible : `run_engine._reglable` ne connaît qu'ESPN, qui ne
liste que `tennis/atp`, `tennis/wta` et `hockey/nhl`. LiveScore, qui admet
déjà au périmètre et règle le football qu'ESPN ne couvre pas, n'était câblé
que pour le football (`_LS_SPORTS`). Tout Challenger et toute ligue de hockey
hors NHL sortait « NON RÉGLABLE — ligue non couverte », avec un prix 1xbet et
un prix d'exchange en main.

MESURÉ le 2026-11-10 :
- quatre scans standard (runs 42766722266, 42788471164, 42805273066,
  42822076995) : 34 matchs distincts écartés, 27 de tennis (Challengers
  d'Orléans, Knoxville, Lima, Hersonissos) et 7 de hockey (6 AHL,
  1 Hockeyallsvenskan). LiveScore (journées des 09, 10 et 11/11) les connaît
  TOUS, 27/27 et 7/7, avec l'appariement strict du dépôt ;
- règlement rejoué sur les matchs terminés des 09 et 10/11 : 83 de tennis et
  13 de hockey réglés, 0 écart avec le vainqueur que LiveScore déclare ;
  abandon (« Ret. »), forfait (« W.O. »), annulé, en cours, à venir : rien
  de réglé ;
- contrôle indépendant contre ESPN sur les matchs que les deux couvrent :
  18/18 identiques — 6 NHL, dont une prolongation (Calgary 4-3) et une
  séance de tirs au but (San Jose 3-2), et 12 de tennis, jeux compris
  (Sabalenka–Muchova 14-11) ;
- `ops.py chaine` avant/après, même heure : tennis 2 → 11 matchs
  exploitables sur 49, hockey 7 → 14 sur 43.

Fait (`core/score_sources`) : `_LS_SPORTS` porte tennis et hockey ;
`_ls_issue` lit l'issue par sport — tennis sur « FT » seul, vainqueur par
sets en drapeau 1-0 et JEUX en `decompte` (c'est lui qui règle un total) ;
hockey sur le score final, prolongation et tirs au but compris ; football
inchangé. `_ls_sens` accepte l'ordre inverse au tennis seulement et refuse
un double. Budget LiveScore 120 → 300 requêtes/jour (62 mesurées le 09/11
pour le football seul). `ops.py chaine` passe désormais par
`_filtrer_perimetre` : il n'appelait que `_reglable` et sous-comptait ce
qu'un scan garde.

PAS fait, et pourquoi : l'ITF (aucun prix sharp, absente de LiveScore) et la
KHL (absente de LiveScore) restent hors d'atteinte ; un match de tennis
inachevé ne se règle pas — pas de chemin « annulé », il reste à trancher à
la main ; aucun seuil ni aucune porte n'a bougé (règle 10).

⚠️ Ce que ça ne promet pas : sur les 11 matchs de tennis et les 7 de hockey
ajoutés ce jour-là, 1xbet était SOUS le prix sharp des deux côtés (AHL
1,83/1,86 contre 2,01/2,08). Plus de matchs évalués, pas forcément plus de
signaux. Revue du segment le 2026-12-10 (critère dans le commentaire de
`_LS_SPORTS`) ; interrupteur général inchangé : `meta.perimetre_livescore`.

Gardiens : `tests/test_livescore_tennis_hockey.py`.

### Deux surnoms de la NBA ont fait entrer un match universitaire : ESPN publie « Bulls » et « Hawks » nus (2026-11-13)

Symptôme : quatre audits de suite en échec le 2026-11-12 (11:49 → 20:26 UTC),
« RUN STÉRILE — 1 règlement éligible, AUCUN abouti ». Le signal 12558,
« South Florida Bulls vs Saint Josephs Hawks » (basket universitaire,
odds-api.io « USA - NCAA »), émis en RECOMMANDÉ le 11-11 à 15:28, ne se
réglait nulle part ; clos sans score le 11-13 à 08:31.

Cause : `core.score_sources._meme_equipe` essayait TOUS les libellés d'un
compétiteur ESPN, dont `name` (le surnom nu, « Bulls ») et `location` (la
ville nue). `strict_team_match` accepte le containment : « bulls » est dans
« south florida bulls », « hawks » dans « saint josephs hawks ». Le
scoreboard NBA listait « Atlanta Hawks at Chicago Bulls » le 11-14, dans la
fenêtre du run : la garde « deux camps hors football » de `_reglable`
(2026-10-01, Havirov Panthers) passait — sur DEUX homonymes. La règle des
restes n'y pouvait rien, le containment rend True avant elle.

MESURÉ le 2026-11-13 :
- rejeu de `fixture_connue` sur le calendrier ESPN réel du 11-11 au 11-14 :
  admis avant, refusé après, à l'émission comme au règlement ;
- les runs 43277077325 et 43300265731 (audits de 18:10 et 20:26) : 12558
  seul éligible, « No score yet », sortie en échec ;
- rejeu ancien / nouveau sur les 153 matchs hors football émis depuis le
  2026-09-01 que l'ancien appariait (70 requêtes ESPN) : 152 inchangés, 1
  refusé — « Connecticut Huskies vs Syracuse Orange » du 10-03, qu'ESPN
  nomme « UConn Huskies » (football universitaire, ligue retirée le 10-06,
  ligne déjà réglée) ;
- football : 0 compétiteur « franchise » sur 12 438 lus (15 jours de
  `soccer/all`), 197 matchs rejoués, 0 écart.

Fait : quand ESPN nomme l'équipe « <ville> <surnom> » (structure lue dans
SA réponse, aucune liste — règle 6), une forme courte ne vaut que si ce qui
reste du nom du signal ne contredit pas l'autre moitié du nom entier
(`_contredit` : restes pleins, plus de 3 lettres, ressemblance < 0,60). Le
nom entier d'une franchise se compare toujours avec la règle des restes.
La règle ne fait que REFUSER, et vaut pour l'émission ET le règlement.

PAS fait, et pourquoi : aucun motif « ncaa » posé dans
`meta.perimetre_ligues_exclues` — le basket universitaire n'a pas de source
de scores (ESPN `basketball/nba` et `wnba` seulement, LiveScore sans
basket), il retombe donc seul en « ligue non couverte » ; l'exclure par
libellé serait une décision de périmètre (règle 11). « UConn » n'a pas reçu
d'alias : la ligue est retirée.

⚠️ Le risque couvert au passage, NON observé en base : le règlement lisait
les mêmes surnoms. Un match d'AHL (admise via LiveScore le 2026-11-10 —
« Texas Stars vs Iowa Wild », « Belleville Senators », « Providence
Bruins ») joué le même jour que Dallas–Minnesota en NHL aurait pris le
score de la NHL ; « New York Giants » s'appariait aux Jets par la ville, et
la ville « LA » à tout nom contenant « la » (« Atlanta », « Lakers »).
⚠️ Les faux événements ESPN des tests ne portaient que `displayName` : la
panne n'y était pas reproductible. Un test d'appariement ESPN se construit
avec `name` et `location`, comme la vraie réponse.

Le même jour, sans rapport de cause : signal 12600 (Mount Pleasant FC vs
Portmore United, Jamaïque) REPORTÉ (LiveScore « postp. », absent des trois
jours suivants), audit de 11:32 stérile (run 43417924436). Réglé PUSH à la
main sur instruction opérateur, comme le 10927 du 2026-10-11 : il n'existe
toujours aucun chemin « reporté / abandonné » dans le règlement.

Gardien : `tests/test_homonymes_franchise.py`.

### La recherche web d'Ollama est devenue payante : remplacée par 365scores (2026-11-13, décision opérateur)

Symptôme : `score_sources[web_search_results]: HTTP Error 402: Payment
Required` aux audits de 08:30 et 11:32 UTC (run 43417924436). L'étage de
dernier recours du 2026-09-24 ne rendait plus rien.

Cause : sondée en direct avec la clé de `app_secrets`, l'API répond « Add
usage credits to use web search, or subscribe ». La clé est valide ; le
palier gratuit de `/api/web_search` n'existe plus.

DÉCISION OPÉRATEUR (règle 11) : « retirer ollama, le remplacer par solution
gratuite ». Retirés : `result_from_web`, la lecture de titres, les portes
`web_ok` / `_web_encore_utile` / `ligue_a_elimination`, la clé
`OLLAMA_SEARCH_KEY` (plus lue par aucun code ; encore dans `app_secrets`,
à supprimer par l'opérateur : `ops.py supabase secrets del`). Le fournisseur IA
`ollama_cloud` du routeur n'est PAS concerné : autre clé, autre usage.

MESURÉ le 2026-11-13, avant d'écrire :
- DuckDuckGo HTML : HTTP 202, défi anti-robot depuis une IP de datacenter —
  écarté ;
- 365scores (`webws.365scores.com`, l'API de son site, sans clé) : une
  journée de football par requête, 129 à 793 matchs selon le jour ;
- contre LiveScore sur les 07, 08, 11 et 12/11 : 1 131 matchs « FT »
  retrouvés « Ended », 1 129 scores identiques ; les 17 « AET » / « AP »
  sont tous « After ET » / « After Penalties », jamais « Ended » ;
- les 2 écarts : Montañeses–Los Cabos (2-1 ici, 2-0 chez LiveScore, source
  juste inconnue) et un faux appariement de noms voisins (« Kalamaria » /
  « Kalamata ») — le vrai match était rangé à l'envers chez 365scores ;
- les 32 lignes de football du ledger sans issue depuis août : 22 « Ended »
  à candidat unique, 10 absentes. Toutes les 22 sont des fantômes ; la
  porte « recommandés ≥ 12 h » de l'étage web n'en aurait ouvert aucune —
  0 recommandé de football sans issue depuis le 2026-10-10.

Fait : `result_from_365scores`, football seul, statut « Ended » seul, deux
camps dans l'ordre, candidat unique ; placé APRÈS LiveScore et avant
TheSportsDB, ouvert aux fantômes et à la relance des expirés (source
structurée à la journée, comme LiveScore — la porte de l'étage web tenait à
son budget de 20 req/j). Budget `SCORES365_DAILY_BUDGET` = 200 req/j.

PAS fait, et pourquoi : le périmètre d'émission ne s'élargit pas à ce que
365scores connaît (décision opérateur, règle 11) ; aucun autre sport câblé
(rien mesuré) ; « Final Result Only » et « Awarded » refusés faute de
savoir ce qu'ils portent.

⚠️ NON MESURÉ à l'entrée : la joignabilité depuis les runners GitHub (la
sonde vient d'un Codespace). À lire dans le premier audit : « SETTLE
365scores | » ou un WARNING `score_sources[scores365_results]`.
⚠️ Source unique sur ce qu'elle règle : elle ne parle que quand ESPN et
LiveScore se taisent, personne ne la recoupe. D'où le critère de retrait —
revue le 2026-12-13 : sortie si une issue est contredite, si rien n'a été
réglé en un mois, ou si les runners ne la joignent pas.
⚠️ Les 22 lignes anciennes vont se régler au fil des relances (6 par
audit) : ce sont des fantômes d'août et septembre, à séparer de toute
statistique récente.

Gardien : `tests/test_scores365.py`.

## Couche IA

Le paysage des paliers gratuits change tous les mois. Rien de ce qui suit
n'est stable, et c'est le fait le plus important de cette section.

### La couche IA retirée : plus aucun consommateur depuis septembre (2026-12-13)

Ce qu'elle était : `core/ai_router.py` (registre de 9 fournisseurs gratuits,
lanes, disjoncteur, budgets) et sa façade `core/ai_search.py`.

Pourquoi elle n'avait plus de consommateur : le règlement est déterministe
depuis le 2026-09-02 (Groq/Tavily supprimés), aucun pool de CI ne transmet
de clé IA depuis le 2026-09-10, Wiz est refait sans IA le 2026-12-04. Il ne
restait que `ops.py ai`, une section « santé IA » du rapport hebdo (vide :
aucun fournisseur configuré dans le job) et la liste `AI_KEYS` de
`scripts/ci_env.py`, qui ne servait qu'à son propre gardien.

Retiré sur ordre de l'opérateur (« retire l'IA ») : les deux modules et leurs
tests, `ops.py ai`, `ops.py secrets-push` (il ne poussait que les clés IA),
la section santé IA de l'hebdo, `AI_KEYS`/`COMPANIONS` de `ci_env.py`, la
section 4 de `.env.example`, `.claude/rules/ai_router.md`, l'exemption du
hook `guard_ai_models.sh` (qui refuse toujours les noms de modèles).

Reste à faire PAR L'OPÉRATEUR : supprimer les secrets IA devenus inertes
(GitHub, Vercel, `app_secrets`) — `GEMINI_API_KEY`, `NEBIUS_API_KEY`,
`OPENROUTER_API_KEY`, `NVIDIA_NIM_API_KEY`, `OVH_AI_API_KEY`,
`OLLAMA_API_KEY`, `COHERE_API_KEY`, `MODELSCOPE_API_KEY`, `MISTRAL_API_KEY`,
`OLLAMA_SEARCH_KEY` ; et, en base, les lignes `meta` `ai_health_*`,
`ai_cache_*`, `quota_ai_*` que plus rien ne lit. Aucun secret n'a été supprimé ici.

⛔ Ne pas la réintroduire sans instruction NOMMÉE de l'opérateur. Gardien :
`tests/test_ia_retiree.py`.

### Couche IA : registre, lanes, disjoncteur (mission 4, 2026-08-22)

(mission 4, 2026-08-22) : `core/ai_router.py` = registre +
lanes (FILTER/ANALYZE/TRANSLATE_CJK/SEARCH_READ/SETTLEMENT) + disjoncteur
(3 échecs → 30 min) + découverte des catalogues au démarrage du run.
NE JAMAIS coder un nom de modèle en dur hors du registre : le paysage gratuit
churne chaque mois. SEUL mort prouvé : GitHub Models (410, corps nommant le
retrait) ; aussi mort : `meta-llama/llama-3.3-70b-instruct:free` (retiré du
catalogue :free OpenRouter — le repli était mort en silence) ; et depuis le
2026-08-26 `llama-3.3-70b-versatile` + `llama-3.1-8b-instant`, DISPARUS du
catalogue Groq (14 modèles, plus aucun llama de génération). Groq tourne
désormais sur `qwen/qwen3.8-27b` — le SEUL instruct du nouveau catalogue :
les `openai/gpt-oss-*` sont des modèles de RAISONNEMENT qui rendent un
contenu VIDE sous les plafonds serrés du pipeline (max_tokens=80 pour un
alias), ils restent en repli pour les appels à 2048. Corollaire : le palier
`tier` de `ai_complete` ne réordonne PLUS les modèles (il ne choisit que la
lane du repli) — inverser remettrait un modèle de raisonnement en tête.
⚠️ Cette panne-là a coûté cher parce que `ai_search.py` portait TROIS copies
à la main des modèles Groq et appelait Groq EN DIRECT : le routeur écartait
Groq proprement pendant que le vrai chemin d'appel tapait un modèle mort en
404, avec backoff, jusqu'au timeout global de 540 s qui tuait le Deep Scan
du matin. Les listes sont maintenant DÉRIVÉES (`ai_search._groq_models`) et
gardées par `tests/test_ai_router.py::TestAucunModeleEnDurHorsDuRegistre`,
qui refuse tout littéral de modèle du registre ailleurs que dans
`ai_router.py` (vérifié sur l'AST : un commentaire a le droit de nommer un
modèle mort pour raconter pourquoi il l'est).
⚠️ JAMAIS DORMIR DANS LE MOTEUR SUR UN 429-MINUTE GROQ (2026-08-26, run
Guerrilla 32990495899) : une 4e org neuve (`GROQ_API_KEY_5`) répondait à la
limite par minute, l'ancien backoff dormait 20 s puis 40 s à chaque
recherche Oracle, jusqu'au timeout global de 540 s — exit 1, ZÉRO signal,
là où trois clés MORTES en émettaient 12. Une clé vivante mais bridée
faisait pire qu'une clé morte. Désormais `_groq_cooldown_until` : la clé
passe en cooldown (délai lu dans la réponse, borné 5-60 s) et la main est
rendue tout de suite ; gardé par
`tests/test_settlement.py::test_un_429_minute_groq_ne_dort_plus_dans_le_moteur`.
⚠️ Cerebras avait été retiré À TORT sur un 403 SANS CLÉ : un 401/403 sans clé
ne prouve JAMAIS qu'un palier a fermé, il faut une clé INVALIDE pour trancher
(Cerebras rend alors 401 wrong_api_key). Rétabli au registre.
`ai_search.py` délègue au routeur ; Mistral y est ENTRÉ le 2026-08-26.
Réserve settlement gardée EN NÉGATIF (les autres lanes sont amputées, elles
n'y accèdent jamais) — leçon du 2026-08-02. Un compte par fournisseur ;
`terms_flag` (non_commercial/evaluation) = exclu de la production par défaut.
Zéro fournisseur configuré n'alerte PAS (sinon spam Telegram en mode REPRICE).
RÉPARTITION 24h : `lane_providers(balanced=True)` trie par budget RESTANT, pas
par ordre du registre — sinon le 1er fournisseur est drainé pendant que les
autres restent intacts (mesuré : 240 appels tous sur Groq → 42 après). Ordre du
registre = départage à égalité seulement. `ai_complete` interroge le ROUTEUR
AVANT Groq (Groq = seul à porter compound-mini/recherche web, quota irremplaçable) ;
`ai_search_complete` garde l'ordre inverse. Budget Groq = 160 req/j, dérivé de
son TPD 100k et non d'un nombre de requêtes inventé.
Un catalogue lisible ne prouve RIEN : Cerebras/SambaNova/Chutes rendent 200 sur
/models et 402 à l'inférence ; Scaleway rend 429 quota-zéro. `ops.py ai` fait le
vrai appel — c'est le seul diagnostic qui tranche.

### Wiz refait le 2026-12-04 — un avis indépendant, sans IA, et deux mesures qui lui ôtent presque tout son poids

DEMANDE DE L'OPÉRATEUR : un « agent de pronostic » qui, à chaque pari envoyé,
étudie ses chances indépendamment (résultats récents, statistiques, absents,
pronostics tiers) et pose une couleur verte, jaune ou rouge. Puis : « refais
la page wiz améliorée » (la règle dure n°8 — « ne pas réintroduire Wiz » —
est LEVÉE par cette instruction), « gratuit », « il me donne seulement la
couleur, mais il doit avoir lui-même les arguments », couleur sur le
dashboard seul (Telegram inchangé), « des API qui font le travail ». Son
exemple : « Manchester City a eu une mauvaise série, les signaux émis n'en
tenaient pas compte, ça a engendré des pertes ».

POURQUOI L'ANCIEN WIZ EST MORT (section suivante) : des sources sans faits
(titres de presse) lues par des IA gratuites défaillantes — 79 études sur 79
« indisponible ». Le nouveau ne dépend d'AUCUNE IA : des API qui rendent des
faits structurés, une règle écrite.

MESURÉ AVANT DE CONSTRUIRE, le 2026-12-04, six saisons, 16 championnats,
~57 000 matchs (football-data.co.uk, `scripts/etude_forme.py`, rejouable) :

1. **La forme est déjà dans le prix.** Parier SUR une équipe en mauvaise
   série (≤ 4 points sur 5 matchs) gagne 30,7 % contre 30,1 % annoncés par
   la clôture Pinnacle (n = 20 494, δ +0,034, z +2,1) ; le favori en méforme
   47,4 % contre 46,2 % ; au handicap +2,5 points, 5 saisons sur 5. Betfair :
   même sens, non significatif. Fenêtre de 10 matchs : zéro. Les séries de
   buts n'apportent rien non plus. Le cas Manchester City, en base : 13 paris
   envoyés sur ses matchs depuis septembre (8-4-1), dont 2 SUR City, perdus —
   deux paris, pas une preuve. DÉCISION OPÉRATEUR : « continuer, forme
   neutre » — la forme est notée, elle ne pèse rien.
2. **Un modèle de buts qui s'écarte du prix a tort.** Modèle maison (buts
   marqués et encaissés par match de la saison, Poisson, avantage du terrain
   mesuré ×1,114 / ×0,886) : là où il est plus SCEPTIQUE que la clôture de
   10 points, le camp gagne PLUS que prévu (62,7 % contre 61,0 %, δ +0,079,
   z +3,6, 14 saisons sur 15) ; là où il est plus confiant, moins (δ −0,076,
   z −2,9). Même sens chez Betfair et sur le Plus de 2,5 (δ +0,129, z +2,6
   quand il doute). Un écart modèle/prix désigne l'erreur du modèle : un
   rouge posé là-dessus aurait écarté des favoris qui gagnent plus que prévu.
   Donc AUCUN modèle maison, et le pronostic d'un modèle tiers ne décide
   jamais seul.

CE QUI A ÉTÉ CONSTRUIT (`core/constants.py`, bloc Wiz, porte la règle) :
- `core/wiz_sources.py` — faits lus chez ESPN (forme, bilan : le scoreboard
  du jour, aucune fiche par match), 365scores (absents avec leur poids dans
  l'équipe, votes du public), LiveScore (seconde liste d'absents) et Bzzoiro
  Sports Data, source NOUVELLE (pronostic d'un modèle tiers, clé gratuite en
  base ; sans clé, Wiz tourne sans). Compteurs `wiz_*` propres : Wiz lit les
  mêmes sites que le règlement et ne lui prend pas une requête.
- `core/wiz_engine.py` — pur. Modèle tiers : pèse 1 à 5 points d'écart du
  prix, jamais plus. Absents : 2 titulaires habituels de plus dans un camp,
  vus par DEUX sources, pèsent 1 ; 4 pèsent 2. Forme, bilan, votes : 0.
  Score ≥ +2 vert, ≤ −2 rouge, sinon jaune ; aucune famille décisive lue →
  PAS de couleur, le pari sera réétudié.
- `run_wiz.py` + job `wiz` de `closing_line.yml` (hors du verrou d'écriture
  des paris, `continue-on-error`, Supabase seul) — écrit `wiz_avis`
  (`sql/migrate_v10_27_wiz_avis.sql`), une couleur posée est figée.
- `ops.py wiz` (la mesure) et `ops.py wiz essai` (à blanc).
- Dashboard (`core/wiz_view.py`, léger : l'affichage n'importe pas le moteur,
  donc pas le règlement) — une pastille par pari sur l'accueil, la couleur
  et un titre court en `title=`, lue par `_poser_wiz` sous son PROPRE
  try/except (table absente = accueil intact, sans pastille) ; page `/wiz`
  sobre : réussite par couleur avec Wilson et point mort, paris étudiés,
  arguments dépliables. Menu à quatre entrées. Rien dans `/api/signals`,
  rien dans Telegram. Gardien : `tests/test_wiz_dashboard.py`.

RELECTURE INDÉPENDANTE avant fusion (même jour) — aucun défaut qui touche
le pipeline, mais trois façons de FIGER un avis rendu sur du vide, corrigées :
- LiveScore n'envoie pas de bloc d'absents (`IS`) tant que la composition
  n'est pas publiée (mesuré : Galatasaray–Rizespor, les deux camps réduits à
  `Ps` + `Tnb`). Lu comme une liste vide, il « recoupait » zéro absent,
  donnait un jaune, et le jaune était figé. Un bloc absent n'est plus zéro
  absent : pas de recoupement, pas de couleur, pari réétudié.
- Un modèle lu seul donnait un jaune figé ; les absents lus au run suivant
  ne coloraient plus rien. Sur un pari qui a un camp, pas d'avis sans les
  absents lus des deux sources.
- Une source qui pèse muette UNE fois : la couleur n'est plus posée tant
  qu'il reste un essai avant le coup d'envoi (`run_wiz.a_figer`).
Et, dans le même correctif : plus aucune requête passé le budget de 3 min
(il n'était vérifié qu'entre deux matchs) et étape coupée à 5 min — le
groupe `predator-closing-line` est rendu bien avant le run suivant (un run
toutes les 20 min, 12 à 22 s chacun, mesuré) ; budgets de Wiz jamais
au-dessus de ceux du règlement sur le même site (le site voit la somme) ;
faits bruts (noms des absents, votes) dans une colonne `faits` que la clé
publique ne lit pas ; deux joueurs de même nom de famille ne se recoupent
plus (Bernardo Silva / Thiago Silva).

PREMIER PASSAGE EN PRODUCTION (2026-12-04, 13:51 UTC) — 5 matchs, 6 avis
écrits, les quatre sources jointes depuis les runners. Trois paris à camp
sur six restaient sans couleur, LiveScore sans bloc d'absents (`IS`).
- UNE HYPOTHÈSE ÉCRITE COMME UN FAIT. La relecture du matin disait « le
  bloc vient avec la composition » — déduit d'UNE fiche. J'ai d'abord
  corrigé la relance sur cette foi (relire la dernière heure à chaque run),
  puis MESURÉ, 34 fiches lues : le bloc n'existe que dans les grands
  championnats (Premier League, Championship, LaLiga, Serie A, Bundesliga,
  Ligue 1, Eredivisie), où il est publié des heures avant ; ailleurs il
  n'arrive jamais, composition sortie ou match en cours (Galatasaray à
  T-11 min : 22 joueurs listés, pas de bloc ; trois relances de dernière
  heure, trois fois `pas_publie`). Conséquence dite à l'opérateur : hors
  grands championnats, un pari sur une équipe n'aura PAS de couleur.
- La relance garde ce qui tient sans l'hypothèse : une grille de 3 h ne
  vise pas un coup d'envoi (Galatasaray, étudié à 13:51:16, run de 16:50 à
  30 s des 3 h, suivant après le match) → UN dernier essai dans la dernière
  heure, et un à chaque run seulement si une source qui pèse était muette
  (`run_wiz.essai_du`).
- Dans un grand championnat, LiveScore omet le bloc du camp sans absent
  (Telstar–Groningen). Ce camp ne bloque plus si 365scores n'y signale
  personne : il n'y a rien à confirmer (`wiz_sources.recouper`).
- Deux lectures trompeuses : « introuvable » pour un match TROUVÉ sans
  absents publiés (le règlement le trouvait : `ops.py noms`) → état
  `pas_publie` ; et `ops.py wiz` comptait les paris CRÉÉS depuis le premier
  avis (« 0 envoyé, 3 colorés ») au lieu de ceux dont le match restait à
  venir.
RÈGLE : ce qu'une source publie, et QUAND, se mesure sur plusieurs ligues
et plusieurs heures avant d'entrer dans une docstring ou dans un texte
montré à l'opérateur. Gardiens : `tests/test_wiz_run.py`,
`tests/test_wiz_sources.py`.

LA PAGE N'ÉTAIT PAS LISIBLE (même jour, capture de l'opérateur : « je ne
comprends rien à ceci ») — les arguments sortaient en abrégé de moteur
(« Absents titulaires 2 · adverse 0 (1 source) », « Forme 2-0-3 »), en
chasse fixe de 10 px, sans dire à quelle équipe va quel chiffre ni si le
fait compte. La règle du dashboard sobre, appliquée telle quelle à une page
dont l'objet est d'EXPLIQUER un avis, produisait une page muette. /wiz est
depuis une EXCEPTION demandée : légende des couleurs, phrase de verdict
sous chaque pari, chaque information en clair avec le nom des équipes et
« compte pour / contre le pari ». Les phrases sont traduites des libellés
du moteur dans `core/wiz_view.expliquer` (aucun chiffre inventé, un libellé
inconnu rendu tel quel) ; paris classés du meilleur au pire. L'accueil
reste sobre. Gardien : `tests/test_wiz_dashboard.py::TestLaPageExplique`.
Le soir même, page relue par l'opérateur (« c'est très bien ») : le mode
d'emploi « Comment lire » et le titre « Par couleur » sont MASQUÉS à sa
demande, le tableau réussite / avis / G–P reste en tête comme COMPTEUR
PERMANENT pour juger Wiz à terme. Permanent = tous les avis depuis le
premier : la page lisait les 1 000 avis les plus récents, ce qui aurait
tronqué le compteur sans le dire après quelques mois → lecture paginée de
trois colonnes (`api/index.py::_wiz_compteur`), plafond de 20 000 avis
signalé par un log ERROR. Gardien : `…::TestLeCompteurPermanent`.

CE QUE CELA DONNE, dit d'avance : un TOTAL n'a pas de camp, il reste jaune ;
sans clé BSD, seul un écart de 4 titulaires absents colore. La couleur est
une HYPOTHÈSE affichée, pas un filtre : un rouge n'empêche rien, et les
faits bruts sont gardés avec chaque avis pour rejouer une autre règle.
REVUE le 2027-03-01 : Wiz reste si ≥ 70 % des paris de football envoyés ont
une couleur et si, à 100 réglés par couleur, le rouge fait moins bien que le
vert CONTRE L'ANNONCÉ ; sinon il sort.

RÈGLES QUI EN DÉCOULENT :
- ne JAMAIS donner un poids à la forme, au bilan ou aux votes sans refaire
  `etude_forme.py ensemble` ; ni ajouter un modèle maison sans refaire
  `etude_forme.py modele` ;
- avant tout « telle équipe est en méforme, on perd dessus » : la mesure ;
- Wiz n'écrit JAMAIS dans `signals` ni le ledger, aucun module du pipeline
  ne l'importe, il ne lit du pari que le coupon (ni edge ni probabilité de
  référence) ; pas d'IA dans la couleur.
Gardiens : `tests/test_wiz_engine.py`, `tests/test_wiz_sources.py`,
`tests/test_wiz_run.py`, `tests/test_etude_forme.py`.

### Wiz a été SUPPRIMÉ le 2026-08-26 — et Mistral est entré au registre IA

(page, moteur, workflow, tests, lane du
routeur) — décision opérateur : « la page wiz ne me sert pas ». [REFAIT le
2026-12-04 sur instruction de l'opérateur, sans IA et sous d'autres règles :
section précédente. Ce qui suit décrit l'ANCIEN Wiz.] La table
`wiz_analysis` a été SUPPRIMÉE de la base le 2026-08-26 (DROP, 748 lignes,
décision opérateur explicite après présentation de l'option d'archivage —
`sql/migrate_v10_6_drop_wiz.sql`, appliquée). Il n'existe AUCUNE archive :
ne pas chercher `wiz_analysis_archive`, elle n'a jamais existé.
Conséquence directe : MISTRAL EST ENTRÉ AU REGISTRE IA. Il en était exclu
parce qu'il était le fournisseur unique de Wiz (domaine de panne isolé) ;
son quota sert désormais la RECHERCHE DE SIGNAUX, lanes `filter`/`analyze`
seulement. PAS `settlement` (2 req/min, la réserve doit répondre vite) et
PAS `search_read` (son connecteur `web_search` avait son quota épuisé au
niveau du COMPTE — l'y enrôler promettrait une capacité inexistante).
⚠️ Ses modèles et ses budgets sont les SEULS du registre à n'avoir jamais
été validés par une inférence réelle : la clé n'est pas disponible en dev.
Premier geste après déploiement : `python scripts/ops.py ai`.
Gardien : `tests/test_ai_router.py::TestLanes`.


### Périmètre : marchés morts et ligues non réglables BANNIS (2026-09-03)

Décision opérateur, dans ses mots : « ligues sans sources fiables,
artefacts et marchés morts à bannir ; garder prix sharps réels avec
liquidité et ligues réglables avec nos outils ». La question posée était
« doit-on délaisser les ligues mineures maintenant que les grands
championnats commencent ? » — et la réponse mesurée était non : la ligue la
plus perdante du ledger est la Primera División argentine (10–12), pas une
division mineure ; en revanche 8 des 14 signaux en souffrance de règlement
ce jour-là venaient de divisions qu'aucune source gratuite ne couvre
(Azerbaïdjan 1. Liga, Kakkonen finlandaise, coupe de Géorgie, playoffs U20
NSW…). Un pari qu'on ne peut pas régler n'apprend rien, gonfle les expirés
et nourrit le biais de survie. La frontière utile n'est pas « mineur /
majeur », c'est « tarifable et réglable / ni l'un ni l'autre ».

Deux gardes DÉRIVÉES des données du run, aucune liste de ligues à la main
(règle n°6), dans `run_engine._filtrer_perimetre`, AVANT la photographie
du slate (un match banni ne revient pas par le cache du tick reprice) :

1. **MARCHÉ VIVANT** — un match du Tier 2 n'entre que si un exchange
   confirme son prix sharp (`odds_exchange` par la contre-expertise, ou
   `_exchange` par le bouche-trou de `_enrich_from_exchange`). L'exchange ne
   publie un marché qu'avec back ET lay serrés (`core/matchbook.py`,
   MAX_SPREAD_RATIO) : c'est la liquidité mesurée. Une copie « Pinnacle »
   d'api-sports/titan007 sans marché d'exchange derrière est un prix que
   personne ne prend — un marché mort, la fabrique d'edge d'artefact d'A6.
   Le Tier 1 OddsAPI (sans `_soft_source`) est un flux Pinnacle réel : il
   passe. Mesuré sur le scan standard de 14:38 : Matchbook confirmait 14
   matchs du Tier 2.
2. **RÉGLABLE** — api-sports règle ses propres fixtures dans la fenêtre de
   son plan, MLB statsapi règle le baseball, ESPN règle ce qu'il LISTE
   (`core/score_sources.fixtures_espn`, à venir compris, une requête par
   sport présent sur la fenêtre des coups d'envoi du run). Tout le reste est
   refusé, et ESPN muet sur un sport qu'il couvre (panne) vaut REFUS, pas
   laisser-passer : le tick suivant réessaie dans l'heure. Conséquence
   assumée : la BOXE et le TENNIS, sans source de scores structurée, ne
   sortent plus (le MMA, lui, se règle désormais par le drapeau `winner`
   des combats ESPN, à deux athlètes sans `homeAway`).

Chaque refus est loggé (`MARCHÉ MORT |`, `NON RÉGLABLE |`, bilan
`PÉRIMÈTRE | n → vivants → réglables`). Le volume de signaux va BAISSER —
c'est le but — et la première mesure honnête est le bilan `PÉRIMÈTRE` des
prochains scans, à relire avant de toucher quoi que ce soit.

PREMIÈRE MESURE, scan standard de 19:43 UTC le jour même : 40 matchs avec
prix sharp → 20 marchés vivants → 13 réglables, 1 signal émis. Et un FAUX
NÉGATIF dedans : « VfB Stuttgart vs 1. FC Köln » refusé comme « ligue non
couverte » — ESPN écrit « FC Cologne », et « Tepatitlán FC » pour
« Tepatitlan de Morelos ». Corrigé le soir même : le test de COUVERTURE
(`fixture_connue`) accepte UN nom apparié strictement, accents repliés
(`_fold`), dans la fenêtre ; le RÈGLEMENT ESPN (`_espn_paire`) exige
toujours les deux noms — un match couvert sous un autre libellé reste
réglable par api-sports dans sa fenêtre. Audit de 20:28 le même jour, premier
avec ESPN depuis les runners : 7 réglés (0 aux deux audits précédents),
aucun 403. Gardien : `tests/test_perimetre.py::TestCouvertureTolerante`.
Gardiens : `tests/test_perimetre.py`, `tests/test_score_sources.py::TestESPN`.

### ESPN, source de scores OUVERTE, avant TheSportsDB ; api-sports sauté hors de son plan (2026-09-03)

Deux audits stériles le même jour (10:38 et 15:45 UTC, run 33774472425 :
« 0 réglé sur 15 éligibles »). Le log dit tout : « api-sports[soccer]
résultats 2026-08-31 : Free plans do not have access to this date, try from
2026-09-02 to 2026-09-04 » (15 des 25 lookups du jour brûlés sur des refus
CERTAINS — le plan gratuit ne sert que J-1 … J+1) puis
« score_sources[tsdb_results]: budget journalier atteint (150) ». Décision
opérateur : « pour les résultats chercher sources open, pas TheSportsDB ».

MESURÉ avant d'écrire : le scoreboard public ESPN
(`site.api.espn.com/apis/site/v2/sports/<sport>/<ligue>/scoreboard?dates=A-B`)
est SANS CLÉ, sans compte, sans quota publié ; `soccer/all` rend TOUTES les
ligues de foot du monde en UNE requête par fenêtre de 3 jours (702
événements terminés du 29 au 31 août, de la Premier League à la J.League),
avec `status.type.completed`/`state`, camps `homeAway` et scores. Essai réel
sur les 14 signaux en souffrance du jour : 6 réglables du premier coup
(J.League, Premiership écossaise, Championship, Colombie D1, Paraguay — et
l'expiré « AD Pasto vs Deportivo Pereira » du 31 août, 1-2). Les 8 autres
sont des divisions que ni ESPN ni personne de gratuit ne couvre (1. Lig
turque, Vtora Liga, coupes roumaine/italienne C, Azerbaïdjan, Finlande D3,
Géorgie) : ils suivent le chemin normal actif → expired → relance.

⚠️ PIÈGE MESURÉ : ESPN filtre sur la FORME du User-Agent, pas sur l'adresse —
« PREDATOR/1.0 » et un UA de navigateur reçoivent 403, « curl/8.5.0 »,
« Python-urllib/3.11 » et « produit/version (+url) » reçoivent 200. C'est
la « leçon ESPN/SofaScore » de l'entrée suivante, résolue : ce n'était pas
Azure, c'était l'en-tête. `_ESPN_USER_AGENT` (surchargeable par
`ESPN_USER_AGENT`), requête routée par `core.net` (relais/proxy `ESPN_PROXY`
ou `FREE_SOURCES_PROXY` si la règle change).

Fait : `core/score_sources.result_from_espn` (même contrat : deux noms
appariés strictement, candidat unique, statut terminé, None sur panne ;
cache de run par (chemin, fenêtre) ; budget `espn_results` 200/j), chaîne
`fetch_score` = MLB (baseball) → ESPN → TheSportsDB ; table `_ESPN_PATHS`
par sport (soccer/all, nba, wnba, euroleague, nhl, mlb, nfl,
college-football, afl, NRL) — MMA/boxe/tennis absents (athlètes, pas
d'équipes) ; `core/settlement._hors_fenetre_api_sports` : hors
J-`API_SPORTS_FREE_WINDOW_DAYS` (1), api-sports n'est plus appelé et ses
lookups sont préservés pour les matchs de la veille.
Gardiens : `tests/test_score_sources.py::TestESPN`, `::TestChaineAvecESPN`,
`tests/test_settlement.py::…::test_api_sports_saute_hors_de_la_fenetre_du_plan_gratuit`.

### Le LineFeed 1xbet/Melbet/22bet retiré du harvest (2026-09-03)

Même décision opérateur (« si une source est inutilisable, il faut la
dégager »), même jour. Le LineFeed direct des books soft était bloqué par IP
depuis les runners GitHub depuis août (documenté ici même, « LineFeed/ESPN/
SofaScore sont morts ») mais restait CÂBLÉ : mesuré sur le scan standard de
19:43, neuf requêtes en HTTP 203/404 pour le seul football, chacune
précédée d'un sommeil de 2 à 5 s — ~36 s de budget moteur perdues par sport,
quatre fois par scan, à ne rien rendre. Une source morte laissée en place
coûte du temps et fait croire à une capacité.

Retirés de `core/harvester.py` : les gabarits d'URL, `SOFT_BOOKS`,
`_fetch_from_book`, `_parse_xbet_json`, les en-têtes de navigateur. Les
books soft (1xbet, Bet365) arrivent par odds-api.io (authentifié, non filtré
par IP) ; `fetch_matches` itère l'union DÉRIVÉE des sports que servent
api-sports, odds-api.io et titan007. La clé `odds_1xbet` garde son nom
historique dans tout le pipeline (slate, ledger). `validator.py`, script
manuel qui sondait ce feed, suit. Gardien :
`tests/test_harvester.py::TestFetchMultiBook::test_le_linefeed_est_parti`.

### Six fournisseurs IA morts retirés du registre (2026-09-03)

Décision opérateur : « supprimer les IA non opérationnelles comme zhipu et
cloudflare ». Vérifié par appel RÉEL le jour même (`python scripts/ops.py ai`,
seul diagnostic qui tranche) : 4 fournisseurs configurés sur 12 répondaient
(gemini, ollama_cloud, cohere, upstage). Retirés du registre
(`core/ai_router.py`), donc des pools CI (`ci_env.py --write`) :
cerebras, chutes, sambanova (402 payment_required — carte obligatoire),
scaleway (429 INSUFFICIENT QUOTA — quota à zéro), cloudflare (401 clé
refusée), zhipu (401 token expired). Un fournisseur mort au registre coûte un
appel raté par run et une ligne de log qui fait croire à une capacité.
Gardés : openrouter et nvidia_nim (erreurs transitoires ce jour-là, vivants
auparavant), cohere et upstage (répondent, marqués hors production par leurs
CGU), et les cinq jamais configurés (nebius, ovh, modelscope, siliconflow,
mistral) — des options, pas des pannes. Le registre passe de 17 à 11, dont 8
sans clause restrictive ; le minimum de 2 fournisseurs sains par lane tient.
Geste opérateur restant : supprimer les secrets GitHub correspondants
(docs/actions_operateur.md §6). Gardiens : `tests/test_ai_router.py`
(fournisseurs morts absents), `tests/test_ci_env.py::CLES_SUPPRIMEES`.

### Groq et Tavily SUPPRIMÉS — le settlement est déterministe (2026-09-02)

Décision opérateur, dans ses mots : « j'en ai marre de groq et tavily
toujours épuisé, on va les supprimer et les remplacer par quelque chose de
plus efficace, open, gratuit ».

Le constat qui l'a déclenchée : DEUX famines de settlement en une semaine
(2026-08-26 puis 2026-09-01, « AUDIT STÉRILE — 0 réglé sur 3 éligibles »,
Tavily 29/29 du jour ET compound-mini KO), pour un besoin qui n'exigeait pas
d'IA. Un score final est une DONNÉE STRUCTURÉE publiée par des API gratuites ;
le demander à un LLM, c'était payer deux quotas, un prompt et un parseur de
JSON approximatif pour une information qui existe en champ.

CE QUI REMPLACE, mesuré le jour même avant d'écrire une ligne :
  - `core/score_sources.py` — MLB statsapi (officiel, SANS CLÉ, 1 requête
    par journée) et TheSportsDB (clé publique gratuite « 123 »,
    `THESPORTSDB_API_KEY` pour un compte Patreon). ⚠️ La voie « tous les
    matchs du jour » (eventsday) est PLAFONNÉE À 3 ÉVÉNEMENTS en gratuit —
    inutilisable. La voie qui marche est PAR ÉQUIPE (searchteams →
    eventslast) : elle a retrouvé du premier coup les deux signaux en
    souffrance depuis >26 h (Hapoel Akko 0-3 Bnei Yehuda, D2 israélienne, FT).
  - ⚠️ searchteams est FLOU : « AD Pasto » rend « Pastoreo » (équipe sans
    ligue), et `strict_team_match` l'accepte par containment. La recherche
    d'équipe n'est qu'un GÉNÉRATEUR DE CANDIDATS — ce qui règle, c'est
    l'événement complet : les DEUX noms appariés + la date (±1 jour),
    candidat UNIQUE, statut TERMINÉ seulement (TheSportsDB et statsapi
    publient les scores EN DIRECT — régler à la 70e minute écrirait un
    WIN/LOSS faux et définitif). Même contrat que `result_from_api_sports`.
  - Budgets journaliers partagés (`daily_quota`), SANS rythme horaire :
    étaler le settlement était une faute (2026-08-28), la leçon tient.

CE QUI EST PARTI AVEC EUX — parce que sans Tavily/compound-mini ces chemins
étaient morts, et qu'une capacité morte laissée en place est la panne n°6 :
  - `core/oracle.py` (SUPPRIMÉ) : « estimer la cote Pinnacle » par LLM était
    déjà à zéro par défaut (2026-08-27, « une génération plausible, pas une
    observation ») ; il servait encore la passe CLV de l'audit et le job
    closing line. Remplacé par ce qui existait déjà : la passe CLV lit la
    colonne `closing_pinnacle_price` capturée par les scans, et
    `run_closing_line.py` rejoue `capture_from_exchange` sur des prix
    Matchbook frais (gratuits, illimités, RÉELS).
  - `harvester.fetch_pinnacle_prices` (prix sharp groupés par LLM — le
    « chemin dominant » que l'en-tête d'oracle.py désignait),
    `fetch_estimated_prices` (Tier 3, cotes de mémoire d'entraînement) et
    `_fetch_from_gemini` (slates inventés avec « cotes 1XBet réalistes »).
    Tous fabriquaient des prix qu'aucun book n'a affichés — la fabrique à
    faux edge d'A6. Un match sans prix sharp RÉEL est écarté, point.
  - La lane `settlement` du routeur et sa réserve tenue en négatif
    (`AI_SETTLEMENT_RESERVE`), la lane `search_read`, le fournisseur `groq`
    du registre, les clés `GROQ_API_KEY(_2…_5)` et `TAVILY_API_KEY` de tous
    les pools CI (`ci_env.py --write` rejoué), `search_exhausted`/
    `search_credits_left`/`prioriser_settlement`, les gardes IA de
    `audit_one` et le `SystemExit` « GROQ_API_KEY absente » de l'audit.

CE QUI NE CHANGE PAS : l'ordre (api-sports reste l'étage 1), le refus
plutôt que la devinette, `EXPIRE_AFTER_H`, la relance des expirés (qui
profite même de la voie par équipe, utilisable SANS date : paire unique
exigée dans les 15 derniers résultats), l'alerte d'audit stérile et le
marqueur `settlement_starved_at`. La couche IA (alias CJK, analyse) tourne
sur les ~15 autres fournisseurs du routeur.

⚠️ CE QUI N'EST PAS ENCORE PROUVÉ : la joignabilité de statsapi.mlb.com et
thesportsdb.com DEPUIS LES RUNNERS GitHub (leçon ESPN/SofaScore : un test
depuis un poste de dev ne prouve rien). Vérifié depuis ce Codespace (Azure,
comme les runners) — encourageant, pas concluant. Premier audit à surveiller ;
en cas de 403, router par `FREE_SOURCES_PROXY` comme odds500.
⚠️ Sports sans source structurée (tennis surtout, revenus avec OddsAPI) : un
score introuvable suit le chemin normal actif → expired → relance. Si le
tennis émet en volume, il faudra lui trouver une source de scores.
Gardiens : `tests/test_score_sources.py`, `tests/test_settlement.py::
TestFetchMatchResult::test_no_ai_layer_involved`,
`tests/test_ci_env.py::test_aucun_pool_ne_transmet_groq_ou_tavily`,
`tests/test_ai_router.py::TestGroqEtLaneSettlementSupprimes`.


## CI, secrets, déploiement

Cinq workflows sur six ont tourné à vide pendant une journée sans produire
un seul log. C'est le mode de panne le plus coûteux du dépôt.

### Le chien de garde comptait un run annulé comme servi, et un scan standard échoué honorait son créneau (2026-12-13)

Symptôme : un audit annulé n'était pas rattrapé. Le Worker Cloudflare disait
« audit.yml : frais » ou « créneau honoré » sur un run qui n'avait rien
fait.

Cause (`scripts/cloudflare_watchdog_worker.js`) :
- FRAÎCHEUR : l'âge d'un workflow se lisait sur `workflow_runs[0]`, quelle
  que soit sa conclusion. Or le verrou `concurrency` de scan.yml et
  d'audit.yml ne garde qu'UN run en attente par groupe : un troisième
  arrivant ANNULE le run en attente, sans qu'il ait créé un seul job. Ce
  run annulé rendait `audit.yml` « frais » pendant 190 min ;
- CRÉNEAUX : tout run nommé « Scan standard » créé après l'heure due
  honorait le créneau — échoué ou annulé compris. Un scan standard tombé
  n'était pas rattrapé.

Relevé consigné dans l'en-tête du Worker : audit du 2026-12-08 21:10
annulé à 21:12 par un cron de scan.yml, audit suivant 356 min plus tard
(l'écart n'a pas été recalculé pour cette entrée). MESURÉ le 2026-12-13 sur
30 jours : 1 run d'audit annulé, celui du 12-08 21:10 (run 48162083462),
pour 241 succès et 11 échecs. Le nombre de scans standard
échoués non rattrapés n'a pas été mesuré (scan.yml : 857/857 sur la même
période).

Fait :
- `compte(run)` : un run `cancelled` ne compte nulle part. La fraîcheur lit
  `per_page=10` et prend le dernier run qui compte (`.find(compte)`), à la
  lecture comme à la relecture ;
- `sertLeCreneau` : seul un run en cours ou RÉUSSI honore un créneau ;
- deux garde-fous de dépense. RÉSERVE de 20 min (`RECLAMATION_MIN`, égal à
  `SLOT_CLAIM_TTL_MIN` de `scripts/ci_scan_mode.py`) : un standard terminé
  sans succès réserve son créneau 20 min après sa fin — sans elle, un
  rattrapage parti pendant la réclamation se dégraderait en `reprice`
  gratuit, toujours nommé « Scan standard », et honorerait le créneau sans
  l'avoir servi. BORNE de 2 essais échoués par créneau (`ECHECS_MAX`) : un
  moteur cassé n'est pas relancé en scan payant toutes les 30 min jusqu'au
  créneau suivant ;
- le commentaire de scan.yml qui promettait « on met en file » est corrigé.

Vérifié hors production : `node --check`, puis le Worker exécuté sous Node
contre une fausse API GitHub, 8 scénarios conformes ; le Worker de HEAD
échoue au même harnais.

⚠️ NON DÉPLOYÉ au moment d'écrire : tant que l'opérateur n'a pas lancé
`python scripts/deploy_watchdog_worker.py` (contrôle : `python
scripts/ops.py watchdog`), la production tourne sur l'ancien Worker.
Une fois déployé : un Scan standard échoué ou annulé est rattrapé en
STANDARD — donc en scan payant — une seule fois, 20 à 30 min après son
échec ; un audit, un reprice ou une clôture annulés le sont au passage
suivant.

NON fait, à dessein : un run ÉCHOUÉ compte toujours pour la fraîcheur — un
audit stérile ne doit pas boucler. Laissés à l'opérateur : `stale_min` de
l'audit (190, soit un audit toutes les 3 h 12 qui dérivent), le filet de
l'hebdo (`reports.yml` n'a ni run-name ni créneau), la séparation de l'audit
et des scans dans le verrou `predator-signals-write`. Risque résiduel : un
audit et un standard redispatchés peuvent s'annuler l'un l'autre tant qu'un
long scan tient le verrou — borné par la durée du scan (moins de 10 min).

⛔ `RECLAMATION_MIN` (Worker) et `SLOT_CLAIM_TTL_MIN` (ci_scan_mode.py) sont
la MÊME durée, tenue en deux langages : changer l'une sans l'autre rouvre
le créneau honoré sans être servi.
⚠️ Ne pas relever `ECHECS_MAX` pour « insister » : chaque essai est un scan
payant.

Gardiens : `tests/test_audit_1212_ci.py::TestRunsQuiNeComptentPas`,
`tests/test_audit_1212_ci.py::test_le_worker_execute_contre_une_api_simulee`
(sauté quand node est absent).

### Le cache pip évincé : tous les jobs en rouge, travail fait (2026-11-01)

Symptôme : depuis le 2026-11-01 ~16 h UTC, scan, audit, clôture et rapports
finissent TOUS en `failure`. Les steps de travail réussissent pourtant :
signaux émis, paris réglés (audits de 01 h, 05 h et 06 h le 11-02), créneaux
servis.

Cause : `.github/actions/setup` combinait `setup-python` `cache: 'pip'` et
un cache de `site-packages`. Ce dernier est toujours retrouvé, donc pip ne
tourne jamais et ne recrée jamais `~/.cache/pip`. Tant que l'entrée du cache
pip existait, elle était restaurée et le dossier existait. GitHub l'a
évincée entre le run de 13:10 (« Cache hit ») et celui de 16:10 (« pip cache
is not found ») ; dès lors le post-step de setup-python échoue sur « Cache
folder path is retrieved for pip but doesn't exist on disk », à chaque run,
sans retour possible.

Coût : un vrai échec (contrat de run) devient indiscernable du bruit, et
le job de tests de `ci.yml` aurait bloqué le déploiement au prochain push.

Fait : `cache: 'pip'` retiré ; le cache `site-packages` suffit.

Règle : un seul étage de cache par dépendance ; un cache que rien ne
re-remplit finit évincé. Gardé par
`tests/test_workflow_secrets.py::test_setup_python_sans_cache_pip`.

### Le reprice « horaire » tournait toutes les 80 min, la clôture toutes les 30 : le Worker est l'horloge, ses seuils étaient ceux d'un filet (2026-10-11)

Symptôme : aucun. Tout est vert, et la doc opérateur annonçait 24 reprice et
72 captures de clôture par jour.

Cause : les seuils de fraîcheur du chien de garde étaient « cadence nominale
+ marge » (75 min pour scan.yml, 25 pour closing_line.yml) — le réglage d'un
FILET derrière un cron qui tire. Or GitHub ne livre plus qu'une fraction des
crons : c'est le Worker qui sert presque tous les ticks, et un workflow n'est
redispatché qu'au premier passage (toutes les 10 min) où son âge dépasse le
seuil. Période réelle = 80 min et 30 min.

MESURÉ du 2026-10-06 au 10-11 (`gh run list`, événement et heure de création) :
- `scan.yml` : 25 à 28 runs/jour, écart maximal entre deux ticks 80-85 min
  chaque jour ; ~6 reprice/jour venus du cron GitHub, le reste du Worker ;
- `closing_line.yml` : 49 à 51 runs/jour, écart médian 30 min, dont 4 à 5
  par le cron GitHub sur 72 demandés ;
- les 8 créneaux `standard` servis à H+10 par le Worker, tous les jours
  (voie CRENEAUX, non concernée).
En base, signaux créés depuis le 27/09 : au moins 64 des 152 recommandés
sont nés à une heure SANS créneau standard, donc d'un reprice ; dernier prix
de clôture capté 14 min avant le coup d'envoi en médiane, 29 min au p90
(133 recommandés couverts sur 141).

Fait : `stale_min` 75 → **55** (scan.yml, reprice) et 25 → **15**
(closing_line.yml). La période réelle devient la cadence prévue, 60 et
20 min. Les deux workflows sont gratuits (aucune clé payante dans leur
pool) ; un cron GitHub qui arrive quand même n'est qu'un tick de plus.
`tick()` saute la fraîcheur d'un fichier dont un CRÉNEAU vient d'être
dispatché au même passage : à 60 min de période, le passage qui sert un
`standard` voyait aussi scan.yml « vieux de 60 min » (la liste GitHub ne
montre pas encore le run dispatché une seconde plus tôt) et un reprice serait
parti derrière chaque scan standard. Simulé sous Node, 8 h de passages sans
aucun cron GitHub : reprice 07:10 08:10 10:10 12:10 entre les standards de
06:10 09:10 11:10 13:10, clôture toutes les 20 min.

NON fait : `audit.yml` (190 → période réelle 200 min pour 180 nominales) et
`reports.yml` (130 → 140 pour 120) gardent leur marge — rien de mesuré ne
demande de les serrer (règlement à KO + 5,2 h en médiane, dont 4 h de grâce).

⚠️ L'invariant du gardien a changé de forme : ce n'est plus « seuil >
cadence » mais « période réelle ≥ cadence », la période se calculant avec le
pas du cron Cloudflare (lu dans `scripts/deploy_watchdog_worker.py`).
Changer ce pas change toutes les périodes.
⚠️ `CLOSING_LINE_REFRESH_MIN` et `CLOSING_LINE_TIGHTEN_MIN` ne sont lus par
AUCUN code depuis la mort de la voie oracle : l'en-tête de closing_line.yml
qui promet « un tick plus fréquent que 20 min est un no-op » décrit un garde
qui n'existe plus. Rien ne saute un tick sur deux.
À RELEVER après 3 jours : ~24 ticks scan hors standard, ~72 runs de clôture
par jour, et le délai clôture → coup d'envoi (attendu ≈ 10 min en médiane).

Gardiens : `tests/test_watchdog_worker.py::test_reprice_et_cloture_tournent_a_leur_cadence_prevue`,
`::test_le_worker_ne_tire_jamais_plus_vite_que_le_cron`,
`::test_un_creneau_dispatche_tient_lieu_de_tick_de_fraicheur`.

### Le chien de garde dispatchait des rattrapages déjà servis : liste de runs périmée (2026-09-28/29)

**Symptôme.** `audit.yml` (cadence 3 h) dispatché à 09:21, 10:01, 10:11,
10:41, 10:51, 11:31 et 11:51 le 29/09 — 16 audits le 28, 14 avant midi le
29, contre 10-12 par jour avant. `Scan standard` : 17 dispatchs le 28, 11
avant midi le 29, pour 8 créneaux. À 07:41 le même passage a dispatché un
standard ET un reprice, 20 min après un standard de 07:21. Tous portent la
signature du Worker (HH:x1:0x).

**Cause (partiellement prouvée).** Le Worker ne dispatche que si SA liste
de runs dit « en retard » : il a donc lu, par moments, des listes qui
manquaient les runs des dernières heures. La même requête faite depuis le
Codespace, avec le même PAT, était juste. Vérifié : une seule version du
Worker déployée à 100 %, identique au dépôt ; un seul Worker sur le compte ;
aucun incident GitHub Actions déclaré. **Cause racine NON reproduite.**

**Coût réel : nul en crédits.** Les huit standards en trop du 29 se sont
tous dégradés en `reprice` (« DOUBLON dégradé », `scripts/ci_scan_mode.py`)
— la garde « un créneau = un scan payant » du 2026-09-05 a tenu. Les audits
en trop tiennent dans les budgets de scores (ESPN 238/1200, LiveScore
17/120 à midi). Dépôt public : minutes Actions illimitées.

**Correctif, indépendant de la cause.**
- lectures GitHub en `cache: "no-store"` ;
- avant tout dispatch, RELECTURE par une requête de forme différente
  (sans filtre `branch`, filtrée dans le Worker) : on ne tire que si les
  deux lectures voient le retard. Relecture impossible → on tire comme
  avant : le chien de garde ne se muselle jamais ;
- Workers Logs activé au déploiement ; `ops.py watchdog` compte les
  rattrapages partis, ceux retenus sur lecture périmée (« LECTURE
  PÉRIMÉE ») et les erreurs JS. Sans journal, rien ne disait POURQUOI.

Simulé sous Node (quatre cas), déployé par
`scripts/deploy_watchdog_worker.py`, contenu relu identique au dépôt.

⚠️ À relever : si « retenu(s) sur lecture périmée » reste à 0 et que les
dispatchs en trop continuent, l'hypothèse de la lecture périmée est fausse
— chercher ailleurs.

Gardien : `tests/test_watchdog_worker.py::TestLecturePerimee`.

### Le rapport hebdo partait à chaque commit (2026-09-21)

Symptôme, signalé par l'opérateur : « j'ai reçu le rapport hebdo plusieurs
fois sur Telegram et ça se répète sans cesse ». Le 21/09 il l'a reçu QUATRE
fois — 00:48, 13:11, 13:42 et 14:01 UTC — pour un seul envoi dû.

Cause : le job `hebdo` de `reports.yml` porte `github.event_name == 'push'`
dans son `if:`, et le déclencheur `push` n'a AUCUN filtre de branche. Tout
commit touchant `scripts/rank_sports.py`, `scripts/calibration_report.py`,
`scripts/weekly_report.py` ou le workflow lui-même rejouait donc le bundle
complet et l'EXPÉDIAIT — depuis une branche de travail comme depuis `main`.
C'était délibéré en août (« boucle courte pour l'ajuster »), mais la boucle
courte écrivait sur le vrai canal. La journée du 21/09 touchait
`weekly_report.py` trois fois : trois envois parasites, plus la fusion.

Le quatrième, à 13:42, était le VRAI hebdo du lundi — le cron `0 7 * * 1`
fiché avec **6h42 de retard**. Rien à réparer là : c'est la ponctualité
GitHub, déjà mesurée ici (0,48 exécution/h pour un cron horaire). Mais il
est arrivé collé aux trois autres, ce qui a donné l'impression d'une boucle
emballée plutôt que d'un déclencheur de trop.

Correctif, décision opérateur : le push GARDE son rejeu — c'est la seule
preuve automatique qu'une retouche de rapport ne casse pas — mais il ne
parle plus. `scripts/weekly_report.py` accepte `--no-telegram` (calcule,
imprime, n'envoie pas) et la ligne `run:` du job le passe quand
`github.event_name == 'push'`. Aucun bloc `env:` touché (règle dure n°2) :
c'est la commande qui change, pas les secrets.

Un seul script parlait : `rank_sports.py` et `calibration_report.py`
impriment sur stdout et ne postent rien, malgré les secrets Telegram que
leur pool leur pose. Un test le VERROUILLE désormais — si l'un se met à
parler un jour, il le dira avant l'opérateur.

⚠️ La règle : **un déclencheur de confort ne doit jamais écrire sur le canal
de production.** Il calcule, il imprime, il prouve qu'il ne casse pas — il
se tait. Même famille que la règle dure n°12 : ce qu'on croit surveiller
(« le rapport tourne ») n'est pas ce qu'on reçoit (« le rapport arrive »).
Gardien : `tests/test_weekly_report_leagues.py::TestPushMuet` (les deux
sens du drapeau, la ligne du workflow, et le mutisme des deux autres).

### Les blocs de secrets des workflows sont GÉNÉRÉS, jamais écrits à la main (2026-08-26)

(2026-08-26). `python scripts/ci_env.py --write` les régénère depuis les
pools de `scripts/ci_env.py`, eux-mêmes DÉRIVÉS de `core.ai_router.REGISTRY` ;
`tests/test_ci_env.py` compare chaque bloc à sa source à chaque exécution.
Les blocs sont posés par STEP, pas par job : c'est ce qui garantit que le
step REPRICE ne reçoit aucune clé payante — garantie lisible dans le YAML.
Le registre portait 18 fournisseurs quand les workflows n'en câblaient que
15 : la divergence était déjà là.
⛔ NE JAMAIS ÉCRIRE `${{ toJSON(secrets) }}` DANS UN WORKFLOW. La première
version de cette refonte exposait tout d'un coup et filtrait à l'exécution.
GitHub REFUSE de faire tourner un tel workflow : « GitHub detected that this
workflow file may be malicious. It will not run until someone with write
access approves it. » — conclusion `action_required`, ZÉRO job créé, aucun
log, aucune annotation, sur TOUT événement. CINQ des six workflows sont
restés muets ainsi (scan, closing line, audit, rapports, outils) ; seul
`ci.yml`, dépourvu de l'expression, tournait. Le message n'apparaît QUE sur
la page HTML du run — ni l'API des runs, ni les jobs, ni les check-runs ne le
disent. Et la détection a RAISON : ce dump était lisible par chaque step du
job, `actions/checkout` et `pip install` compris. Ne pas chercher à
contourner : ce serait évader un contrôle de sécurité pour rétablir une
pratique dangereuse.
⚠️ Ne jamais utiliser le contexte `inputs` nu dans un `if:` de job non plus
(`github.event.inputs.*`) : il n'existe qu'en workflow_dispatch.
Les 4 scans sont fusionnés dans `scan.yml`, le mode vient du cron qui a tiré
(`scripts/ci_scan_mode.py::CRON_MODES` — un cron ajouté sans sa ligne fait
échouer le run ET le test).
Gardiens : `tests/test_ci_env.py`, `tests/test_workflow_secrets.py`.

### Le scheduler GitHub ne livre qu'une fraction des crons (2026-08-27)

Mesuré sur les ~21 h suivant la refonte du 26/08 : `closing_line.yml` livré à
~5 % (3 ticks sur ~63 attendus), l'audit de 12:00 UTC jamais tiré, un trou de
9 h 19 sur `scan.yml` — alors que CHAQUE run livré était vert et de durée
normale. Ce n'est pas le dépôt : c'est GitHub qui ne tire pas, même à 124
déclenchements/jour (la réduction du 26/08 n'a pas suffi). Conséquence
mesurée : 72 signaux h2h passés sans prix de clôture, couverture CLV réduite
à 12 lignes sur 112 en 7 jours — pendant que `learning_layer` fait du CLV un
critère de premier rang.

Remède : le chien de garde `scripts/cloudflare_watchdog_worker.js` (Worker
Cloudflare, cron `*/10`, déployé par `scripts/deploy_watchdog_worker.py`).
Il ne dispatche un `workflow_dispatch` de rattrapage QUE si le dernier run du
workflow est démontrablement en retard (seuil > cadence nominale, gardé par
`tests/test_watchdog_worker.py`). Ce n'est PAS l'erreur du 2026-07-07 : on
n'ajoute aucun schedule GitHub, on vit HORS du scheduler défaillant. Deux
règles à ne pas défaire : `scan.yml` n'est rattrapé qu'en `reprice` depuis le 2026-09-03 (avant : `golden`, gratuit —
rattraper standard/deep/guerrilla doublerait la dépense des budgets des
sources gratuites), et les seuils restent au-dessus des cadences (le chien de
garde ne peut pas tirer plus vite que le schedule qu'il supplée). Le PAT est
un secret du Worker (`WATCHDOG_PAT`), jamais dans le JS.

### Le timeout du moteur se déclenchait — et le run continuait (2026-08-28)

Run golden 15:40 UTC (rattrapage watchdog, budget 600 s) : `15:50:56 ERROR
TIMEOUT: Engine exceeded 600 seconds — exiting gracefully`. Puis **sept
minutes de plus** — alias IA jusqu'à 15:54, Tier 2 jusqu'à 15:58. Le tick a
tenu 17 min 44 s sous le verrou `predator-signals-write`, dont
`cancel-in-progress: false` fait attendre tous les autres.
Cause : `_timeout_handler` levait `TimeoutError`, qui dérive d'`Exception`.
Le moteur est truffé d'`except Exception` « jamais bloquants » (sources, IA,
alias — chacun justifié séparément), et `core.net._TRANSIENT` retente sur
`TimeoutError` comme sur une coupure réseau. L'alarme est tombée pendant un
appel IA de la boucle d'alias : attrapée, loggée en debug, boucle suivante.
Le filet D3 était bien dimensionné et bien armé ; il n'était simplement pas
inarrêtable.
Correction : `run_engine.EngineTimeout(BaseException)`. Rien de ce qui
attrape `Exception` ne le voit passer, et `finally` s'exécute quand même. Le
comportement voulu — sortie, traceback, exit 1, run en ÉCHEC par le contrat —
est celui qu'on croyait avoir depuis le 2026-08-27.
Gardien : `tests/test_timeout_par_mode.py::TestLeTimeoutNestPasAvalable`.

### Cinq modes de scan, deux qui servent — golden, deep et guerrilla supprimés (2026-09-03)

Symptôme : l'opérateur ne comprend plus ce qui tourne (« trop de workflows
et de process, je ne comprends pas golden, guerrilla… »). Et il avait
raison de ne pas comprendre, parce que trois des cinq modes ne servaient à
rien de rentable :

- **golden** (T-2h, 24 runs/jour, cron `25 * * * *`) était 100 % FANTÔME PAR
  CONSTRUCTION depuis `SHADOW_GOLDEN_HOUR` (2026-08-04 : 39 % de réussite
  sur la tranche pour 54,5 % requis, p=0,007) — vingt-quatre runs par jour
  dont aucun ne pouvait recommander quoi que ce soit, et qui portaient le
  Tier 1 OddsAPI depuis le 2026-09-01 : des crédits dépensés sur une tranche
  que le système ne joue pas. C'est lui qui a créé les fantômes affichés par
  erreur (entrée précédente).
- **deep** (2 runs/jour) : un standard avec `MAX_MATCHES=100` et des quotas
  élargis, MÊME fenêtre de 24 h ; tué deux fois par timeout, jamais de mesure
  de rendement.
- **guerrilla** (2 runs/jour) : horizon 48 h sans Tier 1 — la tranche 24-48 h
  fait −62,8 % (p=0,0023) et sort de la zone jouable ; ses quatre variables
  `CACHE_*_TTL_H` n'avaient plus aucun lecteur.

Fait : `scripts/ci_scan_mode.py` n'a plus que DEUX lignes — `standard`
(scan complet, 8×/jour, fenêtres favorables, inchangé) et `reprice`
(horaire, gratuit, `REPRICE=1` posé par `MODE_ENV` et plus par le step
YAML) ; `scan.yml` deux crons, dispatch `[standard, reprice]`, un seul
`run_engine.py` par tick ; `run_engine.py` sans `DEEP_SCAN`/`GOLDEN_HOUR`/
`GUERRILLA`, sans `GOLDEN_SPORT_KEYS`, un seul `SPORT_QUOTA`,
`MAX_MATCHES = 50`, horizon 24 h unique ; `SCAN_TIMEOUTS` à deux entrées ;
`SpendPolicy` sans `imminent_mode` ; la règle fantôme T-2h vaut PAR SIGNAL
(`_shadow_reason`, deux raisons), plus aucune par mode ; le bouton Scanner
promeut reprice → standard ; le chien de garde rattrape en `reprice`.
32 invocations/jour au lieu de 60, 8 scans payants au lieu de 34, 0 fantôme
créé par mode. Doc opérateur : `docs/systeme_de_scan.md`.

Pas fait, et dit : le TTL du slate soft reste à 4 h (deux ticks reprice
muets/jour, 06:25 et 16:25 — `CACHE_SOFT_SLATE_TTL_H=5` se pose sans code
si on veut zéro tick muet, après mesure) ; `SHADOW_GOLDEN_HOUR` garde son
NOM (c'est celui de la tranche dans perf_view/learning_layer, pas du mode) ;
les lignes `shadow_reason='golden_hour'` restent en base (règle n°9) ; la
closing line sur payload payé à T-2h ne tourne plus qu'aux 8 ticks standard
— entre deux, exchange (h2h) et `closing_line.yml` ; perte non mesurée, à
lire dans la couverture CLV totals/spreads du rapport hebdo.

⚠️ Ordre de déploiement : le Worker Cloudflare (`scripts/deploy_watchdog_worker.py`,
geste opérateur) AVANT le merge — `reprice` existe des deux côtés, alors
qu'un Worker resté en `golden` ferait échouer chaque rattrapage
(`mode inconnu : 'golden'`) toutes les 75 min de retard GitHub.

Gardiens : `tests/test_ci_env.py::test_il_ny_a_que_deux_modes`,
`…::test_le_dispatch_de_scan_yml_noffre_que_les_modes_connus`,
`…::test_reprice_vient_de_mode_env_pas_du_yaml`, `tests/test_timeout_par_mode.py`
(`SCAN_TIMEOUTS == MODES`, anciens drapeaux absents), `tests/test_watchdog_worker.py`,
`tests/test_signaux_fantomes.py::TestRaisonDuFantome::test_aucune_raison_par_mode`.

### Le chien de garde surveillait un FICHIER, pas un MODE (2026-09-04)

Symptôme : les scans `standard` — les payants, 8 par jour — n'arrivaient pas,
ou arrivaient très en retard, et AUCUNE alerte ne se déclenchait.

Cause : `scripts/cloudflare_watchdog_worker.js` surveillait
`{ file: "scan.yml", stale_min: 75 }`, c'est-à-dire l'âge du DERNIER run du
fichier, tous modes confondus. Depuis la fusion des deux modes dans un seul
workflow (entrée précédente, 2026-09-03), `scan.yml` porte aussi le cron
reprice horaire `25 * * * *` — et le chien de garde dispatche lui-même des
reprice. `scan.yml` n'est donc JAMAIS vieux de 75 min. Un cron `standard`
perdu n'était pas seulement « non rattrapé », ce que le commentaire du Worker
présentait comme un arbitrage de dépense : il était INDÉTECTABLE.

MESURÉ le 2026-09-04, mode par mode via
`gh api repos/ipotrading-bot/predator/actions/runs/<id>/jobs` — sur les 4
créneaux standard dus depuis le recalage du 09-03 :
- 19:03 livré à 19:43 (+40 min, run 33798089167) ;
- 21:03 JAMAIS livré — le run de 21:45 (33809682848) est un reprice promu par
  le bouton « Scanner » ;
- 23:03 livré à 00:50 (+1 h 47, run 33823394679) ;
- 06:03 toujours pas livré à 08:50.
Pendant ce temps ~10 reprice/jour étaient dispatchés, tous déclarés « frais ».
Chiffré : 31 crédits OddsAPI consommés dans la journée pour une allocation de
118/j, titan007 à 12/500. Le run de 00:50 (créneau 23:03) visait T-43 min :
35 matchs, 0 signal.

Fait : `scan.yml` porte un `run-name` qui EXPOSE le mode (`Scan standard` /
`Scan reprice`), lisible dans `gh run list` comme dans l'API ; le Worker gagne
une table `CRENEAUX` distincte de `WATCH`, délai de grâce 25 min.

⚠️ Les deux tables ne mesurent pas la même chose et l'une ne remplace pas
l'autre : `WATCH` = FRAÎCHEUR, valable seulement pour une cadence RÉGULIÈRE ;
`CRENEAUX` = CRÉNEAU DÛ, obligatoire pour le standard dont les écarts vont de
2 h à 7 h. Un seuil de fraîcheur supérieur au plus petit écart (120 min)
tirerait dans le trou de nuit 23:03→06:03, soit exactement aux heures que le
recalage du 09-03 avait écartées.
⚠️ Un reprice promu par le bouton « Scanner » garde le nom `Scan reprice` — le
nom est figé au démarrage du run, la promotion se décide dans un step : il
n'honore donc PAS le créneau aux yeux du chien de garde.
⛔ Ne jamais diagnostiquer la cadence de scan en COMPTANT les runs : compter
les MODES.

DÉCISION OPÉRATEUR du 2026-09-04 : rattraper `standard` malgré le coût.
L'arbitrage inverse datait du 2026-08-22 et avait été écrit quand le pool
OddsAPI était MORT ; la mesure ci-dessus l'inverse.

Gardiens :
`tests/test_watchdog_worker.py::test_les_creneaux_surveilles_sont_exactement_ceux_du_cron`,
`…::test_le_delai_de_grace_reste_sous_le_plus_petit_ecart`,
`…::test_le_run_name_surveille_est_bien_celui_que_le_workflow_produit`,
`…::test_les_crons_cites_par_le_run_name_existent_avec_ce_mode`,
`…::test_la_fraicheur_ne_rattrape_scan_quen_reprice`.

### Deux runs pour un créneau : le cron en retard repayait derrière le rattrapage (2026-09-05)

Suite directe de l'entrée précédente : le rattrapage `standard` décidé le
2026-09-04 marche — et il paie DEUX FOIS.

Symptôme : le budget OddsAPI du jour épuisé avant 13:30. Les runs standard
suivants — 13:43, 16:30, 17:58, 19:30 — tournent, sortent verts, et repartent
avec **0 ligue payée** alors que 15 à 16 ligues peuplées sont disponibles
(EPL, Liga, Serie A, Bundesliga, Ligue 1, MLS, NRL, MLB). Ce sont précisément
les créneaux qui portent le Big 5 du soir et la NFL/NBA. Aucun run en échec,
rien qui signale l'anomalie.

Cause : le chien de garde Cloudflare (`scripts/cloudflare_watchdog_worker.js`,
table `CRENEAUX`, grâce 25 min) rattrape un créneau standard à H+28 ; GitHub
livre ensuite le cron du MÊME créneau avec jusqu'à ~2 h de retard. Les deux
runs sont des scans payants complets — rien dans `scripts/ci_scan_mode.py` ne
savait qu'un créneau avait déjà été servi. La garde d'espacement de
`core/scan_windows.py::SpendPolicy.allow` ne protège PAS ce cas : son
`min_interval` (`BACKGROUND_MIN_INTERVAL_MIN`, 180 min) ne vaut que pour le
« scan de fond » ; une ligue en fenêtre favorable est repayée VOLONTAIREMENT,
c'est le principe du module.

MESURÉ le 2026-09-05 (`gh run list --workflow "Predator Scan"` + la ligne
« RYTHME | allocation … (dont N pour ce scan : M ligue(s)) » de chaque run) :
- **11 runs `Scan standard` pour 7 créneaux dus** — 6 rattrapages du chien de
  garde (06:30, 09:30, 11:30, 13:30, 16:30, 19:30) et 5 crons livrés en retard
  (00:40, 10:08, 13:43, 17:58, 20:58) ;
- retards mesurés : 09:03 livré à 10:08 (+65 min), 16:03 à 17:58 (+115 min),
  19:03 à 20:58 (+115 min) ;
- créneau 09:03 servi DEUX fois : run 33958159319 à 09:30 (16 crédits,
  6 ligues) puis run 33959842684 à 10:08 (**27 crédits, 9 ligues**). 27 crédits
  sur une allocation de 116/j = **23 % de la journée**, dépensés une seconde
  fois pour le même créneau ;
- distribution du jour : 00:40 → 37, 06:30 → 3, 09:30 → 16, 10:08 → 27,
  11:30 → 27, 13:30 → 15, puis 13:43 → 0, 16:30 → 0, 17:58 → 0, 19:30 → 0,
  20:58 → 3. **Total 128 pour une allocation de 116.**

Fait : un créneau standard ne vaut qu'UN scan payant.
`scripts/ci_scan_mode.py` gagne `standard_slots()` (heures DÉRIVÉES de
`CRON_MODES`, règle n°6) et `due_slot(now)`, qui rend le dernier créneau DÛ —
un run en retard sert le créneau qu'il RATTRAPE, pas l'heure à laquelle il
tourne : le rattrapage de 09:30 et le cron de 10:08 désignent tous deux
« 2026-09-05T09:03 ». Si `meta.scan_standard_slot` porte déjà ce créneau, le
run se DÉGRADE en `reprice` : gratuit, il re-tarife quand même le slate en
cache et capte la closing line ; la dégradation est loggée (`::notice::`) et
écrite dans le résumé du run — rien n'est supprimé en silence. Le créneau est
marqué APRÈS un scan réussi (step « Créneau standard servi », `if: success()`,
`python scripts/ci_scan_mode.py --note-slot`), avec le créneau publié par le
step « mode », pas l'heure de fin. Le `concurrency: predator-signals-write` de
`scan.yml` sérialise les runs : le marquage précède toujours la résolution du
suivant.

Épargnés de la dégradation : le bouton « Scanner » du dashboard (l'opérateur
qui clique veut un scan MAINTENANT — sinon le bouton deviendrait
silencieusement inopérant) et un dispatch manuel cochant le nouvel input
booléen `force` de `scan.yml`. Le chien de garde ne pose JAMAIS `force`, sinon
le garde-fou ne servirait à rien.

Pas fait, et dit :
- le retard de GitHub lui-même n'est pas réparable de l'intérieur (0,48
  exécution/h mesuré le 2026-08-27, entrée « Le scheduler GitHub ne livre
  qu'une fraction des crons ») — on rend le pipeline INSENSIBLE au retard, on
  ne le supprime pas ;
- le rattrapage du chien de garde n'est pas touché : DÉCISION OPÉRATEUR du
  2026-09-04 ;
- surtout : le doublon n'explique PAS à lui seul le budget mangé le matin. La
  voie « closing line imminente » de `SpendPolicy.allow` appelait
  `_within(..., intraday=False)` avec `EXEMPT_SHARE = 1.1` et CONTOURNAIT donc
  le plafond intra-journée (`intraday_cap`) censé garder du budget pour le
  soir : le run de 00:40 a engagé 37 crédits quand le plafond horaire valait
  ~13. CORRIGÉ le soir même — voir l'entrée suivante.

⚠️ Le créneau se marque APRÈS le scan et SEULEMENT s'il a réussi. Le marquer à
la résolution du mode rendrait un scan tombé « servi », et le chien de garde ne
le rattraperait plus.
⚠️ Le dé-doublonnage repose sur `due_slot`, donc sur les heures du cron :
recaler le cron sans recaler `CRON_MODES` ferait dégrader des runs sur des
créneaux FANTÔMES (cas couvert par le test gardien).

Gardiens : `tests/test_ci_env.py::TestDegradationDuDoublon` (premier run paie,
second dégradé, run dégradé sans `ODDS_API`, bouton Scanner jamais dégradé,
`force` repaie sciemment, créneau publié pour le marquage),
`tests/test_ci_env.py::TestLeMarquageDuCreneau` (marquage après le scan et sous
`success()`, mode `standard` seul, `SCAN_SLOT` repris du step « mode », chien de
garde qui ne force jamais, input `force` déclaré et faux par défaut), et les
tests de dérivation
`tests/test_ci_env.py::test_les_heures_de_creneau_sortent_du_cron_jamais_dune_liste`,
`…::test_un_run_en_retard_sert_le_creneau_du_pas_son_heure`,
`…::test_avant_le_premier_creneau_du_jour_cest_celui_dhier`,
`…::test_le_creneau_pile_a_lheure_est_deja_du`.


### La capture de clôture était hors du temps, et la nuit mangeait la soirée (2026-09-05)

Symptôme : une soirée entière SANS un seul signal recommandé. Le dashboard
affiche « 0 matchs · 0 sig · 0 top » à 21:48 ; tous les runs sont VERTS.

Cause : `SpendPolicy.allow` traitait la voie « closing line imminente » avec
`_within(..., intraday=False)` — la seule des trois voies à échapper au plafond
intra-journée. Elle pouvait donc engager jusqu'à `EXEMPT_SHARE` (110 %) de
l'allocation du JOUR dès la première minute, alors que le plafond horaire du
(2) existe précisément pour que « le tick de nuit ne mange pas la soirée Big 5,
qui porte le volume » (en-tête du module). La garde protégeait le fond et les
fenêtres, et laissait passer l'exemption.

MESURÉ le 2026-09-05 (run 33993232063, créneau 21:03, et la ligne « RYTHME |
allocation … » de chaque scan de la journée) :
- 00:40 → **37 crédits engagés pour un plafond horaire de ~13** ;
- allocation 117/j atteinte dès 13:30 (128 engagés) ;
- au scan de 21:30, **16 ligues peuplées sautées**, toutes sur `rythme` — EPL,
  Liga, Serie A, Ligue 1, Bundesliga, MLS, Ligue MX, Brésil, Argentine, MLB,
  NCAAF, NRL — et 9 d'entre elles refusées PAR LA VOIE EXEMPTÉE elle-même
  (« closing line imminente mais rythme : 128 + 3 > plafond 128 ») ;
- 0 crédit Tier 1 sur toute la soirée. Les 31 matchs analysés venaient des
  sources gratuites ; 2 signaux mesurés, tous deux FANTÔMES (< T-2h), donc
  aucun recommandé.
- Le créneau qui a coûté la soirée est 16:03 (rattrapé à 16:30) : celui qui
  devait acheter le Big 5 pour les coups d'envoi de 19:00, parti avec 0 crédit.

Fait, sur DÉCISION OPÉRATEUR du 2026-09-05 : la voie exemptée passe en
`intraday=True`. Elle garde la part la plus haute (`EXEMPT_SHARE` > fenêtre
favorable > fond) — elle reste prioritaire, elle n'est plus hors du temps.

⚠️ Ne pas relire ce correctif comme « la closing line est déclassée » : sa
PRIORITÉ est intacte, c'est son ASSIETTE qui suit désormais l'heure. Le
rétablir en `intraday=False` rendrait à un tick de 00:40 le droit de reprendre
toute l'allocation du jour.
⚠️ Le dé-doublonnage de l'entrée précédente et ce correctif se complètent : le
premier rend ~30 crédits/jour, le second empêche qu'ils soient repris avant
midi. Mesurer les DEUX ensemble avant de conclure quoi que ce soit sur le
volume de signaux.

Gardiens : `tests/test_scan_windows.py::TestRythme::test_closing_line_imminente_reste_prioritaire_mais_suit_l_heure`
(refusée à 01:00 avec la journée déjà engagée, débordement de 1,1× toujours
permis à 22:00) et `::test_le_tick_de_nuit_ne_peut_plus_manger_la_soiree`
(rejeu du 00:40 : l'engagement reste sous le plafond horaire, donc loin des
37 crédits).

MESURÉ APRÈS (journée de référence 2026-09-06, samedi, allocation 117-118/j,
relevé le 2026-09-07 sur la ligne « RYTHME | … » des 8 runs `Scan standard`
productifs ; les 4 autres runs verts — 00:40, 10:29, 13:59, 18:05 — sont des
crons en retard dégradés en `reprice` par le dé-doublonnage, PAS des contrats
défaillants) :
- engagés par créneau : 06:10→20, 09:10→28, 11:10→22, 13:10→11, 16:10→15,
  19:10→6, 21:07→9, 23:10→15 ; total **126**, sous le plafond 1,1× (129) ;
- 70 crédits (59 %) avant midi, contre 128 la veille ;
- le tick de nuit n'engage plus rien (le 00:40 est un doublon dégradé) ;
- 16:10 : EPL + Bundesliga achetées, Liga/Serie A/Ligue 1 refusées
  (« closing line imminente mais rythme : 96 + 3 > plafond 97 ») ;
- 19:10 : EPL seule, Liga/Serie A/Argentine/Brésil/Mexique refusées au
  plafond 103 ; 21:07 : Liga encore refusée.
Lecture : les deux correctifs font ce qu'ils promettaient — plus de vidage
nocturne, du budget aux créneaux du soir (0 la veille) — mais le Big 5 reste
INCOMPLET à 16:03 et 19:03 : 2 ligues sur 5, puis 1. Le plafond linéaire
(`intraday_cap`) ouvre 55 % de l'allocation à 11:10 et les trois créneaux du
matin (NCAAF, MLB, NRL, Amérique du Sud) les prennent. La suite — une part
réservée aux créneaux du soir, ou un plafond qui ne soit plus linéaire — est
une DÉCISION OPÉRATEUR (politique de dépense, comme le 05/09), à prendre sur
une deuxième journée mesurée, un jour de semaine celle-ci.

### L'allocation traitait un lundi comme un samedi (2026-09-22, décision opérateur)

Suite directe de l'entrée ci-dessous, qui refermait sur : « Les parts sont
ÉGALES faute de mesure par créneau ; les pondérer serait une nouvelle
décision. » Même question, autre axe : le JOUR.

Mesure — pool relevé sur la ligne « Quota OddsAPI » du scan de 06:11, jour
par jour, et refus comptés sur les lignes « DÉPENSE | … sauté » :

| jour | brûlé | allocation | refus au plafond |
|---|---|---|---|
| mercredi 16 | 65 | 123 | — |
| jeudi 17 | 92 | 127 | — |
| vendredi 18 | 138 | 130 | — |
| samedi 19 | **139** | 127 | **24, dont 13 de rang haut** |
| dimanche 20 | 111 | 128 | 4 en fenêtre favorable |
| lundi 21 | **46** | 130 | **0** (≈ 85 crédits non engagés) |

Le samedi 19, le plafond est atteint dès 11:03 (« encore engageables à cette
heure : 0 » à 11, 13, 16, 21 et 23) et le soir refuse l'Argentine, le Mexique
et la MLS en « **closing line imminente** mais rythme : 139 + 3 > plafond
139 », plus le Brésil, la WNBA, la NCAAF, la NRL et le MMA en « **fenêtre
favorable** mais rythme ». Demande réelle du samedi ≈ 178-210 pour une
allocation de 127. Le lundi, zéro refus et ~85 crédits laissés sur la table —
que `pool ÷ jours restants` étale ensuite sur 9 jours (+9/j) au lieu de les
rendre au samedi suivant.

Cause : `daily_allowance` = `pool ÷ jours restants` ne connaît pas le jour de
la semaine. Le report existe (le pool non dépensé fait monter l'allocation :
127 → 142 en trois jours) mais il est LENT et UNIFORME, alors que la demande
est hebdomadaire.

Fait, sur DÉCISION OPÉRATEUR du 2026-09-22 (« fais le mieux, plus rentable et
efficace ») : `daily_allowance(pool, jours, now)` =
`pool × poids(aujourd'hui) ÷ Σ poids(jour) × fraction(jour)`. Le poids d'un
jour est le nombre de couples (ligue × créneau standard) en fenêtre favorable
ce jour-là — DÉRIVÉ de `_WINDOWS` et de `scripts/ci_scan_mode` (règle n°6),
les ligues de `LIGUES_RETIREES` n'y comptant pas. Il vaut 60 le samedi et le
dimanche, 50 le vendredi, 49 le jeudi, 44 le lundi, 42 le mardi et le
mercredi. Effet immédiat : mardi 22/09 passe de 142 à 124, et un samedi à
pool égal de 254 à 310. À poids égaux la formule rend EXACTEMENT
`pool ÷ jours` (gardien) : elle déplace le relief de la semaine, jamais le
total du cycle, et le dernier jour dépense tout quoi qu'il arrive.

⚠️ La pondération est STRUCTURELLE — elle compte les ligues qui ont une
fenêtre, pas les matchs qui existent. Elle rend ×1.36 entre samedi et lundi
quand la mesure dit ×3.9. C'est pourquoi le même commit pose
`meta.oddsapi_demande_<YYYYMMDD>` = « engagés/refusés au plafond », écrit à
chaque scan : deux semaines de ces lignes remplacent les poids structurels
par la mesure, sans re-télécharger huit logs de runs par jour — c'est ce
qu'a coûté ce diagnostic. Mesurer le samedi 2026-09-26 et le lundi 2026-09-28.

⚠️ Ce plafond gouverne la DÉPENSE, pas l'émission : aucun seuil d'edge n'a
bougé (règle 10). `EXEMPT_SHARE` n'a pas bougé non plus — les trois captures
de closing line refusées le 19 n'ont coûté AUCUN CLV (0 ligne sans
`clv_pct_real` le 19, 2 le 20, les exchanges couvrent la capture), donc rien
ne justifiait d'y toucher.

Gardiens : `tests/test_scan_windows.py::TestPoidsParJour` (poids recalculable
depuis la carte et le cron, une ligue retirée ne pèse rien, relief du
week-end, demande refusée comptée) et `TestRythme`
(`test_a_poids_egaux_on_retrouve_l_ancienne_formule`,
`test_le_cycle_entier_depense_le_pool_et_rien_de_plus`).

### Le matin mangeait le soir : le plafond intra-journée devient une part par créneau (2026-09-11, décision opérateur)

Suite de l'entrée précédente, sur la « deuxième journée mesurée » qu'elle
demandait. Relevé des lignes « RYTHME | allocation … » et « DÉPENSE | … sauté »
des runs `Scan standard` :

- samedi 2026-09-06 (allocation 117-118) : 06:10→20, 09:10→28, 11:10→22, soit
  **70 crédits (60 %) avant midi** ; 13:10→11 (Serie A, Ligue 1, Mexique
  refusées « closing line imminente mais rythme : 81 + 3 > plafond 81 ») ;
  16:10→15 (Liga, Serie A, Ligue 1 refusées à 96/97) ; **19:10→6 : Mexique,
  Brésil, Argentine refusées EN FENÊTRE** (« fenêtre favorable mais rythme :
  102 + 3 > plafond 103 ») ; 21:07→9 ; 23:10→15.
- jeudi 2026-09-10 (allocation 119-120) : le soir est servi (19:10→31,
  21:31→29) mais 21:31 monte à 128 = 1,1 × l'allocation et **23:10 paie 0** :
  US Open en fenêtre refusé, AFL/NRL du lendemain sautés.

Cause : la droite `intraday_cap` (INTRADAY_LEAD_H) ouvrait 34 % de
l'allocation dès 06:10 et 55 % à 11:10 ; le week-end, les trois créneaux du
matin (Big 5 en fenêtre dès 09:03) les prennent, et l'exemption closing line
(1,1×) laisse 21:03 finir la journée avant 23:03.

Fait, sur DÉCISION OPÉRATEUR du 2026-09-11 (« part réservée aux créneaux du
soir, budget journalier inchangé ») : `intraday_cap` = k/n de l'allocation,
n = créneaux `standard` du cron (DÉRIVÉS de `scripts/ci_scan_mode.py`, jamais
recopiés), k = créneaux déjà dus, plancher 1/n. Chaque créneau a sa part
(≈ 15 crédits = un Big 5 ou une soirée sud-américaine) ; l'inutilisé du matin
roule vers le soir, jamais l'inverse ; à 21:xx le débordement 1,1 × 7/8 reste
sous l'allocation, le 23:03 garde sa part. Le rejeu du 06/09 donne au 16:03
et au 19:03 chacun 1/8 quoi qu'ait fait le matin. Les parts sont ÉGALES faute
de mesure par créneau ; les pondérer serait une nouvelle décision, à prendre
sur le P&L par heure de création des recommandés jouables.

⚠️ Ce plafond gouverne la DÉPENSE, pas l'émission : aucun seuil d'edge n'a
bougé (règle 10). Mesurer le samedi 2026-09-12 puis un jour de semaine : les
lignes RYTHME/DÉPENSE de chaque créneau, et si 16:03/19:03 achètent le Big 5
et l'Amérique du Sud en entier.

Gardiens : `tests/test_scan_windows.py::TestPartsParCreneau` (créneaux dérivés
du cron, rejeu du 06/09, roulement matin→soir seulement, 23:03 protégé du
21:03, plancher de nuit) et `TestRythme::test_plafond_intra_journee_monte_par_creneau`.

### Le règlement servait les fantômes avant les recommandés, sur le budget rare (2026-09-05)

Symptôme : TheSportsDB saturé (150/150) trois jours d'affilée, des recommandés
du 4 septembre encore `active` au matin du 5 — pendant que le budget partait.

Cause : depuis l'époque A6, **137 lignes émises sur 198 sont des fantômes**
(`is_shadow`, < T-2h). Ils sont exclus de l'apprentissage PAR CONSTRUCTION
(`SHADOW_GOLDEN_HOUR`), mais `fetch_pending` les rendait mêlés aux recommandés
dans l'ordre du coup d'envoi, et `audit_one` leur ouvrait le repli TheSportsDB
comme aux autres. Le budget de 25 règlements par run et les 150 requêtes
TheSportsDB par jour se dépensaient donc aux deux tiers sur des lignes qui
n'informent aucun seuil.

Fait :
  - `core/audit_engine.prioriser` : les recommandés d'abord, les fantômes
    ensuite, tri stable dans l'ordre du coup d'envoi ;
  - `_tsdb_encore_utile` rend False pour un fantôme : le repli TheSportsDB
    est RÉSERVÉ à ce que le système a recommandé.
CE QUI NE CHANGE PAS : un fantôme reste réglé par les voies gratuites (ESPN,
LiveScore, MLB statsapi), archivé, jamais jeté (règle n°9) — la mesure du
segment < T-2h qui a justifié le fantôme reste possible.
Gardiens : `tests/test_audit_priorite.py`.

### Le chien de garde attendait 25 min qu'un cron en retard de deux heures arrive (2026-09-05)

Symptôme : les scans standard, calés à T-2h30 des coups d'envoi, n'émettaient
plus que des fantômes — 137 lignes sur 198 depuis le 27 août.

Cause : mesuré ce jour-là, GitHub livrait les crons standard de +65 à +115 min
(09:03 → 10:08, 16:03 → 17:58, 19:03 → 20:58). Le Worker Cloudflare ne
rattrapait qu'après `grace_min: 25`, soit H+28 au mieux ; à ce moment-là un
match de T-2h30 est à T-2h, et tout ce que le scan émet est fantôme. La grâce
protégeait d'un double scan payant — protection devenue inutile depuis le
dé-doublonnage de créneau (entrée « Deux runs pour un créneau », même jour).

Fait : `grace_min` 25 → **5**. Le Worker sert le créneau au premier tick après
l'heure due (H+7 au plus tard) ; le cron GitHub devient la roue de secours,
et s'il arrive derrière, `scripts/ci_scan_mode.py` le dégrade en `reprice`.
Le groupe `concurrency` sérialise le cas limite. Worker redéployé.
⚠️ Ne pas remonter la grâce « pour laisser sa chance au cron » : chaque
minute de grâce est une minute de plus vers T-2h, et le doublon ne coûte plus
rien. Mesure attendue : part de lignes jouables par jour (ledger,
`time_to_match_minutes` ≥ 120), à comparer aux 31 % d'avant.
Gardiens : `tests/test_watchdog_worker.py::test_le_delai_de_grace_reste_sous_le_plus_petit_ecart`,
`tests/test_ci_env.py::TestDegradationDuDoublon`.

### ESPN tennis ne rend rien sur une plage de dates : l'US Open était payé puis refusé (2026-09-05)

Symptôme : `tennis_atp_us_open` / `tennis_wta_us_open` payés à chaque scan
favorable (2 crédits chacun), puis chaque match écarté « NON RÉGLABLE —
absent des sources de scores (ligue non couverte) » : 12 matchs au scan de
00:41, dont Shelton–Shapovalov et Fritz–Cerundolo. Même symptôme que le
3 septembre (16:01). Un crédit perdu deux fois, à chaque scan.

Cause, MESURÉE depuis ce Codespace : le scoreboard tennis d'ESPN rend **0
événement sur `dates=20260904-20260906`**, et le tournoi entier — 625 matchs,
tous datés — sur `dates=20260905`. Les sports d'équipe acceptent la plage ;
le tennis non. `_espn_fenetre_entre` produit TOUJOURS une plage (±1 jour),
et `_dans_fenetre` ne savait pas lire une fenêtre d'un seul jour.

Fait : `core/score_sources._espn_events` interroge les chemins `tennis/*` UN
JOUR À LA FOIS (plafond 10 jours), dédoublonne les matchs par id entre jours
et entre chemins (atp et wta rendent le même tournoi) ; `_dans_fenetre` lit
`A` comme `A-A`. Rejoué en réel après correction : 246 matchs en fenêtre,
Shelton–Shapovalov couvert ET réglé 1-0 par le drapeau `winner`. Coût : 3
requêtes ESPN par chemin au lieu d'une (budget 400/jour, sans effet mesurable).
⚠️ Ce diagnostic a été fait en appelant `fixtures_espn` depuis le Codespace,
avec les credentials locaux chargés : `core/daily_quota` a donc compté ces
~12 requêtes sur le compteur ESPN de PRODUCTION
(`meta.quota_espn_results_20260905`). Sans conséquence à 400/jour, mais c'est
l'entrée « un script de diagnostic dépense les budgets de production » qui se
répète : sonder ESPN avec `urllib` nu, jamais par `_get_json`.
Gardiens : `tests/test_score_sources.py::TestESPNTennisParJour`,
`tests/test_perimetre.py::TestTennisESPN`.

### La relance des expirés vidait TheSportsDB à 14:41 : un lot figé sur une cadence disparue (2026-09-06)

Symptôme : `meta.quota_tsdb_results_20260906` = 150/150 atteint à 14:41:11,
des 429 dès 05:05 ; « budget journalier atteint (150) — requête sautée »
8, 15, 14 et 14 fois aux audits de 14:40, 15:45, 19:00 et 20:49. La relance
des expirés, elle : 12 lignes par run, « 12 sans score », 0 réglé sur les
8 audits du jour. Les audits de la vague du soir (15:45 → 21:45) n'avaient
donc plus de repli TheSportsDB pour les recommandés — sans dégât ce jour-là,
ESPN et LiveScore ont réglé les 4 recommandés éligibles.

Cause : `core/relance_expires.py` portait `RELANCE_BUDGET = 12`, commenté
« 12 × 4 audits/jour = 48 relances/jour ». Le 05/09 l'audit est passé de 6 h
à 3 h (`audit.yml`, cron `45 */3`) : `TSDB_RETRY_WINDOW_H` a été recalé à la
main, le lot de relance non — 96 relances/jour. Stock réel, mesuré en base :
7 signaux expirés (4 fantômes) retentés à CHAQUE run (hors curseur :
`limit(budget)` par `match_time` desc), plus 28 lignes de ledger expirées
(21 fantômes) sous curseur. Une ligne sans date coûte jusqu'à six requêtes
TheSportsDB (recherche par équipe, 2 candidats par côté, puis les derniers
événements de chacun). Et le module ignorait `is_shadow`, alors que l'audit
refuse TheSportsDB aux fantômes depuis le 05/09 (entrée « Le règlement
servait les fantômes avant les recommandés »). C'est la classe de l'incident
du 04/09 — TheSportsDB saturé par des lignes irrécupérables — déplacée un
étage plus bas, dans la relance.

Fait :
  - `core/constants.AUDIT_INTERVAL_H = 3` : la cadence de l'audit écrite UNE
    fois ;
  - `RELANCES_PAR_JOUR = 48` et `RELANCE_BUDGET = ceil(48 × AUDIT_INTERVAL_H
    / 24)` = 6 par run, dérivé (l'override `RELANCE_EXPIRES_BUDGET` reste un
    outil d'opérateur, pas un réglage courant) ;
  - `_tsdb_ok()` : un fantôme — signal ou ligne de ledger, la colonne
    `is_shadow` est désormais lue — ne reçoit jamais TheSportsDB ; un
    recommandé seulement tant que `score_sources.tsdb_budget_restant()`
    dépasse la moitié du budget (`RELANCE_TSDB_RESERVE = 0.5`), la seconde
    moitié appartenant au règlement frais ;
  - le compte-rendu affiche « N sans TheSportsDB ».
CE QUI NE CHANGE PAS : les voies gratuites (ESPN, LiveScore, MLB statsapi)
restent tentées pour tout le monde, fantômes compris ; rien n'est jeté
(règle n°9).
⛔ Ce qui se dépense « par audit » se DÉRIVE d'`AUDIT_INTERVAL_H`, jamais
d'un nombre qui fige la cadence — la règle 6 (listes qui divergent)
appliquée à un multiplicateur. Recaler la constante, jamais ce qui en dérive.
Mesure attendue : l'heure de saturation de `meta.quota_tsdb_results_<jour>`
(ne doit plus arriver, ou après 21:45) et le compteur « sans TheSportsDB »
dans les logs d'audit.
Gardiens : `tests/test_audit_cadence.py` (constante = cron `*/N`
d'`audit.yml` ; lot × audits/jour ≤ 48 ; doc opérateur alignée sur le cron),
`tests/test_relance_expires.py::TestTheSportsDBReserveALaRelance`.

### Un fantôme introuvable peignait l'audit en rouge : le contrat comptait les fantômes comme éligibles (2026-09-06)

Symptôme : deux runs Predator Audit en échec — 11:20 (run 34029952770) et
14:40 (run 34039898495) — avec « PAIM AUDIT — 1 signals pending
(0 recommandés, 1 fantômes, sans TheSportsDB) » → « RETRY LATER | CD Everton
Vina del Mar vs CD Universidad Catolica » → « AUDIT STÉRILE — 0 réglé sur
1 éligibles » → « RUN STÉRILE [audit] », exit 1, et deux alertes Telegram
« Audit stérile ». Signal 9978, Chile Primera, fantôme, coup d'envoi 05/09
21:30, « No score yet » sur les 8 audits du jour, expiration à KO+36 h.

Cause : `audit_engine.run()` passait `settlement_eligible=len(pending)` au
contrat de fin (`core/run_contract.verdict_de_fin`), fantômes compris —
alors que depuis le 05/09 le pipeline refuse sciemment TheSportsDB aux
fantômes. Un fantôme seul que les voies gratuites n'ont pas n'est pas une
contradiction interne, c'est le fonctionnement documenté. Tout audit où il
était seul en attente sortait rouge : un faux rouge qui aurait masqué un
vrai stérile jusqu'au 07/09 09:30.

Fait : éligibles au sens du contrat = les RECOMMANDÉS en attente
(`recommandes = len(pending) - fantomes`) ; réglés = tout ce qui l'a été,
fantômes compris (un fantôme réglé prouve que les sources répondent).
`_signaler_audit_sterile` (alerte Telegram + marqueur
`meta.settlement_starved_at`) reçoit le même compte ; un audit où seuls des
fantômes restent sans score logue « pas un audit stérile » et sort vert.
CE QUI NE CHANGE PAS : un recommandé sans score, seul ou parmi d'autres
recommandés, rend toujours l'audit rouge.
⚠️ Ne pas « corriger » en rouvrant TheSportsDB aux fantômes pour faire
disparaître le rouge : c'était le COMPTE du contrat qui était faux, pas la
réserve du 05/09.
Gardiens : `tests/test_audit_priorite.py::TestLeContratNeCompteQueLesRecommandes`
(`run()` joué à blanc, sans réseau),
`tests/test_contrat_de_fin.py::test_laudit_appelle_le_contrat_sur_ses_propres_compteurs`.

### titan007 rendait des 404 sans dénominateur, et n'avait pas de critère de retrait (2026-09-07)

Symptôme : le bilan de santé du 07/09 relève 3 à 10 avertissements
« `1x2d.titan007.com` — HTTP Error 404 » par scan standard, alors que la
source rend encore 24-33 matchs. Impossible de dire si c'est grave : le
warning ne donne ni le sid ni le nombre de fichiers demandés, et titan007 —
entrée le 2026-08-20, AVANT la règle 13 — n'avait aucun critère de retrait
écrit. C'est exactement le cas que la règle 13 vise : une source qu'on ne
sait ni garder ni retirer sur une mesure.

MESURÉ (10 runs `Scan standard`, 06-07/09) : samedi 06/09, 750 matchs au
calendrier, 40/40 avec prix sharp, 0 404 sur 7 cycles ; lundi 07/09, ~255 au
calendrier, 24-33 matchs (20-30 sharp), 3-10 404 sur 40 demandés. Les 404
n'apparaissent que sur le calendrier mince : le cap de 40 atteint alors des
matchs dont le fichier de cotes n'existe pas encore. Qualité de données, pas
une panne ; rien à corriger côté source.

Fait :
- la ligne de bilan porte le dénominateur : « E sans cotes (404/vide) sur
  D demandées », et le warning donne l'URL complète (donc le sid) ;
- la docstring de `core/titan007.py` porte le CRITÈRE DE RETRAIT daté :
  médiane < 10 matchs avec prix sharp par cycle, ou > 50 % des fichiers
  demandés sans cotes, sur 7 jours consécutifs de scans standard.

Gardiens : `tests/test_titan007.py::test_le_bilan_compte_les_matchs_sans_cotes`,
`::test_le_critere_de_retrait_est_ecrit_et_la_source_est_au_registre` (tombe
si la source quitte `CALL_ORDER` ou si le critère quitte la docstring, l'un
sans l'autre).

### Le chien de garde lui-même s'est tu : Cloudflare ne l'invoquait plus (2026-09-11)

Symptôme : aucun `workflow_dispatch` de 07:31 à l'après-midi (0 en 5 h, contre
35 sur les 19 h précédentes). Le créneau standard 11:03 n'a jamais été servi,
trois reprice horaires et 14 ticks de closing line sur 15 ont sauté, l'audit a
eu un trou de 6 h 33 — et TOUS les runs livrés étaient verts. Le digest
Telegram de 11:42 déclarait le moteur vivant : les crons GitHub, seuls, ont
livré le 09:03 à 10:47 (+1 h 44) et gardaient `last_scan` frais.

Cause : Cloudflare. `python scripts/ops.py watchdog` (écrit ce jour) : PAT
valide jusqu'au 25/09, cron `*/10` posé, secret `WATCHDOG_PAT` posé,
**101 invocations sur 24 h, 0 erreur, dernière à 07:xx** ; incident
cloudflarestatus.com « Workers Cron Triggers degraded — identified » ouvert
depuis le 09/09 19:17. Le Worker n'a pas planté : il n'a plus été appelé.
Rien dans le dépôt ne pouvait le voir — le chien de garde n'avait pas de
chien de garde, et rien ne répondait à « qui s'est tu : le PAT, le cron,
Cloudflare ? ».

Fait :
- `run_rapport.py` : le digest (toutes les 2 h, H+35) compare le dernier
  créneau `standard` DÛ (`scripts/ci_scan_mode.due_slot`) aux marques
  `meta.scan_standard_slot` / `scan_standard_slot_claim` et alerte « créneau
  HH:MM non servi (+N min) » au-delà de `CRENEAU_GRACE_MIN` = 20 min. C'est
  le CRÉNEAU qu'on surveille, pas la fraîcheur d'un fichier (règle dure
  n°12) ; la grâce est ≥ grâce du Worker + son tick (il sert en premier) et
  < au retard du cron GitHub seul (+28 à +104 min mesurés), pour que
  l'alerte parle du Worker et non de GitHub.
- `scripts/ops.py watchdog` : le seul diagnostic qui tranche — PAT et son
  expiration, cron et secret Cloudflare, invocations 24 h (GraphQL), incidents
  Cloudflare ouverts sur Workers, dernier dispatch vu par GitHub, créneau dû
  servi ou non. `doctor` dit si les trois credentials sont là.
- Pas de second ordonnanceur : ajouter des schedules GitHub est l'erreur du
  2026-07-07, et un cron Vercel Hobby ne tire qu'une fois par jour. Pendant
  un incident Cloudflare, le rattrapage est MANUEL (`gh workflow run
  closing_line.yml` ; `scan.yml -f mode=reprice` ; `-f mode=standard`
  seulement si le créneau dû n'est pas servi — il paie).

Gardiens : `tests/test_rapport_digest.py::TestCreneauStandard` (le cas du
jour rejoué sur les marques réelles ; servi / réclamé / grâce / réclamation
expirée ; alerte seule dans le message ; grâce lue dans le JS du Worker).

### Le verrou `predator-signals-write` ne contient plus `closing_line.yml`

raison courante (« aucune ligne en commun ») est FAUSSE : `purge_rules`
(`_purge_old_signals`) supprime des lignes actives sur des critères de
qualité SANS filtre sur `match_time`, donc à coup d'envoi futur. Ce qui tient :
le settlement, lui, ne peut pas les toucher (`match_time` de part et d'autre
de `now`), et la purge ne peut que SUPPRIMER — Postgres sérialise déjà cette
course ligne par ligne. Au pire une écriture est perdue sur une ligne
condamnée. Le verrou n'achetait pas de correction, il achetait de l'attente
derrière un deep scan de 25 min.

### DEUX interpréteurs, subis et non choisis

`.python-version` + `vercel.json`
= **3.12** (l'image de build Vercel n'embarque PAS 3.11 — l'y « aligner »
casse le déploiement et laisse la prod sur le commit précédent, vécu le
2026-08-22) ; les 6 workflows, l'action `.github/actions/setup` (qui porte
désormais l'unique `setup-python` du dépôt) et le dev local = **3.11**.
Gardé par `tests/test_workflow_secrets.py`.

### Une suite verte ne prouve RIEN sur le déploiement

aucun test ne déploie.
Après toute retouche de `vercel.json`, `.python-version`, `requirements.txt`
ou `api/index.py` : `python scripts/ops.py vercel deployments | head -3`
(READY, pas ERROR) puis `curl .../api/health`.

### Secrets : `app_secrets` bat `os.environ`, même périmée

`core/secret_store.py` (table Supabase `app_secrets`) bat `os.environ` ;
une valeur périmée dans la table gagne quand même.


## Dashboard et base

### Quatre tables, trois vues, deux fonctions et 25 clés meta que plus aucun code ne lisait (2026-12-13)

Symptôme : aucun. C'est justement le problème. L'opérateur demande « corrige
les tables sans lecteur de code et vérifie supabase », puis « fais aussi le
nettoyage de tout ce qui ne travaille pas réellement ».

L'inventaire a été fait en lecture seule (pg_class, pg_proc, pg_index,
pg_policies, pg_depend). Chaque nom a ensuite été cherché dans tous les
`.py`, `.html` et `.js` du dépôt, tests exclus. Il trouve :

- des vues que `migrate_v10_24` décrivait déjà comme « lues par AUCUN code » ;
- `refresh_dashboard_stats()`, qui rafraîchissait une vue matérialisée
  disparue : appelée, elle aurait levé une erreur ;
- un index unique sur le ledger, en double et créé hors du dépôt ;
- les 170 alias `team_aliases` d'odds500, une source retirée le 2026-09-03 ;
- 12 clés meta de l'IA, d'api-sports, de 7M et du digest ;
- 13 clés `scan_paid_*` et `oddsapi_exec_*` des neuf ligues de
  `LIGUES_RETIREES`.

Cause : chaque retrait (bankroll, odds500, 7M, api-sports, IA, ligues)
emportait son code mais pas ses objets en base. Rien ne relit la base contre
le code. Un objet orphelin ne casse rien, donc il ne se voit jamais.

Correctif :

- `sql/migrate_v10_28_menage_orphelins.sql` : une transaction, aucun
  CASCADE, un SELECT témoin et un bloc RESTAURATION ;
- `sql/migrate_v10_29_meta_ligues_retirees.sql` : la NBA, SUSPENDUE et non
  retirée, garde ses deux clés.

Les deux migrations ont été appliquées le 2026-12-13 puis vérifiées en base :
0 objet restant, meta passe de 1 069 à 1 044, les conseillers Supabase sont
sans alerte nouvelle. Avant l'application, tout ce qui partait a été copié
hors du dépôt dans `~/predator_sauvegardes/2026-12-13_menage_orphelins/` :
lignes, définitions des vues, fonctions, index et politiques.

Ce qui reste, et pourquoi :

- aucune ligne de RÉSULTAT n'a été touchée (règle dure 9). `signals`, le
  ledger et leurs archives, `brier_scores` et `wiz_avis` sont intacts ;
- les deux index jamais lus de `ai_learning_ledger_archive` sont gardés : ils
  servent la RESTAURATION ;
- les clés datées (`quota_*`, `closing_causes_*`…) ne sont pas listées ici :
  `core/meta_retention.py` les purge déjà à 60 jours.

Règle : **un retrait de source, de page ou de ligue emporte ses objets en
base dans le même lot**. Il faut une migration qui les nomme, ou une ligne
dans `core/meta_retention.py` pour une clé datée. Sinon la base garde la
mémoire d'un code qui n'existe plus.

### Le navigateur réécrivait les couleurs : l'opérateur ne voyait pas ce qui était codé (2026-12-12)

Symptôme (capture du téléphone de l'opérateur, Brave Android, session de
modernisation de l'interface) : « TOTAL », « HCAP », « vu 12:50 », « matchs »
et le nom de la LIGUE sortaient plus CLAIRS que le nom du match. Dans
`api/static/css/predator.css` ces textes étaient en `--t3`, le gris le plus
sombre.

Cause : aucun des six gabarits ne déclarait `color-scheme: dark` (ni balise
meta, ni `:root`) ; le mode nuit du navigateur réécrit alors les textes
sombres en clair. Et les deux gris étaient illisibles tels que codés.

MESURÉ le 2026-12-12 : `--t3: #252838` sur `--bg1: #0b0b12` = contraste
1,3:1 ; `--t2: #565a7a` = 2,9:1. Rendu local brut (Chromium sans mode nuit,
360 px, données de production) : les mêmes libellés y sont quasi invisibles,
à l'inverse de la capture. Ce que l'opérateur voyait n'était écrit nulle
part et changeait d'un navigateur à l'autre.

Fait : `color-scheme: dark` déclaré (meta dans les six gabarits + `:root`) ;
`--t2` à `#8E93B5` (6,5:1), `--t3` à `#5F6488` (3,4:1) ; les informations
utiles posées en `--t3` (type de marché, âge de la cote, compteurs,
intervalle de Wilson `.ci`) passées en `--t2` ; `theme-color` et manifeste de
`#00E87F` à `#030305` (le fond). Même lot, dispositions inchangées : traits
translucides, badges et puces en aplat, halos néon retirés, icônes dessinées
(`.ic`, masques CSS) à la place des glyphes `▶ ⚠ 🎯 ↻` dont le dessin
dépendait de la police du téléphone, plancher de 10 px, `.perf-table` /
`.sec-hdr` définis une seule fois dans predator.css (ils étaient recopiés
dans performance.html et wiz.html). `DASHBOARD_VERSION` 10.8 → 10.9.
Deux défauts anciens corrigés au passage : les boutons du calculateur
/system sortaient avec le fond BLANC du navigateur (system.css n'embarque pas
le reset de Tailwind) ; la poignée de la fiche mobile s'affichait aussi sur
grand écran (la règle de base venait après la media query et l'écrasait).

Pas fait : `assets/system.jsx` non retouché (pas de reconstruction) ;
l'entrée de la fiche est animée en CSS pur, le JS pose toujours
`style.display` parce que `softReload` le lit ; les emoji de sport restent
(table injectée, règle n°6). **À VÉRIFIER après déploiement** : le rendu sur
le téléphone de l'opérateur, mode nuit activé puis désactivé — non mesuré.

Suite du même jour : l'accueil convainc l'opérateur, les autres pages moins
(« si on modernisait les polices »). Trois familles montrées sur planches
(Geist + Geist Mono, Inter seul, Manrope seul) ; il choisit **Geist + Geist
Mono**, et de GARDER les glyphes des titres (`▼ PERFORMANCE`, `■ GLOBAL`).
Les mots restés en chasse fixe sur /performance, /wiz et /system en sortent
(même règle que l'accueil). Les familles vivent à deux endroits — `--font` /
`--font-data` et le lien Google Fonts de chaque gabarit : un gardien les
tient ensemble, sinon la page retombe sur la police du système sans erreur.
Une fois Geist + Geist Mono en production, l'opérateur tranche encore :
« aucune trace des anciennes polices, change-les toutes » — les chiffres en
chasse fixe gardaient l'allure d'avant. **Geist seul** : `--font-data` nomme
la même famille, l'alignement vient de `tabular-nums` sur `body` (MESURÉ :
avec Geist « -+:%/ » gardent leur largeur, seuls les chiffres changent).
L'intitulé du match passe de 11 px gris à 14 px en `--t1`, la ligue dessous.

⚠️ Ne jamais retirer `color-scheme: dark`. Ne jamais poser une information
utile en `--t3`. `font-variant-numeric: tabular-nums` est sur
`body` parce que Geist n'élargit que les chiffres ; celle d'Inter élargissait
aussi le trait d'union (« Nancy - Lorraine ») : à REMESURER avant de changer
de famille. Jamais de chasse fixe (`--font-data` = même famille que `--font`).

Même jour, quatrième retour : « date et heure trop petit alors que c'est
super important ». Cause : dix-sept tailles choisies règle par règle (10,
10.5, 11, 11.5, 12…), sans rang — la date du match (10 px) était plus petite
que le badge voisin. Les tailles sont devenues des RÔLES : `--fs-cap` 11,
`--fs-sub` 12, `--fs-txt` 13, `--fs-tit` 14 (intitulé du match, DATE ET
HEURE), `--fs-cle` 16 (ce qui se joue : sélection, cote, edge). Sous 18 px,
plus aucun nombre dans la feuille de style ni dans les gabarits. Sur `/wiz`
le coup d'envoi n'était que le JOUR sous la cote, l'heure en infobulle : il
est écrit en clair (jour + heure locale) sous l'intitulé. Date et compte à
rebours forment un bloc insécable (`.sig-quand`). `/system` (Tailwind,
compilée) ne lit pas l'échelle : plancher 11 px gardé à part.

⚠️ Une taille de texte se choisit par l'importance de l'information pour
celui qui parie, pas par la place disponible : si ça ne tient pas à 320 px,
resserrer les écarts, pas le texte.

Gardien : `tests/test_charte_visuelle.py` (thème déclaré, contraste CALCULÉ
des jetons, échelle de tailles par rôle, date/heure au rang de l'intitulé,
icônes dessinées, barre d'état = fond) et
`tests/test_perf_page.py::test_les_tableaux_ne_heritent_plus_de_la_largeur_minimale_du_ledger`.

### La fonction tournait sur un autre continent que la base (2026-11-28)

Symptôme (plainte opérateur du 2026-11-28) : « Predator est lent au
démarrage, les liens aussi chargent lentement ».

MESURÉ le 2026-11-28 avant correctif, par curl sur
`https://predator-two.vercel.app`, temps jusqu'au premier octet : `/` 3,08 s
au premier appel puis 0,40 à 1,40 s ; `/performance` 3,71 à 4,43 s À CHAQUE
chargement ; `/ledger` 1,12 à 1,16 s ; `/audit` 0,76 à 0,83 s ; `/api/health`,
qui ne fait aucune requête en base, 0,13 s.

Trois causes :
1. La fonction Vercel tournait à Washington : en-tête
   `x-vercel-id: lhr1::iad1::…`, réglage projet
   `serverlessFunctionRegion = iad1` — le défaut Vercel, jamais choisi. La
   base Supabase (projet `chnyxeyqpdipeogirrpu`) est en `eu-north-1`,
   Stockholm (lu sur l'API de gestion Supabase). Chaque requête SQL
   traversait l'Atlantique. Contre-mesure : la même route `/performance`,
   exécutée depuis un poste en Angleterre contre la même base, prenait 1,15 s
   (9 requêtes ≈ 0,11 s chacune) contre 3,7 s en production.
2. `/performance` relisait tout le ledger à chaque chargement, y compris à
   chaque changement de mois dans le menu : 3 pages de `_ledger_par_pages` +
   6 lots de `_coups_d_envoi` = 9 requêtes à la suite, 2 045 lignes, 1,76 Mo
   de JSON (29 colonnes en `select *`). C'est le cumul depuis août du
   2026-11-25 (commit 25c6548) qui a fait passer la lecture de trois mois à
   tout l'historique ; le coût croît de ~600 lignes par mois.
3. `/manifest.json` et `/favicon.ico`, liés par les cinq gabarits, étaient
   servis par des routes hors `/static/` et partaient donc en `no-store` :
   deux invocations de la fonction par navigation. Les fichiers de `/static/`
   n'étaient gardés au CDN que 10 minutes (le CDN suivait `max-age=600`).

Écarté par la mesure, à ne pas re-diagnostiquer : le client `supabase` n'est
PAS la cause du démarrage lent. Import mesuré avec bytecode : flask seul
0,15 s, flask + postgrest 0,30 s, flask + supabase 0,41 s, `api.index` entier
0,46 s — remplacer le client par postgrest nu gagnerait 0,1 s. Sans bytecode
l'import entier coûte 1,74 s, dont 1,11 s pour flask seul.

Correctif (commit dbb7719, fusion 2258982, run CI 46178197566, déploiement
Vercel `predator-13xmj1hjm` READY à 18:53 UTC) :
- `vercel.json` : `"regions": ["arn1"]` — Stockholm, même centre de données
  que la base. Vérifié après déploiement : `x-vercel-id: lhr1::arn1::…`.
- `api/index.py`, `_lecture_ledger(sb, depuis)` : le couple (lignes du
  ledger, coups d'envoi) est gardé 60 s en mémoire du processus
  (`_LECTURE_LEDGER_TTL_S`), une seule fenêtre gardée ; une panne du ledger
  remonte et ne mémorise rien. Le ledger ne bouge qu'à l'audit (toutes les
  3 h).
- `api/index.py`, `_politique_de_cache(chemin)`, fonction pure appelée par
  `no_cache` : fichiers figés (`/static/`, `/manifest.json`, `/favicon.ico`)
  en `public, max-age=600, s-maxage=31536000` ; page sans donnée (`/system`)
  en `public, max-age=0, s-maxage=31536000, must-revalidate` ; tout le reste
  en `no-store` ; une réponse d'erreur (statut ≥ 400) n'est jamais mise en
  cache. Le cache du CDN Vercel est propre à chaque déploiement : un
  déploiement neuf repart de zéro, d'où la durée longue sans risque de
  périmé.

MESURÉ après correctif, même commande curl, déploiement 2258982 : `/` 0,12 à
0,14 s à chaud ; `/performance` 1,02 s à la première lecture puis 0,09 à
0,11 s ; `/performance?mois=2026-10` 0,10 s ; `/ledger` 0,17 à 0,23 s ;
`/audit` 0,15 à 0,18 s ; `/system`, `/manifest.json`, `/favicon.ico` et le
CSS 0,02 à 0,08 s, `x-vercel-cache: HIT`. Le démarrage à froid d'après
correctif n'est PAS encore mesuré au moment de la rédaction : à relever sur
le premier appel après un déploiement.

Ce qui n'a PAS été fait :
- le démarrage à froid lui-même (réveil de l'instance + imports Python) n'est
  pas supprimé ; seule la part « requêtes transatlantiques » l'est ;
- le client `supabase` reste : 0,1 s à gagner, voir la mesure plus haut ;
- les polices Google (lien bloquant dans les cinq gabarits) sont laissées :
  `display=swap` est déjà posé, et les rendre asynchrones ferait clignoter la
  police à chaque navigation.

⚠️ Ne pas retirer `regions` de `vercel.json` ni « revenir au défaut » : le
défaut est `iad1`. Si la base change de région, la fonction suit.
⛔ Ne JAMAIS poser `s-maxage` ni `stale-while-revalidate` sur une page ou une
API portant une donnée (`/`, `/performance`, `/ledger`, `/audit`, `/api/*`) :
un signal périmé affiché comme actif est un faux pari. `/system` n'est au CDN
que parce que sa route ne passe rien au gabarit ; le jour où elle lit la
base, elle sort de `_PAGES_SANS_DONNEE`.
⚠️ Le cache NAVIGATEUR des fichiers statiques reste à 10 minutes : pas
d'empreinte dans les noms de fichiers, un cache navigateur long garderait un
CSS périmé.
⚠️ Les lignes rendues par `_lecture_ledger` sont celles de la mémoire : ne
jamais les modifier en place (`avec_date_du_match` les copie).
Gardiens : `tests/test_dashboard_vitesse.py::TestLaFonctionVitPresDeLaBase`,
`::TestLectureDuLedgerMemorisee`, `::TestPolitiqueDeCache` ; branchement de
la route : `tests/test_perf_date_du_match.py::TestBranchement::test_la_route_lit_les_coups_d_envoi`,
`tests/test_perf_mois_ligues.py::TestBranchement::test_la_route_utilise_les_fonctions_pures`.
Invariants portés dans `AUDIT.md` §2.

### Porte par mot de passe : construite puis RETIRÉE le même jour (2026-11-17)

Constat de l'audit de sécurité du 2026-11-17, mesuré sur la production et
TOUJOURS VRAI : `/`, `/ledger`, `/audit`, `/performance`, `/system` et
`/api/signals?all=1` répondent 200 à n'importe qui, l'URL figure dans le
dépôt (public), et un visiteur peut POSTer `/api/scan` — une demande
manuelle est exemptée du garde « créneau déjà servi »
(`scripts/ci_scan_mode.py`, `not manual`), donc chaque tick horaire gratuit
peut être promu en scan payant, jusqu'à 24 par jour.

Fait puis défait : une porte par mot de passe (`before_request`, cookie
signé, `DASHBOARD_PASSWORD`) a été déployée (d0938b9), vérifiée en
production, puis RETIRÉE le même jour sur décision opérateur (« laisse
tomber, annuler aussi le mot de passe »), avec les quatre en-têtes de
sécurité livrés dans le même commit. Le passage du dépôt en privé a été
abandonné au même moment : un dépôt privé gratuit n'offre que 2 000 minutes
Actions par mois contre ~6 000 à 7 000 consommées.

Règles :
- Ne pas reproposer de mot de passe, de double authentification ni de
  passage en privé : décisions opérateur, comme la bankroll du 2026-09-09.
- Le dashboard public est un choix assumé, pas un oubli à « corriger ».
- Ce qui reste ouvert et ne dépend pas de ce choix : le jeton Telegram de
  l'historique git (commits 20a6af6, 65df9d3) est à révoquer chez BotFather.

### Le même match de tennis en deux cartes : deux sources, deux heures, deux ordres de nom (2026-10-02)

Symptôme (capture opérateur du 2026-10-02, 12:48) : « 5 matchs » en bandeau
pour 4 réels. « Xinran Sun vs Cristina Bucsa · WTA - Beijing, China », 03/10
03:00, et « Sun Xinran vs Cristina Bucsa · WTA China Open », 03/10 07:30, sur
deux cartes séparées.

Cause : le même match du China Open arrive par odds-api.io (signal 10654,
bet365, vainqueur Bucsa) et par OddsAPI (10666, 1xbet, Under 20.5).
1. `api/index._group_key` regroupait sur le libellé EXACT : l'ordre des mots
   du nom de la joueuse suffisait à faire deux cartes.
2. `run_engine._meme_match_reel`, la garde d'émission des jumeaux, exigeait
   les coups d'envoi à 30 minutes près. Un tournoi de tennis publie un ordre
   de jeu : une source donne l'ouverture de la session (03:00 UTC = 11:00 à
   Pékin), l'autre une estimation. Elle ne voyait donc pas ce jumeau — ici
   sans dégât, les deux paris étant de familles différentes (côté, total),
   mais le MÊME pari venu des deux sources serait sorti deux fois.

MESURÉ le 2026-10-02 : écart de 4 h 30 entre les deux sources ; Sofascore
annonçait 06:30 UTC pour ce match, aucune des deux heures n'est donc sûre.
`strict_team_match` : « Xinran Sun »/« Sun Xinran » passe de justesse, mais
« Qinwen Zheng »/« Zheng Qinwen », « Xinyu Gao »/« Gao Xinyu », « Yafan
Wang »/« Wang Yafan » sont refusés. Rejeu sur les 11 matchs de tennis de
`signals` : une seule paire appariée, celle-ci.

Correctif : la fonction vit dans `core/match_reel.py`, partagée par le moteur
et le dashboard. Pour le tennis seulement : fenêtre de 12 heures
(`JUMEAU_FENETRE_MIN_PAR_SPORT`) et noms comparés sans tenir compte de
l'ordre des mots ; les DEUX camps restent exigés. `_group_by_match` cherche
la carte par le match réel après la clé exacte ; quand les jambes
n'annoncent pas la même heure, la carte montre la plus tôt et une puce
« heure ≈ » porte les heures en infobulle. `_actifs_des_matchs` lit les
actifs sur la plus large fenêtre des sports candidats.

Ce qui n'a PAS été fait : aucune des deux heures n'est corrigée en base, et
la question « quelle source dit vrai sur l'heure du tennis » reste ouverte
(remesure prévue vers le 2026-10-20). Le règlement du tennis compare encore
les noms avec `strict_team_match` seul : un joueur écrit nom de famille en
premier par la source de cotes peut ne pas s'apparier à ESPN — non mesuré.
`strict_team_match` rapproche aussi « Xinyu Wang » et « Xiyu Wang », deux
joueuses distinctes ; seul le contrat des deux camps l'empêche de nuire.

⚠️ Élargir une fenêtre fait REFUSER des signaux : toute entrée de
`JUMEAU_FENETRE_MIN_PAR_SPORT` se justifie par une mesure et un test.
Gardiens : `tests/test_match_reel.py`,
`tests/test_dashboard_groups.py::TestLeMatchReelPasLeLibelle`.

### /performance découpait ses mois au jour du RÈGLEMENT, et annonçait « depuis août » sans août (2026-10-02)

Symptôme (capture opérateur du 2026-10-02, 12:10) : carte « Octobre 2026 »
à 7 gagnés – 7 perdus, −2,1 u, et un historique d'octobre de 14 lignes dont
trois datées « 30/09 ». En haut de page, « depuis août 2026 » au-dessus de
117–80, qui n'était que septembre + octobre.

Cause 1 : `core/perf_view.py` lisait `created_at` — le jour du RÈGLEMENT —
dans `filter_rows`, `rows_of_month` et `monthly_summary`. Le correctif du
30/09 (« horaires faux ») n'avait daté au match que la COLONNE de
l'historique (`avec_date_du_match`) : la page affichait la date du match dans
une liste découpée par date de règlement. Un match du soir se règle après
minuit, donc chaque fin de mois déverse ses derniers paris dans le suivant.
Cause 2 : « depuis août 2026 » était écrit en dur à quatre endroits
(`templates/performance.html` ×3, `api/index.py`), alors que la fenêtre
glissante `PERF_MONTHS_SHOWN` (2 mois) a quitté août le 1er octobre.

MESURÉ le 2026-10-02 en base (ledger joint à `signals`) : réglés en octobre
mais joués en septembre, 2 WIN + 1 LOSS recommandés (New York RB–St. Louis,
Cienciano–Los Chankas, Independiente CG–Nacional) ; réglés en septembre mais
joués en août, 1 WIN + 1 PUSH recommandés et 7 fantômes. Page rendue en local
sur les données réelles après correctif : octobre 5–6, −2,6 u, IC 21–72 ;
septembre 111–74, +9,1 u ; bandeau 116–80 ; aucun « 30/09 » dans l'historique
d'octobre (11 lignes), aucun mois étranger dans celui de septembre (185).

Correctif : `mois_de(r)` — le mois du MATCH, repli sur le règlement quand le
signal n'est plus là — est la SEULE lecture du mois (fenêtre, cartes, mois
choisi, fantômes par carte). La route date TOUTES les lignes avant de filtrer
(`_coups_d_envoi` par lots de 200 identifiants) ; `depuis_label()` dérive le
libellé du plus ancien mois affiché.

Suite du même jour, sur instruction de l'opérateur (« règle tout ça ») :
- la fenêtre passe de 2 à 3 mois (`PERF_MONTHS_SHOWN`), août revient au menu.
  Elle porte alors 1 018 lignes (août 586, septembre 416, octobre 16) : le
  `limit(1000)` de la route aurait tronqué les 18 plus anciennes sans le dire
  — remplacé par une lecture paginée (`_ledger_par_pages`, une requête NEUVE
  par page, tri secondaire sur `id`) ;
- le « 100 % résolus » ignorait les lignes `closed` : voir « `closed` était un
  score manqué que personne ne comptait ni ne relançait », section Règlement.
Rendu local sur les données réelles : août 113–73, +4,7 u, IC 54–68 ; bandeau
229–153, +11,2 u ; résolus 976 sur 1 018 (96 %).

⚠️ La borne SQL de la route reste sur `created_at` : un match se règle après
son coup d'envoi, elle n'écarte donc aucune ligne d'un mois affiché.
⛔ Plus aucun `created_at[:7]` pour ranger une ligne dans un mois : `mois_de`.
Gardien : `tests/test_perf_mois_au_match.py`.

### Deux DELETE de la purge n'étaient pas scopés `status='active'` (2026-09-29)

Trouvé en lisant `run_engine._purge_old_signals` pendant l'audit du
2026-09-29 : le nettoyage « legacy » des `market_key` `totals`/`spreads`
nus et celui du foot « Moneyline » supprimaient SANS `status='active'`.
MESURÉ en base le même jour : aucune ligne n'y répondait (`market_key` :
h2h, spreads_home/away, totals_over/under seulement ; 0 « Moneyline ») —
aucune perte. Mais le jour où un de ces libellés serait revenu, la purge
aurait détruit des lignes RÉGLÉES, la panne qui a affamé le ledger des
mois durant. Scopés ; le log « Purged: legacy soccer Moneyline », écrit à
chaque run sans rien retirer, disparaît.
Même passe : `meta.alert_signal_*` (dé-doublonnage Telegram, TTL 24 h) —
191 clés, ~8 par jour, jamais retirées — purgées après 7 jours ;
`ops.py status` les compte au lieu de les lister.
Gardien : `tests/test_tier2_toujours.py::TestLaPurgeNeToucheQueLesActifs`
(échoue sur la version précédente : deux DELETE non scopés).

### Le dashboard écrit DEUX fois

`/api/scan` (demande de scan dans `meta`,
cooldown 120 s) et `/api/audit/run` (déclenche `audit.yml`). Cette dernière
exige `DASHBOARD_ADMIN_TOKEN` et ÉCHOUE FERMÉ depuis le 2026-08-22 — elle
était ouverte à tout Internet. Ne pas « réparer » son 401 en retirant la
garde.

### Trois zéros à l'écran, deux étaient faux (2026-08-28)

Dashboard à 12:41 UTC : « 0 matchs », « Aucun signal haute valeur », « Prochain
scan automatique : — ». Un seul de ces trois constats était vrai (0 signal —
résultat de marché, sources saines, 41 matchs tous écartés à EV négative).
Les deux autres étaient des artefacts, et ils se cumulaient précisément sur la
page que l'opérateur regarde quand il n'y a rien :

1. **Le heartbeat du vrai scan était écrasé par le step REPRICE.** Le scan
   golden écrivait « 41 matchs » à `meta.last_scan` ; six secondes plus tard le
   step REPRICE du même tick, cache expiré → exit, réécrivait « 0 matchs ».
   Un tick qui n'a pas scanné rafraîchit désormais `at` (preuve de vie, le
   test REPRICE l'exige) mais CONSERVE les comptes du dernier scan réel —
   `_heartbeat(sb, now, None, None)` sur les trois sorties anticipées.
2. **L'état vide tuait tout le script du template.** La branche « aucun
   signal » ne rend ni `#sport-chips` ni `#signals-list`, mais l'init des
   filtres tournait inconditionnellement : TypeError, et tout le bloc script
   restant mourait — dont le compte à rebours « prochain scan », laissant les
   deux textes de repli figés (« — » en bas, « prochain <30min » en haut, qui
   n'étaient PAS une divergence de données mais deux victimes du même crash).
3. **Et ce compte à rebours mentait de toute façon** : il visait :00/:30 en
   dur alors que le tick golden est horaire depuis le 2026-07-23 — une liste
   recopiée qui avait divergé (règle n°6). Les instants de tir sont désormais
   DÉRIVÉS de `scripts/ci_scan_mode.py::CRON_MODES` par `api/index.py`
   (`_scan_cron_specs`) et injectés dans le template ; un cron d'une forme
   nouvelle lève à l'import, jamais en silence à l'écran. C'est l'heure
   PLANIFIÉE : le scheduler GitHub sous-livre, le chien de garde rattrape.

Gardiens : `tests/test_reprice_mode.py::test_reprice_empty_cache_preserves_last_scan_counts`,
`tests/test_dashboard_sports.py::TestCompteARebours`.

### Le digest Telegram annonçait un pari sur un match commencé (2026-08-28)

15:20 UTC, digest « APRÈS-MIDI » : « FK Akron Tolyatti vs CSKA Moscow ·
15:00 UTC → CSKA @ 1.39 · valeur +6.1% ». Coup d'envoi vingt minutes plus
tôt. Le signal était légitime (émis 14:27, T-33 min, CLV réel +5 %) — mais
`run_rapport` filtre `status='active'` et `created_at` dans les 2 h, jamais
`match_time` : `active` ne tombe qu'à l'audit, toutes les 6 h. À 17:03 le
dashboard disait « 0 sig » pour le même signal, parce que LUI filtre
`match_time > now` (`api/index.py::_is_playable`) — deux lecteurs, deux
règles, et l'opérateur qui demande « où sont mes signaux ? ».
Correction : `run_rapport._a_venir` — même règle que le dashboard. Un signal
sans coup d'envoi lisible est conservé (on ne sait pas), pas jeté.
Gardien : `tests/test_rapport_signaux_a_venir.py`.

### Les fantômes s'affichaient sur le dashboard comme des paris à poser (2026-09-03)

Depuis le 2026-08-04, les signaux de la golden hour (< T-2h) sont FANTÔMES :
mesurés, réglés, appris, mais retirés de Telegram (`SHADOW_GOLDEN_HOUR`,
`run_engine._shadow_partition`). Le fantôme n'était qu'un filtre sur la liste
envoyée à Telegram ; la ligne partait en base en `status='active'` SANS
MARQUEUR (le commentaire de `SHADOW_SPORTS` le disait : « rien ne les
distingue au niveau de la ligne »). Or `/`, `/api/signals` (donc `/system`) et
`/audit` listent `status='active'` : ils montraient les fantômes comme des
paris à poser. L'opérateur pariait dessus depuis le dashboard, et perdait sur
la tranche que le système avait mesurée perdante. Mesuré le 2026-09-03 sur
septembre : 17 des 27 actifs, 19 des 22 réglés étaient des fantômes (8–11).

Trois anomalies corrigées ensemble :

1. **Le fantôme devient une colonne** — `signals.is_shadow` + `shadow_reason`,
   `ai_learning_ledger.is_shadow`, mêmes colonnes sur les deux archives
   (`sql/migrate_v10_12_signals_shadow.sql`, APPLIQUÉE : 189 signaux et 276
   lignes de ledger marqués, aucune supprimée). La partition tourne AVANT la
   persistance et marque chaque signal ; le dashboard, l'API et `/audit`
   filtrent `is_shadow = false` ; `log_to_ledger` recopie le drapeau, et
   `/performance` le préfère à la zone horaire (`perf_view.is_phantom`).
2. **La règle T-2h vaut par SIGNAL, plus seulement par mode de run** — la
   mesure du 2026-08-04 (39 % de réussite) portait sur la TRANCHE horaire, mais
   le fantôme n'était appliqué qu'au mode `golden` : un scan standard tiré à
   13:54 pour un match de 15:00 émettait un signal T-66 min recommandé, envoyé,
   affiché. `_shadow_reason` : `shadow_sport` → `golden_hour` → `t_minus_2h`
   (la raison `golden_hour` est partie avec le mode le 2026-09-03 — deux
   raisons, toutes deux par signal)
   (borne IMPORTÉE de `learning_layer._PLAYABLE_MIN_MINUTES`, règle n°6).
3. **Le rafraîchissement écrasait la mesure** — un re-scan du même
   (match, marché) réécrit `scanned_at` ; 309 lignes l'avaient postérieur à
   `created_at`. Conséquences : (a) le drapeau est FIGÉ à la première insertion
   (`_FIGES_AU_RAFRAICHISSEMENT`) — une recommandation envoyée à T-6h revue à
   T-1h par le tick golden ne devient pas fantôme, sinon le dashboard cacherait
   un pari déjà posé ; (b) `time_to_match_minutes` se mesure depuis
   `created_at`, plus depuis `scanned_at` — les lignes anciennes du ledger
   portent encore l'ancienne mesure (le backfill le dit), toute analyse par zone
   sur elles surestime les fantômes.

Le heartbeat `meta.last_scan.signals` compte désormais les RECOMMANDÉS :
« 12 signaux » pour 0 visible faisait chercher une panne d'affichage.
Gardien : `tests/test_signaux_fantomes.py` (partition avant `_save`, drapeau
figé, ledger, filtres, migration sans DELETE).

### Telegram après les fantômes : douze « Aucun signal actif » par jour, et le scan muet (2026-09-03)

Le 3 septembre au soir, l'opérateur : « toujours aussi peu de signaux, depuis
ce matin pauvreté encore ». Mesuré sur la journée : 18 signaux, tous
football, 11 recommandés, 7 fantômes (T-2h) ; les scans du soir (16:04,
19:50, 21:00) intégralement fantômes. Sur Telegram, la journée ressemblait à
ceci : le digest bi-horaire envoyait « 📭 Aucun signal actif dans les 2
dernières heures — le moteur scanne toutes les 2h, vérifiez Predator Engine »
(un workflow qui n'existe plus, une cadence qui n'est plus la bonne) douze
fois par jour, tandis que les scans standard intégralement fantômes se
taisaient — l'opérateur ne savait pas s'ils avaient tourné. Et un pari
recommandé à 04:53 pour 18:45 (Toulouse–Lille) n'a été annoncé qu'une fois,
dans le digest de 06:35 : la fenêtre `created_at` de 2 h l'écartait ensuite,
alors que la doc promettait « les paris encore jouables ».

Trois corrections, une règle : **un message Telegram dit ce que le run a
vu, jamais ce qu'il a décidé de taire.**

1. **Le digest liste les paris RECOMMANDÉS encore jouables**, sans fenêtre
   sur `created_at` : 🆕 ceux nés depuis le digest précédent
   (`REPORT_WINDOW_H`, aligné sur le cron par test), ⏳ ceux déjà annoncés.
   Rien à lister et moteur vivant : silence — le scan standard dit déjà
   « aucun pari » à chacun de ses huit passages. Moteur muet depuis plus de
   2 h : alerte, vers le workflow qui existe. Le bloc « Performance réelle »
   du digest est parti avec : il lisait les 200 dernières lignes du ledger
   sans séparer fantômes et recommandés (voir *golden hour = fantômes dans
   le ledger*) — un taux mélangé, douze fois par jour.
2. **Le scan standard parle toujours**, même intégralement fantôme :
   « Aucun pari recommandé · 13 matchs analysés · 1 écarté (< 2 h) ». Le
   compte des écartés explique la pauvreté au lieu de la cacher. Le tick
   REPRICE reste muet sans combiné neuf (sinon 23 messages/jour).
3. **Plus de libellé de session** dans l'en-tête (« EU-CLOSE 🎯 🎯 » :
   jargon, icône doublée). `_telegram_systems(systems, now, matches,
   no_pin_count, shadowed)` — `session` et `sharp_source` n'y servaient
   plus.

Ce qui explique la pauvreté elle-même, ce jour-là, n'est PAS Telegram et
n'a pas été touché (règles 10 et 11) : (a) api-sports de nouveau
« account suspended » — le compte posé le 2026-09-02 ; (b) le rythme
OddsAPI à 81 crédits/jour, dont les runs golden (supprimés le soir même)
consommaient la moitié : 4 ligues payées par scan standard ; (c) le
périmètre décidé le jour même (marchés morts, ligues réglables) : 40 matchs
→ 13 ; (d) les crons 19:03 et 21:03 tombent à moins de 2 h des coups d'envoi
Big 5 (20:45/21:00) : les crédits qu'ils dépensent sur ces ligues
(`core/scan_windows` 17:00–22:00) n'achètent que des fantômes.

Gardiens : `tests/test_rapport_digest.py`, `tests/test_telegram_format.py`.

### Un crédit OddsAPI n'achète jamais un fantôme ; les crons recalés ; Telegram en simples (2026-09-03)

Suite directe de « Telegram après les fantômes » (causes b, c, d), sur
instruction opérateur : « optimiser rythme OddsAPI, régler le décalage des
crons aux meilleurs moments, oublier les combinés ».

1. **Pré-vol OddsAPI** (`core/odds_api._events_in_window`) : l'appel gratuit
   `/events` rend maintenant (matchs, dont JOUABLES) — jouable = coup
   d'envoi à T-2h + `PLAYABLE_MARGIN_MIN` (30 min, retard de livraison
   mesuré des crons GitHub) ou plus tard, borne IMPORTÉE de
   `core/learning_layer._PLAYABLE_MIN_MINUTES` (règle n°6). Une ligue dont
   plus aucun match n'est jouable n'est PAS payée (« fantômes par
   construction », loggée, crédits comptés dans « économisés ») ; les autres
   sont triées et priorisées sur leurs matchs jouables. Le 2026-09-03, les
   scans de 16:04, 19:50 et 21:00 avaient payé le Big 5 pour des matchs à
   moins de 2 h : 100 % fantômes.
2. **Crons standard** : `3 6,9,11,13,16,19,21,23` (était 2, 6, 9, 12, 17, 19,
   21, 23). Chaque heure est T-2h30..6h d'un bloc de coups d'envoi ; la
   carte `core/scan_windows._WINDOWS` est recalée sur ces heures (une
   fenêtre = l'heure d'un SCAN, pas celle du match) et un test vérifie que
   chaque fenêtre contient au moins un cron standard. 02:03 (US tardif déjà
   commencé), 17:03/19:03/21:03 sur le Big 5 (coups d'envoi 16:45–19:30 UTC
   en septembre) ne produisaient que des fantômes. Trois ticks reprice muets
   par construction : 03:25, 04:25, 05:25.
3. **Telegram en paris simples** : `run_engine._telegram_signals` envoie
   CHAQUE pari recommandé, classé par urgence, dédupliqué par pari
   (`_dedup_signals_for_telegram`, 24 h : le scan annonce, le digest
   rappelle). Partis avec : `_suggest_systems_by_window`,
   `_last_look_reprice` (re-tarification via un LineFeed déjà retiré),
   `_dedup_systems_for_telegram`, le combiné viable après taxe comme
   CONDITION d'annonce. `core/tax_engine` reste (mesures, tests) mais ne
   gouverne plus ce que Telegram montre. Les gates d'émission (edge, EV,
   plafonds) sont inchangées : ce qui est persisté est ce qui est annoncé.

Gardiens : `tests/test_odds_api_preflight.py`, `tests/test_scan_windows.py`
(`test_aucune_fenetre_a_moins_de_2h_dun_cron_standard_inutile`),
`tests/test_ci_env.py`, `tests/test_telegram_format.py::TestEmptyAndSingles`,
`tests/test_reprice_mode.py::test_dedup_signals_for_telegram`.

### Le heartbeat datait les compteurs du mauvais tick (2026-09-04)

`run_engine._heartbeat` reporte volontairement `matches`/`signals` du dernier
scan réel quand un tick n'a rien scanné (correctif du 2026-08-28 : le step
REPRICE écrasait « 41 matchs » par « 0 » six secondes après le scan). Mais il
rafraîchissait `at` en même temps, et le dashboard affichait le couple comme
un tout. MESURÉ le 2026-09-04 : « Dernier scan 07:30 UTC · 33 analysés » alors
que le tick de 07:30 était un reprice qui n'avait rien analysé — les 33
dataient de 04:46. Ajout de `scan_at`, qui DATE les compteurs ; `at` reste
l'heure du dernier tick (le compte à rebours « prochain scan » en dépend).
⚠️ Le report demeure — ne pas le retirer, c'est le correctif du 08-28.
Gardien : `tests/test_reprice_mode.py::test_reprice_empty_cache_preserves_last_scan_counts`
— il garde le REPORT, pas `scan_at` : à ce jour aucun test n'assied la
distinction `at` / `scan_at`, ni côté moteur ni côté template.

### `predator.css` imposait 760 px à TOUTES les tables, /system comprise (2026-09-04)

`predator.css` déclare `table { min-width: 760px }` — voulu pour les grilles de
signaux de `/`, qui défilent horizontalement. Le sélecteur est NU : il attrape
aussi les tableaux de `/system`, qui sont étroits et faits pour être lus d'un
coup d'œil. MESURÉ le 2026-09-04 (Chromium, viewport 412 px, ticket 3
sélections) : les tableaux « Total » et « Scénarios complets » mesurent 346 px
de contenu et tiennent exactement dans leur conteneur — le plancher les
étirait à 760 px, soit 414 px de défilement horizontal imposé à un tableau qui
tenait déjà. Le panneau n'éclatait pas et la page ne défilait pas (chaque
tableau est dans un `overflow-x-auto`) : la panne était donc INVISIBLE côté
serveur ET côté suite, et ne se voyait qu'en ouvrant la page sur un téléphone.
Correctif : `:where(#sbc-root) table { min-width: 0; }` dans le `<style>` de
`templates/system.html` — `:where()` garde une spécificité NULLE pour ne pas
écraser les utilitaires Tailwind posés sur ces mêmes tables.
Gardien : `tests/test_system_page.py::TestSectionsAdditionnees::test_les_tables_tiennent_dans_un_telephone`
— il garde la PRÉSENCE de la règle, pas la largeur rendue : aucun test de ce
dépôt ne rend de CSS, seule une vérification navigateur mesure vraiment.

### La page /system taxait à 20 %, le moteur à 0 % (2026-09-04)

`core/constants.py` fixe `TAX_RATE = 0.0` — décision opérateur réitérée
(2026-07-08, puis remise à 0.0 le 2026-09-01 après qu'une session l'eut
passée à 0.20 contre instruction, ce qui avait fermé l'émission). Or
`templates/system.html` portait `const taxRate = 20;` en dur depuis sa
création, avec `taxBase = "net_system"`. Les deux valeurs ont donc cohabité
sans jamais se voir : le calculateur annonçait une retenue de 20 % pendant
que le moteur dimensionnait ses mises à 0 %. Personne ne mentait — ce sont
deux questions différentes (ce qu'un ticket RAPPORTE vs quels signaux
SORTENT) — mais rien ne le disait, et c'est le motif « listes qui divergent »
(règle 6) au sens strict : une décision recopiée à deux endroits.

Découvert le 2026-09-04 en propageant l'impôt à toute la page sur
instruction opérateur. Deux écarts corrigés d'un coup :
· le TAUX n'est plus en dur nulle part — c'est un champ « Taux d'imposition
  (%) » (défaut 20), donc de nouveau une décision visible (règle 11) ;
· l'ASSIETTE suivait `net_system` (retenue sur le profit AGRÉGÉ, les lignes
  perdantes allégeant les gagnantes), alors que le modèle du dépôt
  (`core/constants.net_b`, `core/tax_engine`) taxe le gain net de CHAQUE pari
  GAGNANT. Corrigé vers le modèle du dépôt, point unique `taxOfBet`.
  ⚠️ Conséquence RÉELLE : l'impôt frappe désormais les lignes gagnantes même
  quand le ticket perd globalement, donc le point mort peut MONTER. Ce n'est
  pas un durcissement gratuit, c'est ce que fait un bookmaker.

L'indépendance page ↔ moteur est désormais VOULUE et écrite dans le
template : changer le champ ne touche pas l'émission.
Gardien : `tests/test_system_page.py::TestFiscaliteAppliqueePartout` — il
exige que l'écart reste expliqué et qu'aucun taux ne revienne en dur ; il ne
fige AUCUNE valeur, `core.constants.TAX_RATE` restant une décision opérateur.

### Betfair : deux mois sans un seul marché, puis retrait (2026-07-09 → 2026-09-09)

Source RETIRÉE le 2026-09-09 (règle 13, décision opérateur). Toute la
mécanique — `fetch_betfair_prices`, login par certificat, backoff, clé de
suspension, cinq secrets — a été supprimée du dépôt le même jour.

Ce qui s'est passé, dans l'ordre : `certlogin` géolocalise l'IP de
l'appelant et les runners GitHub sortent des États-Unis, donc
`BETTING_RESTRICTED_LOCATION` à chaque scan et **0 marché chargé depuis le
2026-07-09** ; sortie par le proxy Londres le 2026-09-08 (décision
opérateur, sachant que masquer sa localisation viole les conditions
Betfair) → le géo-blocage tombe et le refus devient `CERT_AUTH_REQUIRED`,
le certificat n'ayant jamais été associé au compte ; ~70 logins refusés par
jour → `TEMPORARY_BAN_TOO_MANY_REQUESTS` le soir même ; suspension par clé
meta ; nouveau compte le 2026-09-09, qui ne peut pas créer de clé
d'application (`APP_KEY_CREATION_FAILED`) → « laisse tomber ».

Trois leçons, elles, restent vraies ailleurs :
1. **Un refus de COMPTE n'est pas un incident réseau.** Le rejouer au tick
   suivant ne change rien et finit banni — d'où le backoff partagé en base,
   modèle repris pour toute authentification tierce.
2. **Une capacité posée et non branchée est morte sans erreur** : le proxy
   existait et n'était pas transmis à `requests` côté Betfair.
3. **Un critère de retrait daté** (règle 13) évite de s'acharner : ici il
   aurait dû se déclencher dès juillet.

Matchbook et Smarkets tiennent le Tier 1.5 et la closing line. Ne pas
réintroduire Betfair.
### Le pari des U19 réglé sur le score des seniors du même soir (2026-09-08)

Symptôme : le dashboard affichait « Borussia Dortmund vs Villarreal CF —
Borussia Dortmund 1.54 — GAGNÉ » ; le coupon 1xbet du même pari (handicap 0,
Youth League, 14:00 UTC) était PERDANT, 2-3.

Cause, en deux étages :
1. odds-api.io nomme les équipes de jeunes par le nom du club SENIOR :
   « Borussia Dortmund vs Villarreal CF », seule la ligue dit
   « International Youth - UEFA Youth League ». La garde d'étage de
   `strict_team_match` (04/09) compare les marqueurs U19/réserve dans les
   NOMS ; sans marqueur, elle ne voit rien.
2. Le même soir, les seniors jouaient en Ligue des champions (3-2, sur ESPN
   et LiveScore à 19:00 UTC). Le périmètre a laissé passer le match (le club
   senior figure dans ESPN → « réglable »), puis `result_from_espn` a trouvé
   le match senior TERMINÉ, deux noms appariés, candidat unique → WIN.

MESURÉ sur pièces (LiveScore, curl nu) : Dortmund U19 2-3 Villarreal U19 ;
Club Brugge U19 5-3 Aston Villa U19 (signal 10054, Villa +1.5 réglé WIN sur
les seniors 2-3, en réalité LOSS) ; FC Barcelona vs Feyenoord U19 (signal
10074, coup d'envoi 09/09 10:00) aurait subi le même sort sur les seniors
de 16:45. Les deux gains de septembre en Youth League étaient deux pertes.
Bilan des lignes « jeunes » du ledger avant correction : 6 WIN (dont 2
faux), 2 LOSS, 6 expirées — ESPN ne couvre pas ces ligues, seul
l'homonyme senior les faisait entrer.

Corrigé le 2026-09-08 :
- Données : signaux 10064 et 10054 et leurs lignes de ledger passés en LOSS.
  La clôture « exchange » 1.4356 de 10064 (capturée à 12:30, appariée par
  nom, donc sur le marché SENIOR de l'exchange — Matchbook nomme les U19
  avec le marqueur, l'étage refuse) effacée : un CLV faux vaut moins qu'un
  CLV absent.
- `core.paim_engine.section_jeunes(league)` : catégorie d'âge portée par le
  LIBELLÉ DE LIGUE ; « youth » sans nombre vaut u19 (catégorie de la Youth
  League, mesurée). `nom_avec_etage(match, league)` qualifie les deux camps
  qui n'en portent pas — idempotent, neutre en ligue senior.
- Périmètre (`run_engine._reglable`) : une ligue de jeunes est refusée AVANT
  la garde ESPN, homonyme ou non — DÉCISION OPÉRATEUR du 2026-09-08 (règle
  11), sur la question « on peut exclure les ligues jeunes ? ».
- Règlement (`core.settlement.settle_signal`, `core.relance_expires`) : le
  nom cherché est le nom qualifié, pour les lignes déjà émises (10074).
  ESPN (seniors) ne s'apparie plus ; LiveScore (« Borussia Dortmund U19 »)
  règle sur le bon match. Une catégorie fausse rend un NON-règlement,
  jamais un faux règlement.

⚠️ FÉMININES : même mécanique possible en théorie (Liga MX Women « CF
Pachuca vs CD Guadalajara » contre la Liga MX masculine), mais vérifié sur
les 5 lignes du ledger : toutes réglées sur le bon match (Pachuca W 3-1,
Bay FC 1-0, Angel City 0-0), +1.44 u, aucune collision. ESPN couvre ces
ligues (NWSL, Liga MX Femenil) et LiveScore nomme « X W » de façon
INCONSTANTE (« Pachuca W » mais « Bay FC » tout court), donc qualifier les
noms casserait le règlement NWSL. Laissées dans le périmètre ; à revoir si
une collision est mesurée.

Gardiens : `tests/test_ligues_jeunes.py` (la ligue qualifie les noms, le
périmètre refuse même avec l'homonyme senior dans ESPN, `fetch_score` sur le
nom nu rend les seniors et sur le nom qualifié les U19, `settle_signal`
sort LOSS sur le cas réel).

### Contre-audit du ledger : 12 issues fausses héritées du règlement IA, une ligue exclue (2026-09-08, nuit)

Question opérateur après le faux GAGNÉ des U19 : « existe-t-il d'autres
erreurs de ce genre ? ». Mesuré en recalculant les 453 lignes foot réglées
du ledger contre LiveScore (une requête par journée, `urllib` nu depuis le
poste — JAMAIS `core.score_sources`, qui dépenserait les budgets de
production), puis ESPN sur les écarts : 371 issues identiques, **12
fausses**, 57 introuvables (alias ou date, invérifiables), 11 trouvées non
terminées ce jour-là, 2 journées à homonymes — toutes deux réglées juste.

Les 12 écarts datent TOUS du 1er au 25 août : l'époque où une IA (Groq +
Tavily, supprimés le 2026-09-02) réglait les paris. Cinq confirmés par ESPN
en plus de LiveScore (San Luis–Tijuana 0-0, Inter Miami–Columbus 2-2,
Atlas–Monterrey 0-2, Defensa 2-1 Newell's, Argentinos 2-1 Racing) ; sept
dans des ligues qu'ESPN ne couvre pas (J2, J3, Superettan, Esiliiga, MLS
Next Pro, Canada, Damallsvenskan). Depuis la chaîne déterministe : **zéro
écart** sur les lignes vérifiables. Les 12 lignes ont été passées à leur
issue réelle (effet net ≈ +0.65 u, les erreurs se compensaient ; l'enjeu
était la fiabilité par ligue et par marché). Leurs signaux d'août étaient
déjà purgés.

⚠️ Le jeton GitHub du chien de garde n'était PAS expiré : un moniteur d'une
autre session l'a conclu faute de `workflow_dispatch` entre 22:01 et 22:26,
alors que le Worker a déclenché la closing line à 22:00:37 et 22:30:39.
Vérifier `gh run list --json event` avant de « réparer » un jeton.

**Ligues exclues par l'opérateur** (instruction « plus de youth ligues,
ainsi que ligues qui perdent trop »). Mesure `scripts.weekly_report.
league_breakdown` (zone jouable, non shadow, Wilson bas contre point mort
après taxe, mise plate) sur le ledger corrigé : une seule ligue perd
nettement, la **Primera División argentine** — 12 décidés, 5-7, −2.44 u,
Wilson bas 19 % contre 57 % de point mort. Pas une preuve statistique (n
petit), une décision opérateur (règle 11), revue le **2026-09-22**. WNBA
(21 décidés, 11-10, −0.88 u) laissée : à l'équilibre et saison finie
mi-septembre. Rien d'autre n'atteint 5 décidés en zone jouable — le ledger
est trop jeune pour trancher plus.

Fait : `meta.perimetre_ligues_exclues` = motifs de libellé séparés par « ; »
(ici `primera lpf;liga profesional argentina;primera division -
argentina`), appliqués par `run_engine._filtrer_perimetre` AVANT toute
requête, via `core.source_adapter.ligue_exclue` (libellé replié :
minuscules, sans accents, sans phase). Des MOTIFS et non des clés parce que
la même ligue arrive sous trois libellés selon la source et que
`league_key`, exact par contrat, n'en reconnaît aucun. Chaque refus est
loggé `HORS PÉRIMÈTRE`. Levée : `ops.py supabase meta-set
perimetre_ligues_exclues ""`.

Gardiens : `tests/test_perimetre.py::TestLiguesExcluesParLOperateur`.

### Revue de la page d'accueil sur téléphone : la sélection tronquée, « 2 top » pour une carte, des heures UTC sans le dire (2026-09-09)

Capture opérateur à 12:55 UTC, deux signaux. Ce qui était faux ou
inutilisable, et pourquoi :

- **« Und… » et « Paris… »** : la ligne du marché mettait cote, book, edge,
  Kelly et chevron en `flex-shrink: 0` et laissait ~60 px à la sélection.
  La ligne du total et le handicap — ce sur quoi on parie — n'étaient
  lisibles que dans la fiche. Désormais deux lignes sur mobile
  (`.leg-l1` sélection, `.leg-l2` chiffres), une seule dès 640 px.
- **« 2 top » au-dessus d'une seule carte TOP VALEUR** : le bandeau comptait
  HIGH_VALUE + VALUE, le badge de carte ne dit TOP VALEUR que pour
  HIGH_VALUE. Même mot, deux définitions. Le bandeau compte HIGH_VALUE seul.
- **Heures UTC non étiquetées** : « 09/09 19:00 » sur la carte, seul le
  pendule du nav disait UTC. L'opérateur joue depuis la France (21:00). Les
  cartes, le « dernier scan » et le pendule sont en heure locale (JS,
  `data-iso`) ; la fiche donne local + UTC ; sans JS, l'UTC reste étiqueté.
- **`_sigDay` était faux d'un jour** : il comparait la date UTC du signal à
  un minuit LOCAL passé par `toISOString()`. À Paris, « Aujourd'hui »
  désignait hier dès 00:00 et un match à 23:30 UTC tombait dans « Demain »
  alors qu'il est bien demain… par hasard. Jour calendaire local des deux
  côtés.
- **Trois états actifs** (TOUS vert, 24H bleu, tri sur fond vert), tri
  coupé hors écran sans indice, « TOP » servant de tri, de compteur et de
  badge : un seul état actif vert, tri sur la seconde rangée derrière un
  libellé « TRI », « TOP » de tri renommé VALEUR, fondu de défilement.
- **Deux ► pour deux actions** : le flottant lançait un scan, le chevron
  ouvre la fiche. Le scan porte ↻ ; le bas de page réserve la place du
  flottant.
- **`user-scalable=no`** sur les cinq gabarits (zoom interdit) et un
  `meta refresh` de 5 min qui rechargeait la fiche ouverte, bankroll saisie
  comprise : retirés ; rechargement JS fiche fermée et onglet visible.
- **Bankroll « 1000 » en dur** dans la fiche alors que `BANKROLL_REF` vaut
  150 : injectée, mémorisée sur l'appareil, et la mise en euros s'affiche
  sur chaque ligne à côté de la fraction de Kelly.
- **Tables recopiées** (emoji en Jinja ET en JS, drapeaux en Jinja ET en JS)
  — règle 6 : une seule, injectée.

Ajouté : l'heure à laquelle la cote a été vue (« vu 14:31 ») sur chaque
ligne, orange au-delà de `core.constants.SOFT_SLATE_TTL_H` — le même TTL
que le slate du REPRICE (`run_engine._TTL_SOFT_SLATE` en dérive). Un prix
vu à 06:00 affiché à 13:00 n'est pas une cote. La « zone jouable » n'avait
rien à afficher : les fantômes sont déjà filtrés en base (`is_shadow`).

Gardiens : `tests/test_index_page.py`. Le rendu du gabarit avec de faux
signaux et les captures 390/900 px se font hors suite (Chromium de
`~/.cache/ms-playwright`, `--window-size` ne descend pas sous ~500 px :
passer par une iframe).

### /performance défilait de côté : une règle CSS du ledger s'appliquait à tous les tableaux (2026-09-09)

Capture opérateur : PAR SPORT se lisait en deux écrans (« SPORT / PARIS »
d'un côté, « RÉUSSITE / UNITÉS » de l'autre), d'où « paris 14–12 ou 0–1 je
comprends pas ». Mesuré dans une iframe de 390 px : chaque tableau faisait
760 px pour un conteneur de 375. Cause : `predator.css` pose
`table { width: 100%; min-width: 760px }` pour le tableau du ledger, sans
sélecteur — toute page à `<table>` en hérite. Le gabarit perf portait en plus
son propre `min-width: 560px` sur l'historique. Le smoke test ne le voit pas
(un 200 ne mesure rien) ; seule une capture à largeur de téléphone le montre.

Fait : `.perf-table { min-width: 0 }` ; réussite en première colonne
(couleur = verdict Wilson contre point mort, chiffres dessous — règle n°7),
PAR SPORT trié par réussite décroissante (dans le gabarit ;
`perf_view.sport_breakdown` garde « perdant d'abord » pour le rapport
hebdo), « Paris 14–12 » devenu « G–P » en vert/rouge, résultat en première
colonne de l'historique, colonne « verdict » des ligues/marchés fondue dans
la couleur du taux, tuile et pieds « fantômes » retirés de l'écran (restent
en `title=`, toujours hors des chiffres), pendule en heure locale, quatre
tuiles qui tiennent sur 360 px, en-têtes de section sans le « (+22 < 5
paris) ».

Gardiens : `tests/test_perf_page.py`.

### /system réorganisée : une charte, chaque chose une fois (2026-09-09)

Demande opérateur : « optimiser comme les autres pages, harmoniser,
organisation plus efficiente, éviter les répétitions et les textes non
significatifs ». Ce qui se répétait : chaque sélection était listée TROIS
fois (Sélections, Mises individuelles avec libellé et cote, Combiné en
puces) ; le panneau « Système — résumé » recopiait le bilan du panneau
Système ; la ligne « 1 × 1 000 = 1 000 engagés » redisait la ligne Mise ;
devise et impôt, réglages globaux, vivaient dans le panneau Système. La
page avait aussi sa propre palette (fond, bordures, or différent) et une
date anglaise en UTC dans la barre.

Fait : palette = variables de predator.css, en-tête `.page-title` /
`.page-sub` comme /performance, pendule local ; devise et impôt dans
l'en-tête ; Mises individuelles en tableau qui renvoie au NUMÉRO de la
sélection (#, cote, mise, brut, net) ; Combiné réduit à mise + cote totale
+ produit des cotes ; « Système — résumé » retiré ; bilan mise/brut/impôt/
net par un seul composant `Bilan` ; détail par palier replié par défaut ;
statuts en libellés courts (Gagné ½…) avec le sens en `title=` ; textes
d'état vides réduits à « Aucune sélection. » ; barre fixe Mise / Net / ROI
sur téléphone pendant la saisie. Le moteur (bloc MATH, scénarios, impôt
par pari gagnant) n'a pas bougé — `tests/test_system_page.py` le tient.

Vérifié en Chromium headless (Babel transpile réellement, pas seulement
un 200) à 390 et 1 100 px.

### /system se recompilait dans chaque téléphone à chaque visite (2026-09-09)

Demande opérateur : « appli légère, chargement des pages rapide et fluide
au max ». Le poids était sur /system : Babel standalone (2,9 Mo) transpilait
le JSX dans le navigateur à chaque chargement, Tailwind « play » (398 Ko)
générait son CSS à la volée en scrutant le DOM, react et react-dom venaient
d'unpkg (deux connexions de plus). Plusieurs secondes sur mobile, pour un
résultat identique à chaque fois — « pas d'étape de build » était devenu
« l'étape de build tourne chez l'opérateur ».

Fait : la source est `assets/system.jsx` ; `python scripts/build_system.py`
la compile UNE fois (Babel 8.0.4 exécuté en local par node, empreinte SRI
vérifiée au premier téléchargement, cache `~/.cache/predator`) en
`api/static/js/system.js` (41 Ko) et génère `api/static/css/system.css`
(5 Ko, Tailwind CLI 3.4.17, `preflight: false` comme avant). react /
react-dom 18.3.1 sont vendorisés dans `api/static/js/vendor/` (SRI vérifié
par le même script). Le gabarit charge trois scripts locaux et un CSS ;
plus aucun script distant, plus de `{% raw %}`. Le bundle Tailwind de
398 Ko est supprimé du dépôt. Poids envoyé au téléphone : ~3,5 Mo → ~190 Ko
avant compression, et zéro transpilation.

Règle : après toute retouche de `assets/system.jsx`, relancer le script —
`tests/test_system_build.py` compare l'empreinte SHA-256 de la source à
celle inscrite en tête des deux sorties et refuse un compilé périmé.
`tests/test_system_page.py` lit désormais la SOURCE ; `test_dashboard_cdn.py`
tient les empreintes des bundles vendorisés et interdit tout retour de
Babel ou de Tailwind play.

Aussi : le client Supabase du dashboard est réutilisé entre requêtes
(`core/db._client_cached`) — sur Fluid Compute une instance sert plusieurs
requêtes, recréer client et session HTTP à chaque page était du temps perdu.
Les montants en XOF sont entiers et suffixés « F » (le franc CFA n'a pas de
centimes, demande opérateur du même jour).

### Fractions de Kelly doublées (2026-09-09, décision opérateur)

« Bankroll trop timide, mal calibrée à 0,3 % ». Toutes les fractions de
`KELLY_FRACTION` sont doublées, ordre relatif entre sports conservé,
plafond 0.30 (la valeur d'origine d'avant le recentrage du 2026-08-22) :
basket 0.30, NFL 0.28, hockey 0.26, foot/baseball/Euroleague 0.24,
tennis/MMA/NCAAF/NRL/AFL 0.20, boxe 0.16. À edge +3 % sur cote 1.97 la
mise passe de 0,3 % à 0,7 % de bankroll.

⚠️ Le critère de promotion du dépôt (≥ 30 réglés en zone jouable ET borne
basse de Wilson au-dessus du point mort) n'était atteint par AUCUN sport ce
jour-là — mesuré sur /performance. C'est donc une décision opérateur, pas
un verdict du critère, et elle est consignée comme telle.

L'affichage en francs CFA posé le même jour est parti avec la bankroll (voir
la section précédente) : la fiche ne montre plus que « K: x % ».
### Bankroll mensuelle : construite et retirée le même jour (2026-09-09)

Demandée le matin (100 000 F le 1er, budget du jour au prorata de Kelly,
mise `stake_xof` figée à l'émission, page `/bank` avec courbes et ROI),
livrée et déployée dans la journée, **retirée le soir** : « c'était juste
une idée, j'en ai pas besoin ». Tout est parti — modules, page, migration,
tests, colonne hors du code.

La leçon n'est pas technique : **une fonctionnalité de cette taille se
valide sur une maquette avant d'être câblée au moteur, migrée et
déployée.** Ne pas reproposer bankroll, mise en francs ni page Bank ; la
fiche de pari ne montre que la fraction de Kelly.
### Un proxy mort a aveuglé deux scans payants ; trois signaux à 0 F ; un signal jeunes coincé (2026-09-09, soir)

Bilan de santé du soir (agent de diagnostic, lecture seule), trois constats.

**1. Proxy Webshare en « 402 Payment Required »** depuis ~15:10 UTC : quota
du plan gratuit épuisé (1 Go/mois, partagé). `open_with_retry` rejouait
trois fois le MÊME tunnel, ESPN passait pour muet, le filtre de réglabilité
(`run_engine` ~2044) écartait 45 puis 36 matchs, et les scans standard de
16:10 et 19:07 — payés en crédits OddsAPI — sont sortis à 0 signal. L'audit,
qui sort en direct (pool `settlement` sans RELAYS), réglait normalement :
la SOURCE répondait, seul le tunnel refusait. 147 appels ESPN comptés au
quota du jour pour des échecs.
Fait : `core/net.py` distingue le proxy mort de la source morte — sur un
refus du tunnel (« Tunnel connection failed », 402, 407, 502, 503) il note
`proxy-mort:<source>` une fois par processus et sort EN DIRECT pour le reste
du run ; `opener_for` le respecte. Un vrai refus de la source reste un 403
nommé par `describe_failure`. Gardien : `tests/test_free_sources_wiring.py`.
Action opérateur restante : le compte Webshare (plan ou bande passante) — le
proxy ne sert plus qu'aux sources qui exigent une IP hors US.

**2. Trois signaux recommandés à 0 F** (Giants–Cardinals, Padres–Nationals,
Braves–Rays : Kelly 1,17 / 0,87 / 0,56 %, les plus forts du jour), émis par
les ticks de 17:40 et 18:43 : le budget du jour (3 091 F) était déjà
consommé par les 3 400 F posés à la main à 16:35, `available_today` → 0 →
0 F. Le « Kelly fort d'abord » ne joue qu'au sein d'un même lot, pas entre
ticks. Fait : plancher STAKE_MIN_XOF (500 F) pris sur le RESTANT DU MOIS
(jamais au-delà), absorbé par les budgets des jours suivants — un
recommandé ne sort plus à 0 F tant que le mois n'est pas vide. Les trois
lignes du jour restent à 0 F : émises ainsi, donc non jouées ; on ne réécrit
pas une mise après coup. Gardiens : `tests/test_bankroll.py`.

**3. Barça–Feyenoord (Youth League, 3 000 F, kickoff 10:00)** : émis le 08/09
à 19:14, AVANT l'exclusion des ligues de jeunes (22:47), aucune source de
score ne le couvre → seul éligible de l'audit de 16:52 → « AUDIT STÉRILE »,
exit 1, `settlement_starved_at` posé, purge élargie à 96 h, et rechute
programmée à chaque audit où il serait seul. Passé `expired` à la main
(ligne conservée, règle 9) : sa mise revient au budget (engagé 6 400 →
3 400 F).

### Le proxy n'était plus nécessaire : le supprimer valait mieux que le renouveler (2026-09-09, soir)

Suite de l'entrée précédente (tunnel Webshare en 402 depuis ~15:10 UTC,
deux scans payants à 0 signal). Le réflexe était « renouveler le compte ».
La bonne question était : **qui a encore besoin de ce proxy ?**

Réponse mesurée : personne. Le proxy avait été posé le 2026-08-27 pour
odds500, filtrée par IP — retirée depuis (2026-09-03), comme 7M et Betfair.
Les seuls consommateurs restants de `core/net.py` sont les sources de
SCORES (ESPN, TheSportsDB, MLB statsapi, LiveScore), et le job d'audit les
appelle EN DIRECT depuis toujours : son pool `settlement` n'a jamais porté
`RELAYS`. Preuve au run 34377181071 (16:30 UTC) : « Audit done: 4 settled »,
zéro 402, zéro mention de proxy.

Fait : le secret `FREE_SOURCES_PROXY` est SUPPRIMÉ. `proxy_for()` rend ""
→ `opener_for()` rend None → sortie directe, sans une requête perdue ni un
avertissement. Toute la plomberie reste (`{SOURCE}_PROXY` puis
`FREE_SOURCES_PROXY`, résolus depuis `app_secrets` d'abord) : reposer un
proxy le jour où une source en a besoin est une commande, pas un commit.

Leçon : **une capacité posée pour une source disparue survit à cette source
et devient un point de panne.** Ici elle a coûté deux scans payants. Le
retrait d'une source doit emporter ce qui n'existait que pour elle — c'est
déjà la règle appliquée à odds500 (`team_aliases`, `TRANSLATE_CJK`), elle a
simplement été oubliée pour le proxy.

### Le relais resté posé a détourné ESPN vers un Worker qui répondait 403 — 0 signal (2026-09-10)

Suite directe de l'entrée précédente. Depuis le 2026-09-09 21:11 UTC, chaque
scan standard loggait « score_sources[espn_results]: …/scoreboard — HTTP
Error 403: Forbidden » (8 à 10 par run), puis « NON RÉGLABLE | … — ESPN muet
sur ce sport (panne ?), écarté » sur 22 à 32 matchs. Bilans PÉRIMÈTRE : run
34405404517 (09-09 21:11) 403=2 ; 34415712849 (23:10) 43 matchs → 18
réglables ; 34459179932 (09-10 09:10) 27 → 0 ; 34469890784 (09-10 11:10)
32 → 4, toute la Ligue des champions du soir écartée. **0 signal émis le
2026-09-10** (table `signals`). Recommandés par jour : 10/9/5/11 du 03 au
06/09, 6/7/7 du 07 au 09, 0 le 10.

Chronologie : 09-09 ~08h UTC, proxy Webshare en 402 ; 09-09 20:27, secret
`FREE_SOURCES_PROXY` supprimé (commit 310113b) avec la conclusion « sortie
directe, sans une requête perdue » — vraie pour l'audit (pool `settlement`
sans RELAYS), FAUSSE pour le scan.

Cause mécanique : `core/net.py::relay_for` résolvait `{SOURCE}_RELAY` puis
le secret GLOBAL `FREE_SOURCES_RELAY` — posé le 2026-08-26 pour odds500,
jamais retiré, toujours dans `scripts/ci_env.py::RELAYS`, donc transmis aux
pools scan et closing. Sans proxy, `prepare()` réécrivait l'URL ESPN vers le
Worker `predator-relay` ; `scripts/cloudflare_relay_worker.js` avait
`ALLOWED_HOSTS` VIDE (site.api.espn.com en commentaire) et répondait
lui-même « forbidden » 403. `score_sources._get_json` loggue l'exception
brute, pas `describe_failure` : le 403 du Worker s'est lu comme un refus
d'ESPN. Contre-preuve MESURÉE le 2026-09-10 : depuis le Codespace, ESPN
répond 200 avec l'UA exact du code (`predator-settlement/1.0
(+https://github.com/ipotrading-bot/predator)`) ; l'audit de 11:48 réglait
normalement via LiveScore, zéro 403.

Fait (2026-09-10) : relais RETIRÉ du code (`relay_for`, `_secret`,
`_RELAY_ENV`, branche 403-relais de `describe_failure` ; `prepare()` conservé
comme couture identité), `ci_env.RELAYS = ("FREE_SOURCES_PROXY",)` et blocs
`env:` régénérés (scan.yml et closing_line.yml ne portent plus
`FREE_SOURCES_RELAY`/`_TOKEN`), `scripts/cloudflare_relay_worker.js` et
`scripts/relay_smart_placement.py` supprimés, `.env.example` et
`docs/actions_operateur.md` §3 mis à jour.
PAS fait : la suppression des secrets GitHub `FREE_SOURCES_RELAY` /
`FREE_SOURCES_RELAY_TOKEN` (geste de compte, `gh secret delete` refusé
depuis la session) et du Worker `predator-relay` sur Cloudflare — inertes
désormais, plus transmis à aucun job.

⛔ Quand on retire UN mécanisme de sortie réseau, vérifier ce sur quoi la
résolution retombe (`gh secret list`, pools de `ci_env`) : un secret oublié
n'est pas inerte, il devient le chemin par défaut.
⚠️ Un 403 avec un relais/proxy configuré n'est pas forcément la source qui
refuse — c'est peut-être l'intermédiaire.
Gardien : `tests/test_free_sources_wiring.py::TestRelaisRetire` (aucune
variable `*_RELAY` ne réécrit une URL, le module ne connaît plus le relais,
les scripts sont partis),
`tests/test_ci_env.py::test_aucun_pool_ne_transmet_un_secret_de_relais`.

Fait le même jour, après l'audit complet (six décisions opérateur) :
- **Alerte sur le CONTENU d'un scan** (`run_engine._alerte_perimetre`) : à
  partir de 5 marchés vivants, si plus de la moitié sont écartés comme non
  réglables, Telegram est prévenu (clé `alert_perimetre`, TTL 6 h). Cette
  panne aurait sonné à 21:11 le 09 au lieu d'être lue à 11:10 le 10. Le
  chien de garde continue de surveiller la cadence ; ceci surveille le
  résultat. Gardien : `tests/test_perimetre.py::TestAlertePerimetre`.
- **Mesure LiveScore au périmètre** (`score_sources.livescore_connait`) :
  9 des 10 « ligue non couverte » du scan de 12:33 étaient dans LiveScore,
  que le règlement lit déjà. Compté dans le bilan `PÉRIMÈTRE` de chaque
  scan, sans rien émettre de plus — l'élargissement est une décision
  opérateur (règle 11) qui se prendra sur ce compte. Gardien :
  `tests/test_perimetre.py::TestMesureLiveScore`.
- **Verdicts par sport** : mise plate affichée à côté du ROI Kelly (le
  « retrait proposé » du football tenait à −19,8 % de ROI pondéré quand les
  mêmes 33 lignes faisaient +3,36 u à plat), et verdicts + classement
  calculés sur les lignes postérieures à `CALIBRATION_EPOCH` seulement
  (un basket n=26 venu d'août classait un moteur disparu). Gardien :
  `tests/test_learning_layer.py::TestMisePlateEtEpoque`.
- **CLV archivés** (`sql/migrate_v10_15_clv_archive.sql`, appliquée) : 21
  CLV « oracle » (LLM, pas un prix observé) et les |CLV| > 10 % capturés
  avant le correctif du 09 (Chindia–Voluntari +55 %) copiés dans
  `meta.clv_archive_v10_15` puis retirés des colonnes ; lignes conservées.
- Stock terminé : 6 expirés sans aucune source de score (rejoués à chaque
  audit depuis le 06) et le fantôme 10091 (actif 27 h après son coup
  d'envoi) passés `closed`.
- Gel des changements jusqu'au 2026-09-17 (docs/actions_operateur.md).

Puis, sur instruction « corriger toutes les anomalies avant de geler »
(même jour, après-midi) :
- **Titan007** : 18 des 40 fichiers de cotes demandés par scan répondaient
  404 (122 avertissements en 3 jours) et consommaient le cap. Mémoire des
  sid sans cotes (`meta.titan007_sans_cotes`, TTL 6 h) : un sid connu
  absent n'est pas redemandé, le cap sert aux suivants ; un 404 se logge
  en INFO. Ligne de bilan inchangée (critère de retrait), complétée par
  « n sautés ». Gardien : `tests/test_titan007.py::test_un_sid_sans_cotes_*`.
- **Doublons de scan payant** (04, 05, 08/09 : deux scans standard à 10 min
  d'écart) : le créneau est RÉCLAMÉ au début du run
  (`meta.scan_standard_slot_claim`, TTL 20 min) ; le marquage « servi »
  n'arrivait qu'en fin de run. Gardien :
  `tests/test_ci_env.py::TestDegradationDuDoublon`.
- **IA hors du scan** : le pool scan transmettait six clés IA pour une
  découverte de catalogues que rien ne consommait, et chaque run loggait
  « IA : aucun fournisseur configuré ». Retirées du pool, appel supprimé ;
  aucun job ne porte plus de clé IA. Gardien :
  `tests/test_ci_env.py::test_aucun_pool_ne_transmet_de_cle_ia`.
- **Ledger complété** : 188 signaux `settled` sans ligne de ledger (75
  recommandés, réglés du 01/08 au 08/09, 50 le seul 27/08) réinjectés par
  `core.db.log_to_ledger` avec `created_at` = leur `closed_at` réel.
  Aucun cas depuis le 08/09.
- **`meta` nettoyée** : 530 `ai_cache_*`, 5 `ai_health_*`, 122 compteurs
  de sources retirées (api-sports, odds500, 7M, Tavily, Groq, IA), 14
  `alert_system_*` de plus de 7 jours, 2 clés Betfair, 3 caches vides —
  aucune n'était lue par le code. Aucune ligne de résultat touchée.
- **Relance sans issue** : après la clôture des 10 signaux expirés, l'audit
  disait encore « 6 sans score » — les lignes de LEDGER orphelines à
  `outcome='expired'` (août, signaux disparus) repassaient à chaque audit
  sans qu'aucune source ne couvre plus ces dates. Passées `closed` au-delà
  de 7 jours (lignes conservées, règle 9).
- Contrôle après push (run 34484677567, 13:46) : 30 → 26 réglables, 2
  signaux émis, Titan007 4/40 en 404 en INFO, plus de ligne IA, créneau
  réclamé en base.

### Le CLV du dashboard mesurait l'edge d'entrée, jamais la clôture (2026-09-09, soir)

La page `/ledger` annonçait un « CLV Hit Rate » proche de 100 % et affichait à
côté une cellule « CLV proxy ». Mesuré en base ce soir-là : `signals.clv_pct`
valait >= 0 sur **413 des 414** lignes renseignées, et
`ai_learning_ledger.was_clv_positive` valait True sur **565 lignes sur 566**.
La VRAIE ligne de clôture n'était capturée que sur 81 lignes, et
`clv_pct_real` n'était renseigné que sur 139.

Cause : trois écritures posaient une re-dérivation de l'edge d'ENTRÉE dans une
colonne nommée CLV. `core/settlement.py` (`settle_signal`) écrivait
`clv_pct = entry_edge_pct` (soit `xbet_odd / pinnacle_price`) et le passait à
`log_to_ledger` ; `core/audit_engine.py`, branche `expired`, écrivait ce même
edge d'entrée dans `clv_pct` ET le prix d'ENTRÉE dans `closing_line` — une
« clôture » égale à l'ouverture, jamais observée nulle part ; `core/db.py` en
dérivait `was_clv_positive = clv > 0`. Cette valeur est positive PAR
CONSTRUCTION : `MIN_EDGE` ne laisse jamais sortir un signal d'edge négatif.
**Une métrique qui ne peut pas être mauvaise ne mesure rien.** Le dashboard s'y
repliait en plus explicitement — `clv_all = clv_real or [clv_final...]` dans
`api/index.py`, `clv_fallback` dans `core/perf_view.py`.

Ce n'est pas une coquette d'affichage. Le CLV est le seul indicateur qui ne
dépend pas du résultat, donc le seul qui converge à faible échantillon. Mesure
du même soir sur les 100 lignes du ledger portant un CLV RÉEL : CLV+ = **67,1 %
de réussite et +3,5 % de ROI (n=73)**, CLV− = **51,9 % et −23,0 % (n=27)**. Il
faudrait plusieurs centaines de paris réglés pour établir le même écart par le
taux de réussite seul ; le dashboard remplaçait ce signal par une tautologie.

Fait : `core/settlement.py` n'écrit plus `clv_pct` du tout et appelle
`log_to_ledger(..., clv=None, ...)` — l'edge d'entrée reste loggé et reste
stocké honnêtement en `initial_edge`. La branche `expired` de
`core/audit_engine.py` pose `clv_pct = None` et `closing_line = None`, avec le
log « aucune clôture capturée — CLV non mesuré ». `core/db.py` :
`was_clv_positive = (clv > 0) if clv is not None else None`, signature
`clv: float | None`. Dans `backfill_ledger.py`, le critère de saut devient
l'ISSUE et non le CLV — sinon le script sautait désormais toutes les lignes
réglées, c'est-à-dire exactement celles qu'il existe pour rattraper.
`api/index.py` : plus de repli sur `clv_final` ; `/ledger` ne filtre plus ses
lignes sur `clv_pct is not None` (ça aurait vidé la page) et trie par
`closed_at` ; la ventilation par sport écarte les None avant de sommer.
`core/perf_view.py` : repli `clv_fallback` supprimé. `templates/ledger.html` :
les deux blocs CLV fusionnés en UN seul, alimenté par la clôture réelle et
étiqueté avec son n ; sans capture, la barre affiche « CLV (non capturé) » au
lieu d'inventer un chiffre.

⛔ **Aucune écriture dans une colonne de CLV sans un prix POSTÉRIEUR réellement
observé.** Sans capture, la colonne reste NULLE : un trou se voit et se répare,
un faux chiffre se croit.

⚠️ Reste à faire, et c'est le vrai goulot : la couverture de capture de
clôture, **81 lignes sur 422**. Tant qu'elle ne monte pas, la page affichera
surtout « non capturé » — c'est le prix de l'honnêteté, et le prochain
chantier.

Gardiens : `tests/test_clv_honnete.py` (6 tests : le patch de règlement ne
contient pas `clv_pct` ; le ledger reçoit None ; `was_clv_positive` nul sans
CLV et calculé avec ; la branche `expired` ne pose ni `clv_pct` ni
`closing_line` ; avec une clôture capturée le CLV est bien écrit) et
`tests/test_perf_mois_ligues.py::TestMonthlySummary::test_clv_reel_seul_jamais_de_repli_sur_ledge_dentree`.

### Une version, un seul endroit

`DASHBOARD_VERSION` (`api/index.py`), injectée
dans les 6 templates et rendue par `/api/health`. Ne jamais réécrire un
numéro de version dans un pied de page.


### L'anomalie d'un sport retiré, criée toutes les 2 h (2026-09-20)

**Symptôme.** Deux digests d'affilée (19/09 21:01 puis 22:25), la même alerte
en tête : « ⚠️ baseball Edge 4-8%+ sous son point mort … possible erreur de
données/matching gonflant l'edge ». Le baseball est sorti du scan payant le
2026-09-17 (décision opérateur, `LIGUES_RETIREES`) : plus un signal émis, donc
plus rien à corriger. L'opérateur : « ce message revient sans cesse alors que
baseball est mis de côté, non ? »

**Deux causes, aucune dans le message lui-même.**

1. *La date mentait.* Le digest tourne avec la clé anon : il ne peut rien
   marquer en base, sa seule mémoire est la date du résumé
   (`meta.learning_summary.updated_at`). Or l'audit, toutes les 3 h,
   ré-upsertait le MÊME résumé avec `updated_at = now` : la date restait
   éternellement fraîche, donc chaque digest croyait découvrir l'anomalie.
   Une fenêtre de fraîcheur ne vaut que si la date est celle du dernier
   CHANGEMENT — `_persister_resume` n'écrit plus un résumé identique.
2. *Le périmètre n'était pas relu.* `compute_and_save` boucle sur
   `SPORT_DEFAULTS`, une liste qui contient encore les sports retirés — la
   panne habituelle de ce dépôt (voir la règle transverse). La MESURE doit
   continuer (les lignes se règlent, s'apprennent, et c'est par là qu'un sport
   rouvre), mais la PAROLE s'arrête : les lignes de résumé d'un sport absent
   de `odds_api.sports_au_perimetre()` (dérivé de `SPORT_KEYS`, plus le tennis
   dynamique) sont loggées, jamais annoncées. Idem pour les verdicts, qui
   restent persistés pour l'hebdo et le dashboard.

**Règle.** Ne jamais alerter sur un sport qu'on n'achète plus, et ne jamais
faire porter une dédup par une date qu'on rafraîchit sans raison.

Gardiens : `tests/test_learning_telegram.py` (`TestSportHorsPerimetre`,
`TestResumeInchange`) — le résumé écrit ne nomme pas un sport retiré alors que
son seuil, lui, continue d'être posé ; un résumé identique n'est pas réécrit.


### Köln n'est pas Cologne : un match majeur impossible à régler (2026-09-19)

**Symptôme.** Hamburger SV vs 1. FC Köln (Bundesliga, 19/09 13:30 UTC) est
resté `active` pendant 23 h. Chaque audit : « No score yet … RETRY LATER »,
puis « AUDIT STÉRILE — 0 réglé sur 2 éligibles », sortie en ÉCHEC, purge
repoussée. Deux runs rouges de suite, pour UN match.

**Cause.** Le match était là, terminé, dans les deux sources : ESPN publiait
« FC Cologne at Hamburg SV » (2-1, `STATUS_FULL_TIME`) et LiveScore
« Hamburger SV vs FC Cologne ». Les sources de scores traduisent le nom de la
VILLE, la source de cotes garde le nom local. Aucun rapprochement textuel ne
franchit Köln → Cologne : `strict_team_match` refusait, à raison, et
`_journal_alias` a bien journalisé un candidat — que personne ne lisait.
Mesure du jour : 11 autres matchs allemands réglés normalement sur la même
période ; seul l'exonyme bloquait.

**Correctif.** Une table FIXE d'exonymes de villes (`_EXONYMES`,
`core/score_sources.py`), qui AJOUTE une variante du nom servi par la source
— « FC Cologne » vaut aussi « FC Köln » — et laisse `strict_team_match` juger
comme avant. Ce n'est pas le pont d'alias APPRIS (4 alias faux sur 5, voir
« Le pont d'alias ») : rien n'est inféré, rien n'est budgété, chaque entrée
est vérifiable mot à mot.

**Deux gardes posées avec, mesurées pendant l'écriture :**

- *Un libellé d'UN SEUL mot n'est jamais traduit.* ESPN sert aussi
  `name` = « Cologne » ; traduit, il rapprochait « Viktoria Köln » du 1. FC
  par containment. La forme longue (`displayName`) suffit à régler.
- *Ce qui protège du faux règlement n'est pas la finesse du nom*, c'est le
  contrat des voies de score : les DEUX camps, un candidat UNIQUE, statut
  terminé. Vérifié : `strict_team_match` rapproche déjà « Viktoria Köln » de
  « FC Köln » (reste-sigle « FC »), exonyme ou pas — c'est le contrat qui
  rattrape, et il n'a pas bougé.

Gardiens : `tests/test_exonymes.py` (12 tests : les deux sens, le mot entier,
le libellé nu refusé, les voisins de ville, le candidat unique).
`tests/test_perimetre.py::TestCouvertureTolerante` prenait justement Köln /
Cologne comme exemple d'un camp non appariable — l'exemple a changé, la règle
qu'il tient (couverture tolérante à un camp, règlement exigeant les deux) non.


### Un match de coupe fini aux tirs au but ne se réglait jamais (2026-09-24)

**Symptôme.** Trois runs « Predator Audit » de suite en ÉCHEC, RUN STÉRILE
(contrat `core/run_contract`) : 35924530154 (23/09 21:46 UTC), 35954503529
(24/09 04:10), 35959823740 (24/09 05:24), chacun « AUDIT STÉRILE — 0 réglé
sur 3 éligibles ». Quatre signaux restés `active` :

- 10396 Grorud IL vs Moss FK (Norway - NM Cup, Under 3.5) ;
- 10402, même match (fantôme, AH 0 Moss) ;
- 10406 Club Fernando de La Mora vs Libertad Asuncion (Paraguay - Copa
  Paraguay, +1.5) ;
- 10400 AL Bataeh (UAE) vs FC Palm City (UAE Presidents Cup, Palm City +1.0).

Le log le disait en clair : « SETTLE SKIP livescore | Grorud IL vs Moss FK —
statut 'ap', on n'ecrit pas ».

**Cause 1 (prouvée).** `core/score_sources.py` : `_LS_FINISHED = {"ft"}`.
Le refus d'« AP » était VOLONTAIRE, posé le 2026-09-05 : `Tr1`/`Tr2` peuvent
porter le score de la séance de tirs au but. Tant que LiveScore ne voyait que
des championnats, ce refus ne coûtait rien. Mais depuis l'élargissement du
périmètre à LiveScore (2026-09-21, décision opérateur, voir « La porte
d'émission était plus stricte que le règlement »), des matchs de COUPE
nationale sont admis au scan. Un match décidé en prolongation ou aux tirs au
but restait donc `active` jusqu'à expirer, ce qui DÉTRUIT la ligne
d'échantillon, avec des audits stériles en attendant.

MESURÉ le 2026-09-24 sur l'API publique LiveScore, journée 20260923 : 72
événements (FT 66, AP 4, AET 1, Postp. 1). Les champs `Tr1OR`/`Tr2OR`
(« ordinary », score à 90 minutes) sont présents sur les 4 AP et sur le AET :

- Kladno–Banik Ostrava (Czech Cup, AET) : `Tr` 1-2, `Tr1ET`/`Tr2ET` 1-2,
  `OR` 1-1 ;
- Grorud–Moss (AP) : `Tr` 1-1, `OR` 1-1, `Trp` 6-5 ;
- Fernando de la Mora–Libertad (AP) : `OR` 1-1, `Trp` 2-3.

**Correctif.** « FT » règle sur `Tr1`/`Tr2`, comme avant. « AP » et « AET »
(`_LS_FINISHED_APRES_90`) règlent UNIQUEMENT sur `Tr1OR`/`Tr2OR`. Si ces
champs manquent, la ligne est refusée et continue vers les autres voies. Le
refus du 09-05 n'est pas défait : un « AP » sans score à 90 minutes ne règle
toujours pas.

**Cause 2 (NON EXPLIQUÉE).** AL Bataeh–Palm City a été admis au scan reprice
de 11:52 le 23/09 (run 35857024332) GRÂCE à LiveScore (`livescore_connait`
vrai). Après le match, pourtant, la journée LiveScore du 23 ne contient AUCUN
match des Émirats (0 stage), quel que soit le décalage horaire ou le paramètre
testé (`MD`, `countryCode`). Autre relevé du 24/09, les volumes par journée :
22/09 = 144, 23/09 = 72, 24/09 = 64, 25/09 = 146, contre 273 mesurés le
2026-09-04. **Cause inconnue, rien n'a été corrigé ici.** Un match que
LiveScore « connaît » avant le coup d'envoi peut donc disparaître de son flux
après : c'est exactement ce que mesure le critère de retrait daté de
l'élargissement (revue du **2026-10-19**, taux de résolution des ligues
admises). Ce cas y compte.

**Règlement manuel.** Les 4 signaux ont été réglés le 2026-09-24 par
`scripts/backfill_expired_results.py`, avec une nouvelle option
`--statut active` et le fichier `reports/backfill_scores_2026-09-24.json`.
Scores trouvés par recherche web, deux sources concordantes par match :
soccervital + flashscore 0-2, sokascore + footlive 1-1, abc.com.py 1-1 à 90
min. Les issues sont calculées par `core.settlement.determine_outcome` via
`settle_signal`, sans rien saisir à la main : 10400 WIN, 10396 WIN, 10402 PUSH,
10406 WIN. Signal et ledger vérifiés cohérents. Le script lui-même était
cassé : son substitut de `fetch_match_result` ne prenait pas le kwarg
`tsdb_ok` ajouté depuis (TypeError au premier `--write`, rien écrit). Corrigé
par `**_kw`. Un outil de rattrapage qu'on ne lance jamais casse sans bruit.

**Risque NON VÉRIFIÉ.** `_TSDB_FINISHED` accepte « aet » et « pen » chez
TheSportsDB. On n'a pas vérifié si `intHomeScore` y inclut la prolongation.
Si c'est le cas, la même faute existe sur cette voie, dans l'autre sens : un
match réglé sur le score après 120 minutes au lieu d'être refusé.

⛔ Une source de scores ne règle que sur le score à 90 minutes. Un statut
terminé après prolongation n'est réglable que si la source publie SÉPARÉMENT
le score réglementaire. Jamais `Tr1`/`Tr2` sur un « AP »/« AET ».

⚠️ Ne pas « simplifier » en ajoutant « ap »/« aet » à `_LS_FINISHED` : le
match serait réglé sur le score après prolongation (Kladno–Ostrava : 1-2 au
lieu de 1-1, donc un handicap et un total faux).

Gardiens : `tests/test_score_sources.py::TestLiveScore::test_prolongation_regle_sur_le_score_a_90_minutes`
(AP et AET), `::test_prolongation_sans_score_a_90_minutes_ne_regle_pas`,
`::test_les_tirs_au_but_ne_reglent_pas` (AP sans `OR`, conservé).

**Suite du même jour — dernier recours par recherche web (DÉCISION
OPÉRATEUR).** Consigne : « si trouve pas de sources, lancer recherche web »,
avec les IA déjà installées (routine cloud impossible : GitHub non connecté
au compte Claude). Sondé en live : l'API `/api/web_search` d'Ollama répond
avec la clé existante (Mistral : aucune clé ; grounding Gemini : mort en
gratuit). Étage `core.score_sources.result_from_web`, ouvert par l'audit
aux recommandés ≥ 12 h, football seul, 20 req/jour, clé `OLLAMA_SEARCH_KEY`
en app_secrets. **Aucun LLM ne lit le score** (décision du 2026-09-02
tenue) : lecture déterministe du TITRE, deux domaines concordants, aucun
discordant.

⛔ **La première version a RÉGLÉ FAUX en live** : Kladno–Ostrava (coupe
tchèque) lu 1-2 par footballcritic et tvspravy — score APRÈS prolongation,
1-1 à 90 min. La prolongation n'était dite qu'en tchèque (« prodloužení »),
sur des pages SANS score au titre, que le garde par mots-clés ne regardait
pas. Rien n'a été écrit (test à blanc), mais c'est la raison des deux gardes
finales : (1) jamais une compétition à élimination directe
(`ligue_a_elimination`, libellé vide compris) ; (2) une mention de
prolongation dans N'IMPORTE QUEL résultat fait tout refuser. Contre-épreuve
sur 10 matchs de championnat déjà réglés : 2 réglés par le web, 2 issues
identiques à la base, 8 abstentions.

Critère de retrait daté : revue le **2026-10-24** — l'étage SORT à la
première issue contredite, ou sous 50 % de tentatives réglées (« SETTLE web
| » contre « SETTLE SKIP web | »).
Gardiens : `tests/test_score_sources.py::TestRechercheWeb`,
`tests/test_settlement.py::TestPorteWebAudit`.

### Le basket se pariait avant les annonces d'effectif (2026-10-23)

Symptôme : « le basket perd trop » (opérateur). Zone 2-24 h, époque A6,
mise plate, hors taxe : 12-22, −10,20 u, Wilson [21-52 %] pour un point mort
à 52,3 %. Et c'était le sport à la plus grosse mise Kelly du pipeline (0,30,
« confiance max », une intuition jamais validée).

Ce qui a été mesuré, et ce qui a été écarté :
- **La calibration se casse sur UNE tranche.** Gagnés réels contre
  Σ sharp_prob : basket 6-24 h, 5 pour 10,8 (z −2,68, n=19), dérive sharp
  −6,4 % du prix (≈ −3,9 points de proba) ; basket 2-6 h, 7 pour 8,0
  (z −0,54), dérive +0,7 %. Le foot est juste dans les deux tranches (6-24 h :
  89 pour 88,7), le tennis aussi.
- La preuve forte vient de la **présaison** NBA (6-24 h : dérive −6,4 pts,
  z −2,39), déjà coupée le 10-09. En saison régulière, 6-24 h n=7 : la règle
  est cohérente, PAS démontrée.
- **Écartée : « un seul sharp ».** Tout le basket repose sur Pinnacle seul,
  mais le foot mono-sharp gagne (173-106, +25,6 u).
- Le CLV moyen positif (+1,6 %) n'acquittait rien : il vaut ≈ l'edge
  d'entrée (voir *Le CLV du dashboard…*), seule la dérive mesure le marché.

Cause retenue : au basket, blessés, repos et « game-time decisions »
s'annoncent dans les dernières heures. Un Pinnacle à T-10 h ne les contient
pas : l'edge contre 1xbet y est du bruit. Au foot, c'est l'inverse.

Fait (plan approuvé par l'opérateur) :
- `run_engine._shadow_reason` : basket (NBA, Euroleague) à plus de
  `BASKET_AVANT_EFFECTIFS_MIN` (= `learning_layer._TRANCHE_COURTE_MAX_MINUTES`,
  360) → fantôme `basket_avant_effectifs`. `_save` le PROMEUT quand un scan à
  T-2..6 h le revoit avec un edge, par un UPDATE filtré EN BASE sur cette
  raison : aucune autre ligne fantôme ne peut basculer, une recommandée ne
  redevient jamais fantôme. C'est la seule raison réversible.
- ⛔ **Piège évité : la promotion RÉÉCRIT le prix.** Sans copie, le prix de
  T-10 h disparaît, et les seuls fantômes restants sont ceux dont l'edge s'est
  évanoui : la mesure de réouverture aurait été biaisée CONTRE la réouverture
  par construction. `sql/migrate_v10_21_prix_ouverture.sql` ajoute
  `ouverture_sharp_prob` / `ouverture_cote` (signals + ledger + archives),
  posées à l'INSERT, figées au rafraîchissement, recopiées au ledger.
  ⚠️ Migration à appliquer AVANT le déploiement : le repli de schéma de
  `_save` retire TOUTES les colonnes optionnelles, `is_shadow` compris.
- `learning_layer.calibration_stats` / `calibration_par_tranche` (z, dérive
  depuis l'ouverture, réutilise `_derive_stats`), joint au verdict
  `sport_verdict_<sport>` et affiché par le rapport hebdo. CONSULTATIF.
- Kelly : NBA 0,30 → 0,20, Euroleague 0,24 → 0,16 (mise probatoire,
  instruction opérateur du même jour).
- Migration v10_21 appliquée le 2026-10-23 AVANT le déploiement (8 colonnes
  vérifiées en base).

Réouverture fixée d'avance : 30 fantômes de saison régulière réglés à
6-24 h, dérive moyenne ≥ 0 et z ≥ −1 depuis l'ouverture → proposer la
réouverture (instruction opérateur). Kelly restauré sur
`promotion_eligible`.
Gardien : `tests/test_basket_apres_effectifs.py`.


## La règle transverse

### Listes qui divergent — la panne la plus fréquente de ce dépôt

le 2026-08-22, toutes silencieuses). Un fournisseur IA sans clé est ignoré
SANS ERREUR — propriété désirable, mais elle laisse une capacité morte des
mois. Ne JAMAIS tenir à la main une liste qui existe déjà ailleurs : soit on
la dérive (`ops.py::_AI_SECRETS` ← `REGISTRY`, tables sport injectées dans
les templates), soit un test la compare à sa source. Gardiens :
`tests/test_workflow_secrets.py` (clés IA × workflows × `ops.py` ×
`.env.example`, bornes de durée, version de Python unique) et
`tests/test_dashboard_sports.py` (sport → emoji/libellé/ordre).
AVANT d'ajouter un fournisseur, un sport ou un workflow : lire AUDIT.md §2.

