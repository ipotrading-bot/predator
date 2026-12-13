# AUDIT — PREDATOR

> **Document de référence.** Il enregistre ce qui a été vérifié, ce qui a été
> corrigé, et surtout **quel test garde quel invariant**. Quand un doute
> revient sur l'équilibre du système, c'est ici qu'on regarde avant de
> rouvrir le code.
>
> Règle de tenue : on n'écrit ici que ce qui a été **mesuré**. Une hypothèse
> non vérifiée est marquée comme telle. Un document d'audit qui affirme sans
> preuve fait exactement le dégât qu'il prétend éviter.

Passes complètes : **2026-08-22** puis **2026-08-26** (refonte CI + closing
line d'exchange ; compte d'alors : 977 tests, 0 échec). Depuis, chaque
correctif ajoute sa ligne au §2. **Relecture des renvois le 2026-12-13** :
chaque gardien du §2 porte son chemin complet (`tests/<fichier>.py::Nom`), et
`tests/test_documentation.py` vérifie que chaque renvoi de ce fichier existe.
Les sections 3 à 5 sont des RÉCITS DATÉS : elles décrivent l'état du jour
qu'elles nomment, pas le code actuel.

---

## 1. La classe de bug qui domine ce dépôt

Trois des cinq défauts sérieux trouvés le 2026-08-22 sont **la même panne** :
une liste tenue à la main qui a divergé de sa source, sans qu'aucune erreur
ne soit levée.

| Liste | A divergé de | Conséquence mesurée |
|---|---|---|
| Clés IA dans les 7 workflows | `PRODUCTION_SAFE` | OVH et SiliconFlow inatteignables : 2 fournisseurs sur 9 morts en production. **Récidive constatée le 2026-08-26** : 18 fournisseurs au registre, 15 câblés — CEREBRAS/CHUTES/SAMBANOVA/ZHIPU absents de tout workflow. Supprimé à la racine : les workflows ne listent plus aucun secret (`scripts/ci_env.py`, pools DÉRIVÉS du registre). |
| `_AI_SECRETS` dans `scripts/ops.py` | `REGISTRY` | `secrets-push` sautait `OVH_AI_API_KEY` en silence |
| Tables sport→emoji dans `index.html` | `api/index.py` | 3 sports actifs affichés « 🎯 rugbyleague » |
| 6 pieds de page + `/api/health` | (aucune source) | 6 numéros de version différents sur 6 onglets |

**Pourquoi c'est coûteux ici en particulier.** `core/ai_router.py` (retiré
le 2026-12-13) ignorait silencieusement un fournisseur sans clé — et c'est sa propriété *désirable* :
un palier gratuit qui ferme ne doit pas casser un run. La contrepartie, c'est
qu'une capacité peut rester morte des mois sans un log, sans un test rouge.
La suite de tests ne pouvait rien voir : **le code était correct**, c'est le
câblage qui manquait.

**La parade retenue** — ne plus jamais tenir ces listes à la main. Soit elles
sont dérivées de leur source (pools de `scripts/ci_env.py`, tables sport injectées dans les
templates), soit un test compare la copie à la source à chaque exécution.

---

## 2. Invariants et leur gardien

C'est le tableau à consulter avant de toucher à quoi que ce soit.

| Invariant | Gardien |
|---|---|
| Chaque bloc de secrets d'un workflow est conforme à son pool | `tests/test_ci_env.py::test_chaque_bloc_genere_est_conforme_a_son_pool` |
| Aucun secret nommé hors d'un bloc généré | `tests/test_ci_env.py::test_aucun_secret_nommé_hors_dun_bloc_genere` |
| Aucun workflow ne fabrique un dump de secrets (GitHub le refuserait) | `tests/test_ci_env.py::test_aucun_workflow_ne_fabrique_un_dump_de_secrets` |
| Aucun `if:` de job n'utilise le contexte `inputs` nu | `tests/test_ci_env.py::test_aucun_workflow_nutilise_le_contexte_inputs_nu` |
| Aucun pool ne transmet une clé Groq ou Tavily (supprimées le 2026-09-02) | `tests/test_ci_env.py::test_aucun_pool_ne_transmet_groq_ou_tavily` |
| Le step REPRICE ne reçoit aucune clé payante (lisible dans le YAML) | `tests/test_ci_env.py::test_le_step_reprice_ne_peut_mecaniquement_rien_depenser` |
| Un créneau `standard` ne vaut qu'UN scan payant : le second run du même créneau (cron GitHub en retard derrière le rattrapage du chien de garde) se dégrade en `reprice` ; le bouton « Scanner » et l'input `force` en sont exemptés, le chien de garde ne pose jamais `force` ; les heures de créneau sont DÉRIVÉES de `CRON_MODES` ; le créneau n'est marqué servi qu'APRÈS un scan réussi | `tests/test_ci_env.py::TestDegradationDuDoublon`, `tests/test_ci_env.py::TestLeMarquageDuCreneau`, `tests/test_ci_env.py::test_un_run_en_retard_sert_le_creneau_du_pas_son_heure` |
| Les TROIS voies de dépense (closing line imminente, fenêtre favorable, fond) sont adossées au plafond intra-journée : aucune ne peut reprendre l'allocation du jour au premier tick — la closing line garde sa part la plus haute, pas une assiette hors du temps | `tests/test_scan_windows.py::TestRythme::test_closing_line_imminente_reste_prioritaire_mais_suit_l_heure`, `tests/test_scan_windows.py::test_le_tick_de_nuit_ne_peut_plus_manger_la_soiree` |
| `readonly` ne détient aucun jeton d'écriture | `tests/test_ci_env.py::test_readonly_ne_detient_aucun_jeton_decriture` |
| Le pool `settlement` porte les clés de résultats (TheSportsDB ; ESPN et MLB sans clé) et AUCUN pool ne porte une clé api-sports (retirée le 2026-09-03) | `tests/test_ci_env.py::test_le_settlement_porte_les_cles_de_resultats`, `tests/test_ci_env.py::test_aucune_cle_api_sports_dans_les_pools` |
| Le score vient de sources structurées (`core/score_sources`) — JAMAIS d'un LLM, plus d'api-sports | `tests/test_settlement.py::TestFetchMatchResult::test_no_ai_layer_involved` |
| Périmètre d'émission : un match du Tier 2 n'entre que si un exchange confirme son prix sharp (marché vivant) ET si MLB/ESPN peut le régler (ESPN liste le match) ; chaque refus est loggé, ESPN muet = refus | `tests/test_perimetre.py` |
| `meta.perimetre_ligues_exclues` (motifs de libellé, « ; ») écarte un match AVANT toute requête, libellé replié (accents, phase), chaque refus loggé `HORS PÉRIMÈTRE` ; sans clé, rien ne change | `tests/test_perimetre.py::TestLiguesExcluesParLOperateur` |
| Une LIGUE de jeunes (youth, U17–U23, primavera) est hors périmètre AVANT la garde ESPN, homonyme senior ou non (décision opérateur 2026-09-08) ; au règlement et à la relance des expirés, le nom cherché porte l'étage que la ligue connaît (`nom_avec_etage`), donc le score des seniors ne règle jamais le pari des jeunes | `tests/test_ligues_jeunes.py` |
| Le calculateur `/system` affiche des retours CONDITIONNELS (si k bons sur N : pire cas, meilleur cas, point mort), jamais des probabilités ni un taux de réussite ; le bloc MATH reste exactement ses cinq fonctions ; les scénarios sont EXACTS toutes sections confondues (masques de bits, jamais un rappel de `systemReturn` par scénario) | `tests/test_system_page.py::TestScenariosDerivesDuMoteur`, `tests/test_system_page.py::TestSectionsAdditionnees` |
| Sur `/system`, brut = AVANT impôt et net = APRÈS ; la retenue porte sur le gain net de chaque pari GAGNANT (modèle `core/constants.net_b` — un perdant ou un remboursement n'est jamais taxé) et passe par le point unique `taxOfBet` ; le taux vient d'un CHAMP opérateur, jamais d'une constante dans le template, et reste délibérément indépendant de `core.constants.TAX_RATE` qui pilote l'ÉMISSION | `tests/test_system_page.py::TestFiscaliteAppliqueePartout` |
| Le dashboard déclare `color-scheme: dark` (six gabarits + `:root`) et ses gris se lisent par eux-mêmes (`--t2` ≥ 4,5:1, `--t3` ≥ 3:1 sur une carte, contraste CALCULÉ) : sans cela le mode nuit du navigateur réécrit les couleurs et l'opérateur ne voit pas ce qui est codé ; aucun texte sous 10 px ; les commandes et alertes sont des icônes dessinées (`.ic`), jamais un glyphe de police ; `.perf-table` n'a qu'une définition (predator.css) | `tests/test_charte_visuelle.py`, `tests/test_perf_page.py` |
| Chaîne de scores de `score_sources.fetch_score`, dans l'ordre : MLB statsapi → ESPN (Euroleague comprise) → LiveScore → 365scores → TheSportsDB ; chaque étage a le même contrat (deux noms, candidat unique, terminé) | `tests/test_score_sources.py::TestESPN`, `tests/test_score_sources.py::TestChaineAvecESPN`, `tests/test_documentation.py::TestLeReadmeSuitLeCode::test_la_chaine_des_scores_est_celle_de_fetch_score` |
| Toute URL ESPN porte UN jour de 8 chiffres (la plage `dates=A-B` rend HTTP 400, lu comme « sport non couvert » : 47 h d'émission fermée le 2026-09-15) ; un sport réglé hors ESPN ne paie pas de fixtures | `tests/test_score_sources.py::TestESPN::test_jamais_une_plage_de_dates`, `tests/test_perimetre.py::TestESPNFixtures::test_les_fixtures_dun_sport_regle_hors_espn_ne_sont_pas_payees` |
| Un marché de COMPTE (total, handicap) ne se règle qu'avec un DÉCOMPTE : pour un sport dont le score est un drapeau de vainqueur (tennis, MMA → 1-0), les jeux d'ESPN (`linescores`) ; sans eux UNKNOWN, jamais un WIN/LOSS — sinon tout « Moins de » gagne et tout « Plus de » perd | `tests/test_totaux_tennis.py` |
| L'ORDRE de `SPORT_KEYS` décide de la dépense quand le plafond refuse une ligue peuplée : rang de FAMILLE (`DEBUTS_DE_FAMILLE`, dérivé de l'ordre déclaré) d'abord, volume seulement DANS la famille ; aucune clé d'une ligue retirée (`LIGUES_RETIREES`) n'y revient, et ses lignes restent réglables | `tests/test_ordre_de_depense.py` |
| Un score en direct (statut non terminé) ne règle jamais | `tests/test_score_sources.py::TestTheSportsDB::test_un_score_en_direct_ne_regle_pas` |
| La recherche d'équipe TheSportsDB ne décide jamais seule (cas Pastoreo) | `tests/test_score_sources.py::test_une_mauvaise_equipe_du_flou_ne_regle_rien` |
| Deux matchs candidats → refus, jamais un WIN/LOSS deviné | `tests/test_score_sources.py::test_deux_candidats_font_refuser` |
| Un run qui a RÉGLÉ n'est jamais déclaré stérile : le contrat compte les règlements de la relance des expirés en plus du settlement frais, et le verdict est posé APRÈS elle ; ses ÉCHECS, eux, restent hors du contrat (son lot contient des lignes que personne ne peut régler) | `tests/test_audit_priorite.py::TestLeContratNeCompteQueLesRecommandes`, `tests/test_contrat_de_fin.py` |
| On ne PAIE jamais un sport qu'on ne sait pas RÉGLER : `odds_api.sports_payes()` (dérivé de SPORT_KEYS) ⊆ `score_sources.sports_reglables()` ; une ligue retirée (`LIGUES_RETIREES`) n'est jamais aussi achetée | `tests/test_ordre_de_depense.py::TestOnNePaieQueCeQuonSaitRegler` |
| Une revue de ligues en essai s'écrit DANS le module, à côté du critère, et repose une date À VENIR : au 2026-11-18 les dates du 10-20 et du 11-15 étaient dépassées, la première sans trace. Une ligue qui n'émet rien ne déclenche jamais « sous le point mort sur 30 réglés » : lire crédits dépensés / signaux émis (Série B brésilienne, retirée) | `tests/test_ordre_de_depense.py::TestRevueDu18Novembre`, `tests/test_ordre_de_depense.py::TestSerieBBresilienneRetiree` |
| Un retrait de ligue = DEUX gestes (clé hors de `SPORT_KEYS` + motifs dans `meta.perimetre_ligues_exclues`) ; un motif de pays NU déborde sur les autres sports (`ligue_exclue` lit tout libellé) : le football brésilien est écarté par des motifs au format de ses libellés, le tennis joué au Brésil et la Copa Libertadores restent ; odds-api.io ne PAIE aucun match d'une ligue exclue (motifs posés par `run()` avant le Tier 2, même fonction qu'à l'émission) | `tests/test_ordre_de_depense.py::TestBresilRetire`, `tests/test_tennis_odds_api_io.py::TestUneLigueExclueNeSePaiePas` |
| La lecture du marché PAR LIGUE (`core/marche_ligues`, `ops.py marche`) est consultative : recommandés de la zone jouable, z et dérive depuis l'ouverture, drapeau « contre » jamais sous 30 paris, faux positifs attendus affichés ; le moteur ne l'importe pas, aucun workflow ne la lance | `tests/test_marche_ligues.py` |
| La correction favori (`CORRECTION_FAVORI_LOGIT`, Süper Lig turque) ne touche que le « nul remboursé » du football (h2h et handicap 0) de la ligue à la clé EXACTE : +δ au favori, −δ à l'outsider, somme à 1, montée continue depuis 50 %, inverse exact retiré de la dérive ; jamais un handicap à ligne non nulle, un total, une autre ligue ni un autre sport ; chaque correction est loggée | `tests/test_correction_favori.py` |
| Un refus de justesse (`sous_seuil`, `pire_cas`) est noté À PART et écrit en fantôme APRÈS les vrais paris : jamais dans la liste des candidats, zone jouable stricte, une seule ligne par (match, marché), ne tient aucune famille, ne rafraîchit que sa propre ligne, promouvable ; la couche d'apprentissage l'écarte dans `_dater_par_signal` ; rien en REPRICE | `tests/test_refus_de_justesse.py` |
| En REPRICE, un pari NOUVEAU à recommander est rejoué sur le prix soft RELU (`_relire_avant_envoi`, portes de `_evaluer_match`) : confirmé → prix relu, refusé → retiré ; sans identifiant, sans réponse, hors budget ou sur exception il part tel quel ; le slate emporte `_io_id` ; relecture plafonnée et hors de la réserve du plan gratuit | `tests/test_relecture_avant_envoi.py` |
| Les dates de contrôle sont DÉRIVÉES du code (`core/revues`, `ops.py revues`) : une date compte quand elle suit « revue », « REVUE_LE = » ou « ou au » sur sa ligne ; les décisions du 2026-12-01 y figurent toutes ; lecture seule, aucun workflow | `tests/test_revues.py` |
| L'étude des biais de clôture (`scripts/etude_biais_cloture.py`) est rejouable et HORS pipeline : aucun scan, workflow ni module de `core/` ne l'appelle | `tests/test_etude_biais_cloture.py` |
| Un audit qui ne règle rien alerte et repousse la purge | `tests/test_settlement_deterministe.py::TestAuditSterile`, `tests/test_settlement_deterministe.py::TestPurgeNeDetruitPasLechantillon` |
| `expired` n'est plus terminal : chaque audit relance les sources de scores structurées | `tests/test_relance_expires.py` |
| La relance passe APRÈS le settlement frais | `tests/test_relance_expires.py::TestLaPlaceDansLaudit::test_la_relance_passe_apres_le_settlement_frais` |
| Un audit à vide relance quand même les expirés | `tests/test_relance_expires.py::test_un_audit_a_vide_relance_quand_meme` |
| Sans score sûr, la ligne RESTE expirée — jamais un WIN/LOSS deviné | `tests/test_relance_expires.py::TestElleNeDevinePas` |
| Un match réel = UNE ligne de ledger : le jumeau inter-sources est refusé ou promu, jamais inséré (stock nettoyé par `sql/migrate_v10_10`) | `tests/test_ledger_jumeaux.py` |
| Un match réel = UN pari par famille à l'émission : le jumeau d'une autre source (autre match_id) est refusé, `JUMEAU  |` au log | `tests/test_jumeaux_inter_sources.py` |
| NHL en saison régulière seulement (décision opérateur 2026-09-30) : type de saison lu sur ESPN, présaison ou saison inconnue écartées | `tests/test_nhl_saison_reguliere.py` |
| NBA SUSPENDUE (décision opérateur 2026-12-04, question de réactivation le 2027-01-02) : un seul registre `odds_api.LIGUES_SUSPENDUES` — clé gardée dans SPORT_KEYS, zéro appel OddsAPI, poids des jours retiré, signal qui serait parti fantôme `nba_suspendue`, rien ne se rouvre seul | `tests/test_nba_suspendue.py` |
| NBA en saison régulière seulement (décision opérateur 2026-10-09) : libellé « Preseason » ou type de saison ESPN, présaison ou saison inconnue écartées | `tests/test_nba_saison_reguliere.py` |
| Un match (match_id) = UN pari par famille côté/total, d'un scan à l'autre ; le premier annoncé tient | `tests/test_incident_2026_09_15.py::TestParisOpposes` |
| Un seuil appris ne bouge qu'après 20 réglés neufs (`meta.learning_bases_v2`) ; un plafond exige une bande sous son point mort et n ≥ 10 | `tests/test_incident_2026_09_15.py::TestCliquet`, `tests/test_incident_2026_09_15.py::TestPlafondEtBandes` |
| Un seuil est une FONCTION de la preuve, sans mémoire : défaut, sauf perte ou gain PROUVÉS contre l'annoncé (z ±1,96 ou Wilson), non contredits par les fantômes ; la dérive sharp ne compte que par son EXCÉDENT sur la référence commune et ne monte jamais un seuil ; un sport calibré ne quitte jamais son défaut | `tests/test_seuils_sans_cliquet.py` |
| L'écart Pinnacle–exchange mesuré à l'entrée part avec le signal jusqu'au ledger (`sharp_divergence_pts`, v10_22) ; plus aucun écrivain des quatre colonnes mortes que v10_23 retire | `tests/test_ecart_sharp.py` |
| Un jumeau de ledger exige le MÊME coup d'envoi (fenêtre `match_reel.fenetre_jumeau_min`, celle de l'émission) ; heure inconnue → on écrit | `tests/test_ledger_jumeaux.py::TestLeCoupDEnvoiFaitPartieDeLaCle` |
| Le retournement d'une ligne d'exchange garde toute la ligne (`commence_time` compris) et ne lève jamais sur un prix absent ; un sport en panne à la récolte est sauté, le run sort quand même en ÉCHEC à chacune de ses sorties | `tests/test_audit_general_2026_10_29.py` |
| Nul en moneyline à deux issues = PUSH ; le côté d'un total vient de `market_key`, sans côté lisible → UNKNOWN | `tests/test_audit_general_2026_10_29.py::TestReglement` |
| `meta` : seules les familles de clés DATÉES (`meta_retention.PREFIXES_DATES`) sont purgées après 60 jours, par l'audit, après l'apprentissage ; jamais le ledger | `tests/test_audit_general_2026_10_29.py::TestRetentionMeta` |
| Telegram (décisions opérateur 2026-10-29) : paris à jouer puis TOUJOURS les encore jouables (silence si ni l'un ni l'autre), résultats de chaque audit + encore jouables, bilan de la veille une fois par jour au format demandé, alertes techniques, rapport du lundi ; ni digest ni résumé d'apprentissage | `tests/test_telegram_format.py`, `tests/test_rapport_alertes.py` |
| Le plafond du Tier 2 (`MAX_MATCHES`, à tour de rôle par sport) se pose APRÈS le périmètre et AVANT la photographie du slate ; le Tier 1 n'est jamais coupé | `tests/test_perimetre_avant_plafond.py` |
| Le rapport hebdo part en autant de messages qu'il en faut (coupe entre deux sections, 3 800 caractères au plus, aucune ligne perdue) ; un seul morceau refusé fait échouer le job | `tests/test_hebdo_decoupage.py` |
| Le Tier 2 tourne à CHAQUE tick — jamais conditionné au succès du Tier 1 (seul REPRICE exempte) ; les gates décisifs (LOWPROB) et la purge loggent ce qu'ils jettent ; tout DELETE de `signals` dans la purge est scopé `status='active'`, table de règles comprise | `tests/test_tier2_toujours.py` |
| Toute table `_archive` créée dans `sql/` est refermée (RLS + REVOKE anon) — liste DÉRIVÉE des CREATE TABLE, jamais tenue à la main | `tests/test_migrations_rls.py` |
| Un signal FANTÔME (`is_shadow`, posé AVANT la persistance, figé au rafraîchissement) n'apparaît ni sur `/`, ni sur `/api/signals`, ni sur `/audit`, ni dans le digest Telegram ; la règle T-2h vaut par signal, borne importée de `learning_layer` | `tests/test_signaux_fantomes.py` |
| Basket > T-6h = fantôme `basket_avant_effectifs` (borne importée de `learning_layer._TRANCHE_COURTE_MAX_MINUTES`) — SAUF la NBA de saison régulière, rouverte le 2026-12-01 par LIBELLÉ de ligue (`_nba_rouverte`, drapeau `NBA_AVANT_EFFECTIFS_ROUVERTE`) : Euroleague, présaison et tout autre « basketball » restent retenus ; raison promouvable, par un UPDATE filtré en base sur elle ; le prix d'ouverture part à l'INSERT, n'est jamais réécrit et atteint le ledger ; la calibration par tranche est jointe au verdict et n'est lue par aucune décision | `tests/test_basket_apres_effectifs.py` |
| Un crédit OddsAPI n'achète jamais un fantôme : le pré-vol compte les matchs JOUABLES (T-2h + marge, borne importée de `learning_layer`) et saute une ligue qui n'en a plus ; chaque fenêtre favorable contient au moins un cron standard | `tests/test_odds_api_preflight.py`, `tests/test_scan_windows.py` |
| Telegram annonce CHAQUE pari recommandé en simple, une fois (dédup 24 h par pari, tampon posé seulement après un envoi accepté) — aucun combiné ne conditionne l'annonce | `tests/test_telegram_format.py::TestParisAJouer`, `tests/test_telegram_format.py::TestTamponApresEnvoiAccepte`, `tests/test_reprice_mode.py::test_dedup_signals_for_telegram` |
| Le curseur tourne : toutes les lignes sont couvertes, pas seulement les 12 premières | `tests/test_relance_expires.py::TestLeBudgetEtLeCurseur` |
| Une panne de relance ne fait pas échouer un audit qui a réglé | `tests/test_relance_expires.py::test_une_panne_de_relance_ne_fait_pas_echouer_laudit` |
| Le pool `scan` transmet `FREE_SOURCES_PROXY` si un secret GitHub la porte ; la valeur se lit d'abord dans `app_secrets` (`core/net.py`) | `tests/test_ci_env.py::test_le_pool_scan_porte_le_proxy_des_sources_filtrees_par_ip` |
| Un scan qui écarte plus de la moitié de ses marchés vivants prévient Telegram (`alert_perimetre`, TTL `_ALERT_TTL_H`) ; muet sans Supabase et sous 5 vivants | `tests/test_perimetre.py::TestAlertePerimetre` |
| La mesure LiveScore au périmètre COMPTE sans rien laisser passer de plus | `tests/test_perimetre.py::TestMesureLiveScore` |
| Un match fini en prolongation / aux tirs au but ne se règle que sur le score à 90 min (LiveScore `Tr1OR`/`Tr2OR`), sinon refus | `tests/test_score_sources.py::TestLiveScore` |
| LiveScore admet et règle aussi tennis et hockey (décision opérateur 2026-11-10, revue 2026-12-10) : tennis sur « FT » seul, vainqueur par sets + décompte des jeux, ordre inverse accepté, double refusé, abandon/forfait non réglés ; hockey sur le score final prolongation comprise ; football toujours à 90 min | `tests/test_livescore_tennis_hockey.py` |
| Un club nommé autrement par la source de scores (sponsor, ancien nom) se règle par une table FIXE d'alias (`_ALIAS_CLUBS`) : nom ENTIER, deux mots au moins, deux sens ; le contrat (deux camps, candidat unique, terminé) ne bouge pas | `tests/test_alias_clubs.py` |
| Le pliage des noms (`score_sources._fold`) ramène à sa lettre latine toute lettre SANS décomposition Unicode vue sur une affiche réelle (« ı » turc, table fixe `_LETTRES_SANS_DECOMPOSITION`) ; le contrat (deux camps, candidat unique, terminé) ne bouge pas | `tests/test_pliage_lettres.py` |
| Un pays écrit autrement par la source de scores ou en français (« Czech Republic » / « Czechia » / « République tchèque ») se règle par une table FIXE de groupes (`_ALIAS_PAYS`) : nom ENTIER, étage reporté ; `ops.py noms` vérifie les signaux actifs | `tests/test_alias_pays.py` |
| Verdicts et classement par sport : mise plate À CÔTÉ du ROI Kelly, et lignes postérieures à `CALIBRATION_EPOCH` seulement | `tests/test_learning_layer.py::TestMisePlateEtEpoque` |
| Couche IA RETIRÉE (2026-12-13) : `core/ai_router.py` et `core/ai_search.py` absents, aucun import, aucun nom de modèle dans le code, aucune commande `ops.py ai` | `tests/test_ia_retiree.py::test_les_deux_modules_n_existent_plus`, `tests/test_ia_retiree.py::test_aucun_fichier_n_importe_la_couche_ia`, `tests/test_ia_retiree.py::test_aucun_nom_de_modele_dans_le_code`, `tests/test_ia_retiree.py::test_ops_py_n_a_plus_de_commande_ia` |
| Marchés de prédiction RETIRÉS (Polymarket puis Kalshi, 2026-12-13, décision opérateur : mesure de consensus sans lecteur, 0 match apparié) : `core/prediction_markets.py` et `core/free_sources.py` absents, plus d'appel dans le harvester ni d'entrée dans `CALL_ORDER`, aucun .py hors tests ne cite « kalshi » | `tests/test_vague2_sources.py::test_les_modules_du_consensus_n_existent_plus`, `tests/test_vague2_sources.py::test_aucun_fichier_python_ne_cite_le_marche_de_prediction`, `tests/test_vague2_sources.py::test_le_harvester_et_le_registre_n_appellent_plus_le_consensus` |
| Aucun pool, aucun workflow, aucune ligne active de `.env.example` ne nomme une clé de fournisseur IA | `tests/test_ia_retiree.py::test_aucun_pool_ne_transmet_de_cle_ia`, `tests/test_ia_retiree.py::test_aucun_workflow_ne_nomme_de_cle_ia`, `tests/test_ia_retiree.py::test_l_exemple_d_environnement_ne_propose_aucune_cle_ia` |
| Un scan standard RÉCLAME son créneau avant de payer ; une réclamation fraîche dégrade le second run du même créneau | `tests/test_ci_env.py::TestDegradationDuDoublon` |
| Titan007 ne redemande pas un fichier de cotes connu absent depuis < `SANS_COTES_TTL_H` | `tests/test_titan007.py::test_un_sid_sans_cotes_recemment_nest_pas_redemande` |
| Aucun pool ne transmet un secret de relais Cloudflare, et `core/net.py` n'en connaît plus (retiré le 2026-09-10 : un secret oublié a détourné ESPN vers un Worker qui répondait 403) | `tests/test_ci_env.py::test_aucun_pool_ne_transmet_un_secret_de_relais`, `tests/test_free_sources_wiring.py::TestRelaisRetire` |
| Le préflight refuse une `SUPABASE_SERVICE_KEY` qui n'est pas `service_role` | `tests/test_ci_env.py::test_preflight_refuse_une_cle_qui_nest_pas_service_role` |
| `ODDS_API_KEY` n'est PLUS requise (la garde échouait fermé) | `tests/test_ci_env.py::test_preflight_odds_api_key_nest_plus_requise` |
| Le Tier 1 est rallumé par `MODE_ENV` (standard seulement), jamais par défaut ni en reprice | `tests/test_ci_env.py::test_le_tier_1_est_rallume_par_le_workflow_pas_par_le_module` |
| Rythme mensuel OddsAPI : allocation = pool ÷ jours restants, plafond intra-journée, parts par priorité, ligues les plus peuplées d'abord | `tests/test_scan_windows.py::TestRythme`, `tests/test_scan_windows.py::test_fetch_odds_sert_les_ligues_les_plus_peuplees_d_abord`, `tests/test_scan_windows.py::test_build_spend_policy_porte_le_rythme` |
| Une ligue MESURÉE sans match exploitable chez OddsAPI (meta `oddsapi_exec_<ligue>`, 7 j) n'est achetée qu'après le Tier 2, par `eventIds`, pour ses seuls matchs cotés ailleurs par un book d'exécution — 0 crédit sinon ; pré-vol en panne → achat normal ; le rythme compte le coût réel (`x-requests-last`) | `tests/test_achat_differe.py` |
| Les jours restants du rythme OddsAPI se comptent jusqu'à la RECHARGE du 1er du mois (00:00 UTC), jamais sur un cycle glissant de 30 j qui dérive du calendrier | `tests/test_scan_windows.py::TestCycleCalendaire` |
| Le chien de garde ne dispatche un rattrapage qu'après une RELECTURE (lecture sans cache, requête de forme différente) qui confirme le retard ; une relecture impossible ne l'empêche jamais de tirer | `tests/test_watchdog_worker.py::TestLecturePerimee` |
| La période RÉELLE d'un seuil de fraîcheur du chien de garde (premier passage du Worker où l'âge le dépasse) n'est jamais sous la cadence du cron ; pour `scan.yml` (reprice) et `closing_line.yml` elle lui est ÉGALE ; un créneau dispatché tient lieu de tick de fraîcheur au même passage | `tests/test_watchdog_worker.py::test_le_worker_ne_tire_jamais_plus_vite_que_le_cron`, `tests/test_watchdog_worker.py::test_reprice_et_cloture_tournent_a_leur_cadence_prevue`, `tests/test_watchdog_worker.py::test_un_creneau_dispatche_tient_lieu_de_tick_de_fraicheur` |
| Un Tier 1 allumé mais vide descend quand même au Tier 2 | `tests/test_oddsapi_obsolete.py::…::test_tier_1_allume_mais_vide_descend_au_tier_2` |
| Il n'y a que DEUX modes de scan (`standard`, `reprice`), exactement les crons de `scan.yml`, les options du dispatch et les budgets `SCAN_TIMEOUTS` ; `REPRICE=1` vient de `MODE_ENV`, jamais du YAML ; le chien de garde rattrape `scan.yml` en `reprice` ; la règle fantôme T-2h vaut par SIGNAL, aucune par mode | `tests/test_ci_env.py::test_il_ny_a_que_deux_modes`, `tests/test_ci_env.py::test_le_dispatch_de_scan_yml_noffre_que_les_modes_connus`, `tests/test_ci_env.py::test_reprice_vient_de_mode_env_pas_du_yaml`, `tests/test_timeout_par_mode.py`, `tests/test_watchdog_worker.py`, `tests/test_signaux_fantomes.py::TestRaisonDuFantome::test_aucune_raison_par_mode` |
| Chaque cron de `scan.yml` a sa ligne dans `CRON_MODES` | `tests/test_ci_env.py::test_la_table_cron_mode_est_exactement_les_crons_de_scan_yml` |
| `closing_line.yml` ne tire jamais plus vite que `CLOSING_LINE_REFRESH_MIN` | `tests/test_ci_env.py::test_closing_line_cadence_alignee_sur_refresh_min` |
| `.env.example` documente tout credential réellement lu | `tests/test_workflow_secrets.py::test_env_example_documente_les_credentials_reellement_lus` |
| Chaque job GitHub a une borne de durée | `tests/test_workflow_secrets.py::test_chaque_job_a_une_borne_de_duree` |
| Les runners déclarent Python une seule fois, dans l'action composite | `tests/test_workflow_secrets.py::test_la_version_de_python_des_runners_est_declaree_une_seule_fois` |
| Tout sport actif a emoji + libellé + libellé court + ordre | `tests/test_dashboard_sports.py::test_tout_sport_actif_est_couvert` |
| Les sports retirés gardent leur emoji (lignes historiques) | `tests/test_dashboard_sports.py::test_les_sports_retires_gardent_leur_emoji` |
| `index.html` ne redéfinit pas les tables sport en dur | `tests/test_dashboard_sports.py::TestPasDeTableDupliquee` |
| Tout sport scanné a un seuil d'edge par défaut | `tests/test_dashboard_sports.py::test_les_seuils_appris_couvrent_le_meme_perimetre` |
| `/api/audit/run` échoue **fermé** sans jeton | `tests/test_api_admin_auth.py::test_sans_jeton_configure_la_route_refuse` |
| Le jeton ne se devine pas préfixe par préfixe | `tests/test_api_admin_auth.py::test_bon_prefixe_mais_jeton_tronque_refuse` |
| Les refus sont indiscernables entre eux | `tests/test_api_admin_auth.py::test_la_reponse_ne_dit_pas_pourquoi` |
| Aucune exception brute ne part dans une réponse HTTP | `tests/test_api_admin_auth.py::TestPasDeFuiteDansLesReponses` |
| `/api/health` répond base injoignable et ne publie aucun secret | `tests/test_api_admin_auth.py::TestSondeDeSante` |
| Aucun mois antérieur à l'époque (août 2026) ne remonte sur /performance | `tests/test_mission2_dashboard_quota.py::test_une_fenetre_elargie_ne_rouvre_pas_juillet` |
| La fenêtre reste glissante AU-DESSUS de l'époque (pas figée) | `tests/test_mission2_dashboard_quota.py::test_la_fenetre_reste_glissante_au_dessus_de_lepoque` |
| L'archivage ne touche jamais un signal `active` | `tests/test_mission2_dashboard_quota.py::test_le_script_darchivage_de_juillet_existe_et_narchive_pas_a_laveugle` |
| Tout sport-type servi a Kelly/seuil/quotas/emoji/labels — y compris `tennis`, invisible au test statique | `tests/test_new_sports_phase3.py::TestInvariantDesQuatreFichiers` |
| Les clés tennis sont dynamiques (jamais statiques dans `SPORT_KEYS`) et injectées dans `fetch_odds` | `tests/test_tennis_discovery.py::TestInjectionDansFetchOdds` |
| Un seul `GET /sports` par scan (la découverte réutilise la sonde) | `tests/test_tennis_discovery.py::test_un_seul_get_sports_par_scan` + `tests/test_odds_api_keypool.py` |
| NCAAF a son sport-type dédié, Kelly < NFL, contexte de settlement « NCAA » (clé OddsAPI retirée du scan le 2026-10-06, `LIGUES_RETIREES` ; le sport-type reste pour les lignes passées) | `tests/test_new_sports_phase3.py::TestNCAAF` |
| `.python-version` reste sur la version de **Vercel** (3.12), jamais « alignée » sur les workflows | `tests/test_workflow_secrets.py::test_python_version_appartient_a_vercel` |
| `vercel.json` et `.python-version` annoncent la même version | `tests/test_workflow_secrets.py::test_vercel_json_annonce_la_meme_version_que_python_version` |
| Les workflows sont d'accord entre eux sur Python 3.11 | `tests/test_workflow_secrets.py::test_les_workflows_partagent_une_seule_version_de_python` |
| Vercel ne déploie pas AUSSI depuis Git (sinon le `needs: test` est décoratif) | `tests/test_workflow_secrets.py::test_vercel_ne_deploie_pas_aussi_depuis_git` |
| `deploy` est le seul job à porter un `environment:` | `tests/test_workflow_secrets.py::test_le_deploiement_est_le_seul_job_a_porter_un_environnement` |
| La closing line d'exchange lit le prix de l'EXCHANGE, jamais le prix d'entrée | `tests/test_closing_line_exchange.py::test_le_prix_capture_est_celui_de_lexchange_pas_le_pinnacle_dentree` |
| Football sans prix de nul : refus, jamais de repli sur le moneyline | `tests/test_closing_line_exchange.py::test_football_sans_prix_de_nul_est_refuse` |
| Le prix soft d'entrée est EXÉCUTABLE, jamais dévigorisé | `tests/test_prix_executable.py::TestToBinaryRendLePrixExecutable` |
| Le prix exécutable est toujours SOUS le prix dévigorisé | `tests/test_prix_executable.py::test_le_prix_executable_est_toujours_sous_le_prix_devigorise` |
| Football sans nul : refus, jamais de repli sur le moneyline | `tests/test_prix_executable.py::test_football_sans_nul_est_refuse_jamais_rabattu_sur_le_moneyline` |
| Le prix soft vient d'UN book d'EXÉCUTION (`EXECUTION_BOOKS`), jamais d'un autre : odds-api.io et titan007 ne lisent qu'eux ; le 1X2 est un bloc par book, jamais un maximum par issue | `tests/test_odds_api_io.py::test_chaque_ligne_porte_son_book_al_adalah_2026_09_07`, `tests/test_titan007.py::test_un_bloc_par_book_d_execution_jamais_un_max_par_issue` |
| Entre books d'exécution, le line shopping est À LIGNE ÉGALE et chaque côté de chaque barreau porte son book ; le 1X2 se départage sur le prix FINAL, bloc contre bloc ; `soft_book` voyage jusqu'au signal, à la base, au ledger et à Telegram | `tests/test_second_book_execution.py` |
| Hors football, un bloc qui cote le NUL est un 1X2 de temps réglementaire, pas une moneyline : aucun prix exécutable côté soft (`math_engine.nul_cote`), ni bouche-trou ni contre-expertise ni consensus côté sharp ; OddsAPI ne le compte plus comme book d'exécution (la ligue passe en achat différé) ; chaque refus loggé `1X2 RÉGL.` | `tests/test_temps_reglementaire.py` |
| Les marchés à ligne d'un book qui règle un sport sur 60 minutes (`execution_books.TEMPS_REGLEMENTAIRE`) sortent de la comparaison, sauf les handicaps à \|ligne\| ≥ 1,5 ; le book suivant continue de servir la ligne ; le moteur ne nomme ni book ni sport ; refus loggé `TEMPS RÉGL.` | `tests/test_temps_reglementaire.py::TestLaTableDuTempsReglementaire`, `tests/test_temps_reglementaire.py::TestLeMoteurNeCompareQueLeMemePari` |
| Hors football, « réglable » exige les DEUX camps chez ESPN (un seul = homonyme) ; le football reste tolérant sur un camp | `tests/test_temps_reglementaire.py::TestReglableExigeLesDeuxCampsHorsFootball`, `tests/test_perimetre.py` |
| Une franchise qu'ESPN nomme « <ville> <surnom> » ne s'apparie pas par son surnom ou sa ville seuls quand le reste du nom du signal contredit l'autre moitié (« South Florida Bulls » ≠ « Chicago Bulls », « Texas Stars » ≠ « Dallas Stars ») — à l'émission comme au règlement ; clubs de football et athlètes inchangés | `tests/test_homonymes_franchise.py` |
| Un signal au-dessus du plafond d'edge appris sort FANTÔME `plafond_edge` (mesuré, jamais jeté) et ne coûte aucun pari envoyé : hors quota, ne tient aucune famille contre un pari normal, passe après les raisons de zone, promu s'il est revu sous le plafond | `tests/test_plafond_en_fantome.py` |
| Le verdict par sport et la ligne par sport du rapport hebdo jugent le périmètre VIVANT (ni présaison NBA, ni ligue exclue par l'opérateur), par la définition que lit le scan ; plafonds, seuils et ordre des sports gardent toutes les lignes | `tests/test_verdict_perimetre_vivant.py` |
| `ops.py nba` : points pris sur la clôture lus chez ESPN, signe par marché et par camp, match apparié par l'heure, Wilson + point mort, plafond de requêtes, critère de retrait daté, aucun cron | `tests/test_points_cloture.py` |
| 365scores (football, remplace la recherche web Ollama devenue payante le 2026-11-13) ne règle que le statut « Ended » — jamais prolongation, tirs au but, tapis vert, reporté ni suspendu —, les deux camps dans l'ordre, candidat unique, APRÈS ESPN et LiveScore et avant TheSportsDB ; budget et critère de retrait daté (2026-12-13) écrits dans le module ; l'étage web et `web_ok` n'existent plus | `tests/test_scores365.py` |
| Purge : UNE horloge par signal — coup d'envoi lisible → 48 h après lui (96 h en famine), sinon 48 h après l'émission ; on archive et on supprime exactement les mêmes lignes ; aucune règle de purge sur `created_at` seul | `tests/test_purge_horloge.py` |
| L'Euroleague se règle par l'API officielle de la ligue (pseudo-chemin `EUROLEAGUE_PATH`, une requête par run, budget `EUROLEAGUE_DAILY_BUDGET`), sous la forme d'un événement ESPN : deux noms stricts, candidat unique, `played` ET scores posés ; chaque nom d'OddsAPI désigne un seul club ; critère de retrait daté dans le module | `tests/test_euroleague_scores.py` |
| odds-api.io paie au tennis les matchs appariés au pré-vol gratuit d'un tournoi RETENU (500 et plus) D'ABORD, puis les autres simples (250, Challengers, WTA 125 — décision opérateur du 2026-11-10) dans la limite du plafond, ceux à prix d'exchange devant ; ITF, UTR et doubles ne se paient jamais ; les noms sortent prénom d'abord ; « Totals (Games) » est le total, pas les aces ni le premier set | `tests/test_tennis_odds_api_io.py` |
| La liste des books d'exécution n'existe qu'en un endroit ; sources, clés OddsAPI, moteur et dashboard en dérivent ; la fiche affiche le book de la LIGNE | `tests/test_book_execution.py` |
| Smarkets entre en comblement derrière Matchbook (Betfair retiré le 2026-09-09), scans standard seulement, budget 2 000 req/j, critère de retrait écrit dans `core/smarkets.py` (revue du 2026-09-22 faite les 2026-09-20 et 2026-10-22 : Smarkets reste ; aucune nouvelle échéance n'a été fixée depuis) ; cotes en centièmes de %, milieu back/lay, « at » inversé | `tests/test_smarkets.py` |
| Une échelle d'exchange (Matchbook, Smarkets) ne cote chaque point qu'UNE fois, celui du match entier : un marché qui porte le nom d'une équipe est un sous-marché, un point coté deux fois est refusé (`_echelle`), la ligne d'un runner est son DERNIER mot et un quart de ligne « (a/b) » n'en a pas | `tests/test_matchbook.py::TestLesTotauxDEquipeNommesParLeClub`, `tests/test_matchbook.py::TestUnQuartDeLigneNEstPasUneLigne`, `tests/test_smarkets.py::test_un_point_cote_deux_fois_est_refuse_sans_casser_la_source` |
| Les lots Smarkets restent sous les plafonds mesurés de l'API (100 marchés par /contracts/, 200 par /quotes/) ; la source a un budget de temps propre et nomme les sports non lus | `tests/test_smarkets.py::test_les_lots_restent_sous_les_plafonds_mesures_de_l_api`, `tests/test_smarkets.py::test_les_cotes_sont_groupees_et_chaque_marche_cote_a_ses_contrats`, `tests/test_smarkets.py::test_le_budget_de_temps_arrete_la_lecture_en_nommant_ce_qui_manque` |
| odds-api.io lit le calendrier par PAGES (football et football américain sur plusieurs pages depuis le 2026-10-03, `ODDS_API_IO_EVENTS_PAGES_*`) et sert les majeures avant le cap ; caps par sport dans `MAX_EVENTS_PAR_SPORT`, défaut `MAX_EVENTS` (le test ne couvre pas le cap du football américain) | `tests/test_odds_api_io.py::test_les_majeures_passent_avant_le_cap`, `tests/test_odds_api_io.py::test_le_cap_du_foot_est_120_les_autres_60` |
| Une section féminine/jeunes ne prend jamais le rang de sa ligue ; la phase après la virgule ne compte que pour le RANG | `tests/test_source_adapter.py::TestPrioriteDeLigue` |
| Le moteur nomme le prix `executable_odd` ; la colonne reste `xbet_odd` | `tests/test_prix_executable.py::TestSignalEnMemoire` |
| Un DNB synthétique annonce la répartition de ses DEUX jambes | `tests/test_prix_executable.py::TestAdviceAnnonceLesDeuxJambes` |
| Le point mort équilibre le GAIN NET et la mise perdue, pas le payout brut | `tests/test_stats_utils.py::TestPBreakeven` |
| Sans taxe, le point mort vaut exactement 1/cote | `tests/test_stats_utils.py::test_sans_taxe_le_point_mort_est_la_probabilite_implicite` |
| Le ROI pondéré Kelly est NET de taxe, et calculé en un seul endroit | `tests/test_taxe_reelle.py::TestFormuleUnique` |
| `learning_layer` dérive son point mort de `constants.TAX_RATE` | `tests/test_learning_layer.py::TestBreakevenUsesOperatorTaxRate` |
| La courbe d'équité du disjoncteur est nette de taxe | `tests/test_taxe_reelle.py::TestDrawdownFiscalise` |
| `tax_engine.DEFAULT_TAX_RATE` est DÉRIVÉ de `constants.TAX_RATE` | `tests/test_taxe_reelle.py::TestUnSeulTaux` |
| L'oracle LLM n'existe plus (supprimé le 2026-09-02 avec Groq/Tavily) | `tests/test_closing_line.py::TestCaptureClosingLines::test_loracle_web_nexiste_plus` |
| L'exchange est confronté à Pinnacle même quand celui-ci existe | `tests/test_contre_expertise_exchange.py::TestLaContreExpertiseARemplaceLeContinue` |
| Deux avis sharp trop divergents REFUSENT le match entier | `tests/test_contre_expertise_exchange.py::TestLeRefusPorteSurLeMatchEntier` |
| La divergence sharp se mesure en POINTS de probabilité | `tests/test_contre_expertise_exchange.py::TestLaDivergenceSeMesureEnPointsDeProbabilite` |
| Un carnet illisible ne vaut pas un carnet en désaccord | `tests/test_contre_expertise_exchange.py::test_un_carnet_illisible_ne_juge_pas` |
| L'exchange entre au consensus sans jamais écraser Pinnacle | `tests/test_contre_expertise_exchange.py::test_pinnacle_reste_la_reference_et_nest_jamais_ecrase` |
| L'exchange est exclu du juge de divergence CV, pas du vote | `tests/test_contre_expertise_exchange.py::test_lexchange_est_exclu_du_juge_pas_du_vote` |
| Le garde VOLATILE mord toujours entre bookmakers | `tests/test_contre_expertise_exchange.py::test_le_garde_volatile_mord_toujours_entre_bookmakers` |
| Aucune ligne de `signals` n'est supprimée pour être réécrite | `tests/test_db.py::TestLeDeleteInsertADisparu` |
| `core.db` n'expose plus de remplacement de ligne (vérifié sur l'AST) | `tests/test_db.py::test_aucun_module_ne_reference_encore_le_remplacement_de_ligne` |
| Un échec d'écriture ne détruit plus la ligne | `tests/test_db.py::test_un_echec_ne_detruit_plus_rien` |
| La capture de closing line ne supprime jamais de ligne | `tests/test_closing_line.py::test_le_remplacement_de_ligne_nexiste_plus_dans_audit_engine` |
| Un seul signal ACTIF par (match_id, market_key) — garanti par la base | `sql/migrate_v10_7_signals_unique_active.sql` + `tests/test_save_preserving.py::TestB2LaBaseArbitre` |
| `_save` ne LIT plus avant d'écrire quand la clé est connue | `tests/test_save_preserving.py::test_aucun_select_prealable_quand_la_cle_est_connue` |
| Une ligne réglée entre-temps ne fait pas perdre le signal | `tests/test_save_preserving.py::test_une_ligne_reglee_entre_temps_libere_la_place` |
| Un match sans identifiant n'est pas écrit | `tests/test_save_preserving.py::TestB2LaBaseArbitre::test_deux_matchs_sans_identifiant_ne_s_ecrasent_pas` |
| Une violation d'unicité n'est pas prise pour une panne d'écriture | `tests/test_save_preserving.py::TestB2ReconnaissanceDeLaViolation` |
| Une seule ligne de ledger par signal | `sql/migrate_v10_8_ledger_unique_signal.sql` + `tests/test_db.py::TestLedgerIdempotent` |
| Un rejeu de règlement n'alerte pas et ne duplique pas | `tests/test_db.py::test_un_second_enregistrement_ne_duplique_pas_ni_nalerte` |
| Un résultat réel remplace une absence de résultat, jamais l'inverse | `tests/test_db.py::test_un_resultat_reel_remplace_une_absence_de_resultat` |
| Deux signaux sur la même affiche coexistent au ledger | `tests/test_db.py::test_deux_signaux_distincts_sur_la_meme_affiche_coexistent` |
| La reconnaissance d'une violation d'unicité est DÉRIVÉE, pas recopiée | `tests/test_save_preserving.py::…::test_la_reconnaissance_est_derivee_pas_recopiee` |
| Le disjoncteur filtre WIN/LOSS CÔTÉ SQL (sinon fenêtre réelle = 1/20) | `tests/test_risk_manager.py::TestB4LaFenetreEstReelle` |
| Le filtre part dans la requête, pas après coup | `tests/test_risk_manager.py::test_le_filtre_est_demande_a_la_base_pas_applique_apres_coup` |
| Un gain sans cote est ÉCARTÉ, jamais valorisé à 2.0 | `tests/test_risk_manager.py::TestB4UneCoteManquanteNestPasInventee` |
| Une perte sans cote est CONSERVÉE (l'écarter embellirait le portefeuille) | `tests/test_risk_manager.py::test_une_perte_sans_cote_est_CONSERVEE` |
| Un run stérile sort en ÉCHEC, il n'affiche plus une coche verte | `core/run_contract.py` + `tests/test_contrat_de_fin.py` |
| Zéro signal reste VERT — c'est le résultat attendu depuis A1 | `tests/test_contrat_de_fin.py::TestZeroNestPasUnEchec` |
| Les trois conditions sont des CONJONCTIONS, jamais des seuils | `tests/test_contrat_de_fin.py::TestLesTroisContradictions` |
| Le contrat est réellement appelé aux trois sorties | `tests/test_contrat_de_fin.py::TestLeContratEstReellementCable` |
| Un audit à 0 réglé sur N éligibles sort rouge | `tests/test_contrat_de_fin.py::TestLauditSterileSortEnEchec` |
| Un scan qui n'a rien persisté sort rouge | `tests/test_contrat_de_fin.py::TestLeScanQuiNePersisteRienSortEnEchec` |
| /performance affiche le taux de résolution (biais de survie) | `tests/test_mission2_dashboard_quota.py::TestTauxDeResolution` |
| « Le même match réel » a UNE définition (`core/match_reel.meme_match_reel`), partagée par la garde d'émission et le regroupement des cartes du dashboard ; au tennis la fenêtre est de 12 h et l'ordre des mots d'un nom de joueur ne compte pas | `tests/test_match_reel.py`, `tests/test_dashboard_groups.py::TestLeMatchReelPasLeLibelle` |
| `closed` (clos sur sa seule clôture, score introuvable) est un score manqué : compté au dénominateur du taux de résolution et repris par la relance comme `expired`, signaux sur la moitié du lot au plus | `tests/test_relance_expires.py::TestClosedEstReprisCommeExpired`, `tests/test_mission2_dashboard_quota.py::TestTauxDeResolution` |
| /performance lit le ledger par pages (aucun plafond de 1 000 lignes sur la fenêtre de trois mois) | `tests/test_perf_mois_au_match.py::TestLectureParPages` |
| /performance range chaque ligne dans le mois de son MATCH (`mois_de`, repli sur le règlement) — fenêtre, cartes, mois choisi, historique — et dérive « depuis … » du plus ancien mois affiché | `tests/test_perf_mois_au_match.py` |
| Un PUSH compte comme RÉSOLU ; `closed` compte comme score manqué (voir plus haut) | `tests/test_mission2_dashboard_quota.py::test_un_push_compte_comme_resolu`, `tests/test_mission2_dashboard_quota.py::TestTauxDeResolution::test_closed_est_un_score_manque` |
| La formule du taux de résolution n'existe qu'une fois (AST) | `tests/test_mission2_dashboard_quota.py::test_la_formule_nest_pas_recopiee_ailleurs` |
| Le jeton d'admin ne passe QUE par l'en-tête, jamais en query string | `tests/test_api_admin_auth.py::…::test_le_jeton_en_query_string_est_REFUSE` |
| Une query string ne sert pas de repli sur un en-tête erroné | `tests/test_api_admin_auth.py::test_la_query_string_ne_sert_pas_de_repli_sur_en_tete_errone` |
| Le refus par query string est journalisé SANS recopier le jeton | `tests/test_api_admin_auth.py::test_le_jeton_nest_jamais_recopie_dans_le_log` |
| `/api/scan` est limitée par IP, AVANT tout accès à la base | `tests/test_api_admin_auth.py::TestScanLimiteDeDebit` |
| L'IP vient de l'en-tête de la plateforme, jamais de `remote_addr` | `tests/test_api_admin_auth.py::test_deux_IP_ont_des_compteurs_SEPARES` |
| La fenêtre GLISSE — la limite n'est pas un bannissement | `tests/test_api_admin_auth.py::test_la_fenetre_glisse` |
| Le compteur par IP ne grandit pas indéfiniment | `tests/test_api_admin_auth.py::test_le_compteur_ne_grandit_pas_indefiniment` |
| Le dashboard ne demande JAMAIS de clé d'écriture (vérifié sur l'AST) | `tests/test_api_admin_auth.py::TestLeDashboardNaPlusDeCleDEcriture` |
| `/api/scan` passe par `demander_scan()`, jamais par une écriture directe | `tests/test_api_admin_auth.py::TestScanPasseParLaFonctionPostgres` |
| Une panne de la fonction ne fuit ni son nom ni la policy dans la réponse | `tests/test_api_admin_auth.py::test_une_panne_de_la_fonction_ne_fuit_pas_dans_la_reponse` |
| `anon` ne peut plus écrire `meta` (RLS + GRANT retirés) | `sql/migrate_v10_9_scan_request_rpc.sql` §3 |
| Le déploiement Vercel ne porte que les 4 credentials que le dashboard lit | aucun test : constat du 2026-08-27, README §« Le dashboard n'a plus de clé d'écriture » |
| Aucun script du dashboard ne vient d'une URL flottante | `tests/test_dashboard_cdn.py::TestPlusAucuneURLFlottante` |
| La fonction Vercel tourne dans la région de la base (`regions: ["arn1"]`, Supabase `eu-north-1`) : sans la clé, Vercel retombe sur `iad1` et chaque requête SQL traverse l'Atlantique | `tests/test_dashboard_vitesse.py::TestLaFonctionVitPresDeLaBase` |
| Aucune page ni API portant une DONNÉE n'est mise en cache (navigateur ou CDN) ; seuls les fichiers figés (`/static/`, manifest, favicon) et les pages sans donnée (`/system`) passent par le CDN, jamais une erreur | `tests/test_dashboard_vitesse.py::TestPolitiqueDeCache` |
| `/performance` relit le ledger au plus une fois par minute ; une panne ne se mémorise pas | `tests/test_dashboard_vitesse.py::TestLectureDuLedgerMemorisee` |
| Tout script DISTANT porte `integrity` ET `crossorigin` | `tests/test_dashboard_cdn.py::TestToutTiersEstVerifie` |
| L'ordre de chargement des scripts reste correct | `tests/test_dashboard_cdn.py::TestLaPageResteChargeable` |
| Un step de PRÉPARATION ne voit que Supabase (pas `pip install`) | `tests/test_ci_env.py::TestAmorcageSupabaseSeul` |
| Le bloc d'amorçage est DÉRIVÉ du pool, jamais listé | `tests/test_ci_env.py::test_lamorcage_est_DERIVE_du_pool_jamais_liste` |
| Le préflight COMPLET tourne là où les clés sont présentes | `tests/test_ci_env.py::TestLePreflightCompletTourneOuSontLesCles` |
| Seuls `scan` et `settlement` ont des contrôles au-delà des fondations | `tests/test_ci_env.py::test_seuls_scan_et_settlement_ont_des_controles_au_dela_des_fondations` |
| `.claude/settings.json` et `.mcp.json` sont du JSON valide ; scripts de hooks existants et exécutables | `tests/test_claude_config.py::TestLesFichiersDeConfigSontValides`, `tests/test_claude_config.py::TestLesScriptsReferencesExistent` |
| Aucun chemin machine (`/workspaces/`) sous `.claude/` | `tests/test_claude_config.py::TestAucuneMentionMorteNiCheminMachine` |
| Wiz (refait le 2026-12-04) : aucun module du pipeline ne l'importe, il n'écrit que `wiz_avis`, son job vit hors du verrou d'écriture et ne reçoit que Supabase | `tests/test_wiz_run.py::TestPersonneNeDependDeWiz`, `tests/test_wiz_run.py::TestCeQueWizLitEtEcrit`, `tests/test_wiz_run.py::TestLeJob` |
| Wiz ne lit du pari que le coupon (ni edge ni probabilité de référence) | `tests/test_wiz_engine.py::TestIndependance` |
| Forme, bilan, votes : poids 0 ; un modèle ne colore jamais seul ; pas de famille décisive lue → pas de couleur | `tests/test_wiz_engine.py::TestCeQuiPese`, `tests/test_wiz_engine.py::TestLaCouleur` |
| Wiz ne prend aucune requête au règlement (compartiments `wiz_*`, aucune lecture du règlement importée) | `tests/test_wiz_sources.py::TestLesBudgetsSontCeuxDeWiz` |
| `wiz_avis` : RLS, écriture `service_role`, pas de clé étrangère, colonnes = celles que le run écrit | `tests/test_wiz_run.py::TestLaMigration` |
| Dashboard et Wiz : lecture de `wiz_avis` ISOLÉE (table absente = accueil intact, sans pastille), `select` seul, rien dans `/api/signals`, l'affichage n'importe pas le moteur | `tests/test_wiz_dashboard.py::TestLaLectureEstIsolee` |
| Accueil : la couleur et un titre court, jamais les arguments, jamais une couleur fabriquée | `tests/test_wiz_dashboard.py::TestLaPastille` |
| `/wiz` : en tête, sans titre, le COMPTEUR PERMANENT — réussite par couleur sur TOUS les avis depuis le premier (lecture paginée, plafond dit), avec Wilson et point mort (règle 7) ; aucun jugement du pipeline ; paris EXPLIQUÉS en phrases (demande opérateur du 2026-12-04, exception au dashboard sobre) — chaque phrase vient de `core/wiz_view.py`, tout libellé du moteur y a sa traduction, aucun jargon, du meilleur au pire ; « Comment lire » et le titre « Par couleur » masqués à sa demande | `tests/test_wiz_dashboard.py::TestParCouleur`, `tests/test_wiz_dashboard.py::TestLeCompteurPermanent`, `tests/test_wiz_dashboard.py::TestLaPage`, `tests/test_wiz_dashboard.py::TestLaPageExplique`, `tests/test_wiz_dashboard.py::TestLesLignes` |
| Menus haut et bas : quatre entrées, même ordre, sur les six gabarits | `tests/test_wiz_dashboard.py::TestLaPage::test_les_deux_menus_portent_les_quatre_entrees_dans_lordre` |
| Le serveur MCP Supabase est épinglé (pas de `@latest`) et `--read-only` | `tests/test_claude_config.py::TestLeServeurMcpEstEpingle` |
| Règle n°1 mécanique : `toJSON(secrets)` refusé à l'écriture d'un workflow | `tests/test_claude_config.py::TestGuardWorkflows` + `.claude/hooks/guard_workflows.sh` |
| Règle n°3 mécanique : nom de modèle IA refusé hors `tests/`, sans exemption | `tests/test_claude_config.py::TestGuardAiModels` + `.claude/hooks/guard_ai_models.sh` |
| Règle n°11 mécanique : `TAX_RATE`/`SHADOW_SPORTS` exigent une confirmation | `tests/test_claude_config.py::TestGuardOperatorDecisions` + `.claude/hooks/guard_operator_decisions.sh` |
| Règle n°9 mécanique : suppressions Supabase refusées via MCP, écritures confirmées | `tests/test_claude_config.py::TestGuardSupabaseWrites` + `.claude/hooks/guard_supabase_writes.sh` |
| Commandes destructrices refusées même enfouies dans une commande composée | `tests/test_claude_config.py::TestGuardBash` + `.claude/hooks/guard_bash.sh` |
| L'agent `migration-author` ne peut écrire QUE `sql/migrate_v*.sql` | `tests/test_claude_config.py::TestGuardMigrationWrites` + `.claude/hooks/guard_migration_writes.sh` |
| Un `.py` modifié est linté à l'édition ; la suite tourne avant tout arrêt de session | `tests/test_claude_config.py::TestLintOnEdit`, `tests/test_claude_config.py::TestVerifyBeforeStop` |
| Un tampon de dédup Telegram (pari ou alerte) n'est posé qu'APRÈS un envoi accepté (2026-12-13) | `tests/test_telegram_format.py::TestTamponApresEnvoiAccepte`, `tests/test_engine_circuit_breaker.py::test_une_alerte_refusee_par_telegram_ne_pose_pas_son_tampon`, `tests/test_audit_1212_moteur.py::TestAlertesDedoublonnees` |
| L'empreinte d'annonce reste celle des lignes en base : le handicap nul extérieur s'y écrit « -0.0 » même si le libellé dit « 0.0 » | `tests/test_telegram_format.py::TestEmpreinteStableAuZeroNegatif` |
| Une heure de match sans fuseau se lit en UTC partout : le délai avant coup d'envoi n'est jamais « inconnu » pour cette raison | `tests/test_audit_1212_moteur.py::TestHeureSansFuseauLueEnUtc` |
| Les disjoncteurs ne comptent que des paris RECOMMANDÉS (fantômes exclus) | `tests/test_audit_1212_maths.py::TestDisjoncteurSansFantomes` |
| Un nom d'équipe vide n'apparie rien ; deux sigles identiques, si | `tests/test_audit_1212_maths.py::TestNomVideNApparieRien`, `tests/test_audit_1212_maths.py::TestSigleSeulIdentique` |
| Un bloc 1X2 n'est jamais composé de deux books (repli sharp de titan007 hors du bloc 1xbet) | `tests/test_audit_1212_sources.py::test_le_pinnacle_de_titan007_n_entre_pas_dans_le_bloc_1xbet` |
| Seul un refus DÉFINITIF retire une clé du pool OddsAPI, jamais un pool vide écrit | `tests/test_audit_1212_sources.py::test_seul_un_refus_definitif_retire_une_cle`, `tests/test_audit_1212_sources.py::test_prune_n_ecrit_jamais_un_pool_vide` |
| La couche d'apprentissage lit le ledger PAR PAGES (PostgREST tronque à 1 000 lignes sans erreur) | `tests/test_audit_1212_apprentissage.py::TestLectureParPages`, `tests/test_audit_1212_apprentissage.py::TestDatationParLots` |
| Un audit « 0 réglé » n'est rouge que si une source a échoué ou n'a pas répondu | `tests/test_audit_1212_reglement.py::TestLAuditSterileDistingueLesSourcesMuettes` |
| ESPN ne règle que sur une liste blanche de statuts terminés ; prolongation refusée au football | `tests/test_audit_1212_reglement.py::TestESPNStatutsTermines`, `tests/test_apprentissage_derive.py::TestEspnProlongation` |
| Aucun score cherché sans la date du match (MLB par créneau, relance du ledger datée) | `tests/test_audit_1212_reglement.py::TestMLBDateDuMatch`, `tests/test_audit_1212_reglement.py::TestRelanceDatee` |
| Une issue UNKNOWN n'est jamais écrite comme réglée | `tests/test_audit_1212_reglement.py::TestUnknownNestPasEcrit` |
| Chien de garde : un run annulé ne sert pas son créneau | `tests/test_audit_1212_ci.py::TestRunsQuiNeComptentPas` |

L'**invariant des sport-keys** (4 fichiers : `SPORT_KEYS` dans
`core/odds_api.py`, `KELLY_FRACTION` dans `core/constants.py`,
`SPORT_DEFAULTS` dans `core/learning_layer.py`, `SPORT_QUOTA`/`_SPORT_ORDER`
dans `run_engine.py`) est décrit dans le skill `predator-pipeline` ; il est
tenu par `tests/test_new_sports_phase3.py::TestInvariantDesQuatreFichiers`,
son maillon d'affichage par `tests/test_dashboard_sports.py`. Vérifié propre
le 2026-08-22.

---

## 3. Corrections du 2026-08-22 (avec la preuve)

### 3.1 `/api/audit/run` était ouverte à tout Internet — `28afaa4`

`POST /api/audit/run` déclenchait `audit.yml` : 45 min de runner, le
settlement, et la consommation de la réserve IA gardée en négatif exprès.
**Aucune authentification, aucun cooldown, aucune limite de débit**, sur une
URL Vercel publique. Aucune interface du dépôt ne l'appelle — elle n'était
connue que de la table du README. Une boucle `curl` anonyme épuisait le quota.

Le coût est documenté : incident du 10→20 août 2026, dix jours sans signal.

Corrigé par un jeton `DASHBOARD_ADMIN_TOKEN` en **échec fermé**. C'est le
point qui compte : la forme du bug d'origine était « pas de PAT → 503 », donc
« PAT présent → ouvert à tous ». Comparaison par `hmac.compare_digest`, refus
indiscernables.

> ⚠️ **Changement de comportement assumé** : la route ne répond plus tant que
> le jeton n'est pas posé dans les variables d'environnement Vercel.

### 3.2 Deux fournisseurs IA inatteignables + trois listes divergentes — `37f4de0`

Voir §1. En corrigeant, le test neuf a immédiatement trouvé un défaut que la
lecture n'avait pas vu : **`.python-version` annonçait 3.12** contre 3.11
partout ailleurs (interpréteur local 3.11.15, `CLAUDE.md`, `vercel.json`, les
14 workflows). Vercel lit ce fichier pour choisir son runtime : le dashboard
pouvait être servi par un interpréteur sur lequel rien n'est testé.

> ⚠️ **Cette conclusion était FAUSSE, et elle a cassé la production.** Voir
> §3.8. `.python-version` appartient à Vercel : son image de build n'embarque
> pas 3.11. Le 3.12 n'était pas une dérive, c'était la contrainte de la
> plateforme.

`.env.example` — dont tout le propos est « copiez-moi en `.env` » — omettait
10 credentials réellement lus : les 5 variables Betfair (retirées avec la
source le 2026-09-09) et tout le bloc de
`scripts/ops.py`, alors que `CLAUDE.md` présente `ops.py` comme *la* façon de
piloter Supabase et Vercel. La commande documentée était inutilisable après
une copie propre.

### 3.3 Dashboard : nav amputée, version qui ment, tables dupliquées — `ec2cacf`

- **`/ledger` et `/audit` n'étaient atteignables sur mobile par aucun lien** —
  `.nav-pages` est masquée sous 640 px et la barre du bas ne portait que 4
  entrées sur 6. Deux pages entières injoignables au doigt.

  > **Suite, le même jour (`0866820`, décision opérateur)** : les six
  > entrées ont d'abord été alignées sur les deux menus, puis `/ledger` et
  > `/audit` ont été **volontairement masqués des DEUX menus**. Les deux
  > routes restent servies et rendent normalement, mais ne sont plus
  > atteignables par aucun lien, ni mobile ni desktop : il faut saisir
  > l'URL. Ce n'est plus le bug corrigé ci-dessus (une nav amputée par
  > accident, incohérente entre desktop et mobile) mais un choix de produit
  > assumé et uniforme. Consigné ici pour que personne ne le « re-corrige »
  > en croyant retrouver le défaut d'origine — la skill
  > `predator-dashboard-check` porte la même consigne.
  > Les menus ont porté trois entrées (**Accueil · Sys · Perf**) du
  > 2026-08-26, suppression de l'ancien Wiz, au 2026-12-04. **Depuis le
  > 2026-12-04** (Wiz refait sur décision opérateur) : quatre entrées,
  > **Accueil · Sys · Wiz · Perf**, gardées sur les six gabarits et dans
  > les deux menus par `tests/test_wiz_dashboard.py`.
- Six pieds de page, six versions (`v8.5`, `v8.6`, `v8.8`, `v9.4`, `v10.0`,
  `v1.0`) + `« 8.8 »` en dur dans `/api/health`. Désormais `DASHBOARD_VERSION`,
  une seule définition, injectée par un `context_processor`.
- `/api/signals` ne filtrait pas les matchs commencés alors que les trois
  autres consommateurs le faisaient. **Mesuré en base le 2026-08-22 : 37
  signaux actifs, dont 23 déjà commencés — 62 % de lignes non jouables.**
  Règle extraite dans `_is_playable()`, partagée ; `?all=1` pour le
  diagnostic.
- `Cache-Control` : `no-store` gardé sur les **pages** (un signal périmé
  affiché comme actif est un faux pari), 10 min sur `/static` qui était
  re-téléchargé à chaque navigation.

### 3.4 Une cote ronde était lue comme absente — `328c0ec`

`core/oracle.py` exigeait `\d+\.\d+`, point décimal obligatoire. Or un modèle
sérialise très souvent une cote ronde sans décimale (`"draw": 3`,
`"price": 2`). Le motif ne matchait pas, la fonction rendait `(None, None)`,
et **le prix sharp était perdu en silence** sur le chemin du settlement —
pour la seule raison que la cote tombait juste.

### 3.5 MMA/boxe cherchaient des « compositions » — `f0b620c`

Depuis la refonte du périmètre, MMA et boxe sont sur flux OddsAPI réel, donc
émis, donc analysés par Wiz. `_SPORT_QUERY_A` n'avait pas d'entrée pour eux :
requête générique « team news lineup injuries ». Dans un sport de combat,
« composition » et « absences » n'existent pas — ce qui déplace la cote c'est
la pesée ratée, le remplaçant de dernière minute, le changement de catégorie.

### 3.6 README : un produit qui n'existe pas — `README.md`

Vérification poste par poste contre le code. **Sept éléments annoncés
n'existent nulle part dans le dépôt** : console de log « style Matrix »,
courbes Chart.js, intégration QuantStats, export PDF, ticker de news, ratios
Sortino/Calmar, monitoring BetterStack.

Le plus grave était chiffré : le README annonçait **« Kelly 25 % »** avec la
formule `Mise = Bankroll × (Edge / Odds) × 0.25`. C'était faux dans un
rapport de 2 à 3 : le code appliquait alors 0.08–0.15 selon le sport
(`KELLY_FRACTION`, fractions doublées le 2026-09-09 sur décision
opérateur ; valeurs actuelles : la constante, jamais une copie). Sur un
système de mise, un chiffre de documentation faux ne fait pas perdre du
temps : il fait perdre de l'argent.

Également retirés : « Max Drawdown 15 % (hard stop) » et « Stop Loss dynamique
selon volatilité » (aucune constante, aucun code), et le tableau de valeurs
cibles (Win Rate > 65 %, Sharpe > 2.0, Sortino > 2.5, Profit Factor > 2.0)
dont **rien n'était calculé** — `sharpe` n'apparaît que dans un commentaire.

### 3.7 Wiz : le correctif des sources ramenait des faits, le plafond les jetait

> ⚠️ **ANCIEN WIZ, SUPPRIMÉ le 2026-08-26** (décision opérateur) : la page,
> le moteur à IA et `wiz.yml` décrits ici n'existent plus, et les fichiers
> et tests cités ci-dessous ont été supprimés avec eux. Le Wiz ACTUEL,
> refait le 2026-12-04, est un autre code, SANS IA, avec d'autres gardiens
> (§2). Cette section est conservée comme RÉCIT (la leçon sur les sources
> qui « répondent » sans porter de fait reste valable ailleurs), pas comme
> carte d'un code existant.


Trouvé en **mesurant les sources en réseau réel**, pas en lisant le code.

`core/wiz_sources.py::gather()` fusionne Google News et Bing News, déduplique,
puis tronque à `MAX_TOTAL = 12`. Or `FREE_SOURCES` commence par Google News —
qui couvre presque tous les matchs mais dont **tous** les items sont des
titres nus : sa `<description>` RSS recopie le titre, et `_echoes_title()` en
vide donc le contenu. `keep()` empilant dans l'ordre des sources, la
troncature finale **gardait en priorité ce qui ne porte aucun fait**.

Mesuré sur Espanyol–Real Madrid, deux requêtes, avant correction :

| | items rendus | dont porteurs de faits |
|---|---|---|
| avant | 12 | **5 (42 %)** |
| après | 12 | **10 (83 %)** |

Les 7 titres nus occupaient 58 % du prompt pour n'y annoncer que leur propre
titre, et la troncature faisait tomber **tous** les extraits de la seconde
requête. Un modèle à qui l'on sert majoritairement des titres répond
`INDISPONIBLE` — et c'est la bonne réponse de sa part : on ne lui avait rien
donné à lire.

Correction : tri **stable** « les faits d'abord » avant la troncature. Les
titres nus ne sont pas supprimés (un titre « X forfait » informe), ils passent
après. Gardé alors par `TestLesFaitsDabord` (supprimé avec l'ancien Wiz).

> Ceci n'annule pas §5.1 : la cause racine de l'`INDISPONIBLE` en production
> peut être ailleurs (Mistral, quota). Ce défaut-ci est **mesuré et corrigé** ;
> il reste à voir ce que le run de 16:15 UTC produit.

### 3.8 L'erreur de cet audit : « aligner » `.python-version` a cassé le déploiement

À consigner, parce que la leçon vaut plus que l'incident.

Le test neuf `test_une_seule_version_de_python` a signalé que
`.python-version` annonçait **3.12** quand `CLAUDE.md`, `vercel.json`,
l'interpréteur local et les 14 workflows disaient **3.11**. Un fichier contre
cinq : conclusion tirée, « dérive », aligné sur 3.11.

Le déploiement suivant a échoué :

```
Failed to run "uv sync --active --no-dev --link-mode hardlink --locked --no-editable"
error: No interpreter found for Python 3.11 in managed installations or search path
```

`.python-version` est **le seul fichier du dépôt que Vercel lit** pour choisir
son interpréteur, et son image de build n'embarque pas 3.11. Le 3.12 n'était
pas une dérive : c'était la contrainte de la plateforme de déploiement.
Conséquence concrète : la production est restée sur le commit précédent —
donc **sans le correctif de sécurité de `/api/audit/run`** — jusqu'à la
réparation.

**Ce que ça enseigne, au-delà du cas.** Une valeur isolée n'est pas une valeur
fausse. Avant d'aligner un fichier sur la majorité, il faut savoir **qui le
lit**. Ici la majorité (les runners GitHub) et le minoritaire (Vercel) ont
deux lecteurs distincts et deux contraintes distinctes ; les « accorder »
revenait à casser l'un pour faire plaisir à l'autre.

Et surtout : **un test qui encode la mauvaise règle est pire qu'aucun test**.
Il donne l'autorité d'une suite verte à une erreur. Le test a été remplacé par
trois tests qui disent la règle réelle :

- `test_python_version_appartient_a_vercel` — ce fichier reste à 3.12, avec
  le message d'erreur de Vercel cité dans le code ;
- `test_vercel_json_annonce_la_meme_version_que_python_version` — deux
  fichiers de config Vercel qui se contredisent, c'est la prochaine personne
  qui corrige le mauvais des deux ;
- `test_les_workflows_partagent_une_seule_version_de_python` — la règle
  réellement utile : les runners doivent rester d'accord **entre eux**.

État final assumé et testé :

| Lecteur | Version | Fichier |
|---|---|---|
| Runners GitHub + dev local | 3.11 | `.github/actions/setup` — l'UNIQUE `setup-python` du dépôt depuis la refonte du 2026-08-26 ; les 6 workflows passent par elle |
| Build Vercel | 3.12 | `.python-version`, `vercel.json` |

Le code doit rester compatible avec les deux.

### 3.8 bis Le dépôt vit sur DEUX interpréteurs — et un test avait encodé le contraire

**Second récit du MÊME incident que le §3.8**, écrit le même jour, conservé
pour ses détails (message exact de Vercel, tableau des lecteurs).
**Régression introduite par cet audit même, et la leçon la plus utile qu'il
ait produite.**

Le test neuf `test_une_seule_version_de_python` avait trouvé que
`.python-version` annonçait 3.12 contre 3.11 partout ailleurs. L'alignement
paraissait évident — il a été fait dans le mauvais sens. L'image de build
Vercel **n'embarque pas Python 3.11** :

```
Warning: Python version "3.11" detected in .python-version is not installed
         and will be ignored.
Using python version: 3.12
error: No interpreter found for Python 3.11 in managed installations
```

Le déploiement a échoué et la production est restée bloquée sur le commit
précédent — **donc sans le correctif de sécurité de §3.1**. Une correction de
sécurité non déployée ne protège rien.

La règle réelle, désormais écrite dans le test :

| Fichier | Interpréteur | Qui l'impose |
|---|---|---|
| `.python-version`, `vercel.json` | **3.12** | Vercel — son image de build n'a pas 3.11 |
| les workflows (14 alors, 6 depuis le 2026-08-26), le dev local | **3.11** | choix du projet |

Ce n'est pas une incohérence à réparer, c'est une contrainte subie.

> **La leçon** : un test qui encode la mauvaise règle ne se contente pas
> d'être inutile — il donne l'autorité d'une suite verte à une erreur. Ici
> 1012 tests au vert accompagnaient un déploiement cassé, parce qu'aucun
> d'eux ne déployait quoi que ce soit. Après toute modification de
> `vercel.json`, `.python-version`, `requirements.txt` ou `api/index.py` :
> **vérifier le déploiement, pas seulement la suite.**
> ```bash
> python scripts/ops.py vercel deployments | head -3   # READY, pas ERROR
> curl -s https://predator-two.vercel.app/api/health
> ```

### 3.9 Époque zéro : le système commence en août 2026

Décision opérateur du 2026-08-22 : « predator n'était pas au point et avait
des bugs en juillet, on recommence tout en août ». Les lignes de juillet ne
mesurent donc pas le système actuel — les garder dans les agrégats revenait à
juger la version d'aujourd'hui sur les erreurs d'une version corrigée depuis.

**Ce qui a été fait, en deux temps qui se complètent.**

*En base* — `sql/migrate_v10_5_archive_pre_august.sql` a déplacé 206 lignes
vers `ai_learning_ledger_archive` : 194 de juillet, plus 12 de sports retirés
encore présents en août. Sept lignes de `signals` (esports, tabletennis,
toutes `settled`/`closed`) sont parties vers `signals_archive`. Il reste 126
lignes vivantes, août uniquement, quatre sports.

C'est un **déplacement, pas une destruction**, conformément à la politique
déjà écrite dans `sql/archive_retired_sports.sql` : ces lignes (cotes, edge
d'entrée, CLV, issue réelle) sont la seule trace empirique du comportement
passé, et « juillet était buggé » est une hypothèse qu'on peut vouloir
re-vérifier sur pièces. Un backtest futur qui ignorerait des paris réglés
souffrirait d'un biais de survie. Le bloc RESTAURATION du script donne le
chemin inverse. Une sauvegarde JSON des 206 lignes a été prise avant
exécution.

*Dans le code* — `PERF_START_MONTH` (`core/perf_view.py`, défaut `2026-08`)
empêche tout mois antérieur de remonter sur /performance, **même si des
lignes étaient réinsérées**. La condition est portée deux fois — dans
`shown_months()` et dans `filter_rows()` — parce que relever
`PERF_MONTHS_SHOWN` pour inspecter un historique ne doit pas ramener juillet
en douce dans les agrégats : il faut abaisser la borne explicitement.

Sans cette borne, la fenêtre glissante afficherait une carte « juillet
0 gagné / 0 perdu » — un mois vide qui ne dit pas « aucun pari » mais
« période exclue ». Afficher 0/0 pour une période volontairement écartée
trompe davantage que de ne rien afficher.

### 3.10 /performance : moins de littérature, même rigueur

Demande opérateur : « il y a trop de littérature et d'informations, mets
juste les infos essentielles ». Quatre sections ont quitté la page — seuils
d'edge appris, dernier cycle d'apprentissage, calibration de Brier par
tranche de confiance, découpage par mois. Ce sont des rouages internes, pas
des résultats ; ils restent mesurés et lisibles ailleurs (table
`brier_scores`, `meta.threshold_<sport>`, `scripts/weekly_report.py`).

**Ce qui n'a PAS été simplifié, et pourquoi.** Le code portait une règle
explicite : *ne jamais afficher un taux de réussite sans son intervalle de
Wilson et le seuil de rentabilité après taxe* — parce que « 3 gagnés sur 4 »
fait 75 % et ne prouve rien. Supprimer cette garde aurait été une régression
de sûreté sur un système de mise, pas une simplification.

Elle est donc **traduite au lieu d'être retirée**. Là où la page affichait
« IC 95% [41.2 – 66.8%] · seuil rentable net taxe 57.0% ✗ pas confirmé »,
elle affiche maintenant :

> **À confirmer** — il faut 57 % de réussite pour être rentable, et 85 paris
> ne suffisent pas encore à le prouver.

Même calcul, même prudence, une phrase que l'on lit sans dictionnaire. Le
tableau par sport suit la même logique : les colonnes « IC 95% » et « seuil
rentable » disparaissent, la colonne **Verdict** qu'elles alimentaient reste.

La table d'emojis codée en dur dans le template (deux copies, divergentes de
`api/index.py`) est remplacée par l'injection — même correctif que sur
`index.html`, même raison (§1). 386 → 286 lignes, 13 règles CSS mortes
retirées, quatre appels Supabase de moins par chargement.

### 3.11 Périmètre sports : Predator ne parie jamais au-dessus de 2,20 — par construction

À la question « quels sports à plus grosses cotes ? », la mesure a répondu avant l'opinion.
Sur 254 paris décisifs (ledger + archive), **un seul** au-dessus de 2,20, perdu. Ce n'est pas
l'échantillon : `SHARP_PROB_BY_MARKET` (`core/paim_engine.py:36-41`) n'accepte que les
sélections à ≥ 50–55 % de probabilité sharp (cote juste ≤ 2,0), le football ne produit que
l'AH 0.0 du favori (`core/math_engine.py:200-219`), et le plafond de cote appris
`_ODDS_CEILINGS` est dormant (commit `1af5ff2`). Et la seule tranche rentable est la plus
courte : **< 1,50 → 81 % de réussite, +2,2 u ; 1,50–2,20 → 44–48 %, −33 u.**

Conséquence écrite noir sur blanc parce que la question reviendra : **un sport « à grosses
cotes » ne changerait pas les cotes pariées** — le moteur y chercherait encore le favori, et le
biais favori-outsider joue contre un bot d'edge-contre-le-sharp. Décision opérateur : doctrine
inchangée ; on ajoute pour le volume. Les sports choisis sont ceux où le favori court est la
norme : **NCAAF** (sport-type dédié `college_football`) et **tennis Grand Chelem / Masters**
(clés OddsAPI dynamiques, infra déjà complète). Détail, coûts, non-retenus :
`reports/refonte_scope_2026-08.md`, dernière section « 9. Phase 3 (2026-08-22,
soir) — NCAAF et tennis Grand Chelem ».

Deux contraintes écrites le 2026-08-22 pour le prochain ajout : le **settlement
était alors une recherche web pour tous les sports** (aucune API de scores — un
sport aux scores introuvables laissait ses signaux `active` pour toujours), et le
**catalogue OddsAPI** est sondable gratuitement (`/sports`, 175 clés le
2026-08-22 : ni darts, ni snooker, ni golf en match, ni volley).

> **Depuis le 2026-09-02** le règlement est déterministe
> (`core/score_sources.py`, sans IA ni recherche web). La contrainte qui
> remplace la première : un sport n'entre que s'il est réglable
> (`score_sources.sports_reglables()`), gardien
> `tests/test_ordre_de_depense.py::TestOnNePaieQueCeQuonSaitRegler`.

---

## 3bis. Règle d'entrée d'une source (2026-09-05)

Quinze sources de cotes, de scores ou d'IA ont été retirées entre le 22 août
et le 5 septembre 2026 (api-sports, LineFeed, odds500, 7M, Groq, Tavily,
Wiz…). Chacune est entrée en une heure et sortie après un incident, parce que
l'ajout ne coûtait rien et que le retrait exigeait une mesure. La règle
inverse ce rapport : **une source n'entre qu'avec, dans le commit d'entrée**,

1. un **budget journalier chiffré**, tenu par `core/daily_quota` ou un
   équivalent lisible dans le log (« N/M req aujourd'hui ») ;
2. un **critère de retrait daté** : la mesure qui la fera sortir (« 0 signal
   sur 30 jours », « < 20 % des matchs avec prix sharp »), écrit dans la
   docstring du module ;
3. un **test gardien** qui échoue si la source disparaît du registre sans que
   le critère ait été relevé — et la ligne d'`INCIDENTS.md` le jour du retrait.

Une source qui ne peut pas énoncer son critère de retrait n'a pas de raison
d'entrer. Voir CLAUDE.md, règle 13.

**Entrée du 2026-12-04 — Bzzoiro Sports Data (BSD), pour Wiz seulement.**
Pronostics football d'un modèle tiers (1X2, buts attendus), gratuit sur
inscription, licence 4.0 qui autorise l'usage et les analyses dérivées,
aucune garantie de disponibilité. Elle n'alimente NI le prix NI l'émission :
elle donne un argument à la couleur de Wiz, qui pèse 1 et ne décide jamais
seul. Budget : compartiment `wiz_bsd`, 100 requêtes/jour (une page par jour
de match et par run, deux un samedi chargé ; BSD en autorise 7 500), clé `BSD_API_KEY` dans `app_secrets`, jamais dans la CI.
Critère de retrait, revue le 2027-03-01 avec Wiz : z ≤ 0 contre l'annoncé
sur les paris réglés où son argument a pesé, moins de 30 % des paris de
football étudiés couverts, ou runners qui ne la joignent pas. Gardien :
`tests/test_wiz_sources.py::TestBSD`. Les trois autres lectures de Wiz
(ESPN, 365scores, LiveScore) ne sont pas des sources nouvelles : mêmes sites
que le règlement, compartiments `wiz_espn`, `wiz_s365`, `wiz_livescore`.

## 4. Vérifié sain (ne pas re-diagnostiquer)

Mesuré le 2026-08-22, avec la méthode. **Constat DATÉ, non tenu à jour** :
les comptes ci-dessous (sports, routes, entrées de nav, workflows, version)
sont ceux de ce jour-là. Aujourd'hui : routes = les `@app.route`
d'`api/index.py` (gardé contre le README par `tests/test_documentation.py`),
workflows = `.github/workflows/`, version = `DASHBOARD_VERSION`.

- **Invariant des sport-keys** — les 4 fichiers couvrent les 10 sports actifs,
  0 manquant.
- **Routes ↔ liens ↔ assets** — les 13 routes Flask répondent ; tous les
  `href`/`src` locaux des 6 pages résolvent en 200 ; aucun résidu Jinja ni
  trace d'exception dans le HTML rendu. Les 6 pages portent 6 entrées de nav
  avec le bon état actif.
- **Garde des sports retirés** — dernière émission `esports` le 2026-08-05 et
  `tabletennis` le 2026-08-02, toutes deux **antérieures** au retrait du
  2026-08-22. La garde de `_emit` tient.
- **Les 6 fournisseurs IA non câblés** portent tous un `terms_flag`
  (`payment_required`, `non_commercial`, `evaluation`, `quota_zero`) — ils
  sont exclus de `PRODUCTION_SAFE` **exprès**, ce n'est pas un oubli.
- **Les `terms_flag` du registre sont confirmés PAR L'INFÉRENCE RÉELLE**
  (`python scripts/ops.py ai`, 2026-08-22) — pas par lecture de catalogue,
  qui ne prouve rien. Chaque fournisseur marqué échoue bien comme annoncé :

  | Fournisseur | `terms_flag` | Réponse réelle |
  |---|---|---|
  | cerebras, chutes, sambanova | `payment_required` | **HTTP 402** |
  | scaleway | `quota_zero` | **HTTP 429** INSUFFICIENT QUOTA |
  | cohere, upstage | `non_commercial` / `evaluation` | OK — mais exclus de la production **exprès** |
  | gemini, cloudflare, openrouter, ollama_cloud | *(aucun)* | **OK** |

  Le registre dit donc la vérité sur le terrain. Seule nouveauté :
  `ZHIPU_API_KEY` rend **401 « token expired or incorrect »** — la clé est
  périmée. Impact nul (Zhipu est `non_commercial`, donc hors production), à
  renouveler ou à retirer du `.env` au choix de l'opérateur.
  **Tranché le 2026-09-03** (décision opérateur, ré-mesuré par `ops.py ai`) :
  cerebras, chutes, sambanova, scaleway, cloudflare (401 désormais) et zhipu
  sont RETIRÉS du registre — 11 fournisseurs, 8 sans clause restrictive.
  Puis siliconflow et upstage le même jour, avec la lane TRANSLATE_CJK
  (odds500/7M retirées) — 9 fournisseurs, 7 sans clause restrictive.
  Voir INCIDENTS.md « Six fournisseurs IA morts retirés du registre ».
- **`team_aliases`** existe en base (12 lignes) : la migration `v10_3` est
  bien appliquée, contrairement à ce que `CLAUDE.md` laissait entendre.
  (Table CONSERVÉE, module `core/team_aliases.py` retiré le 2026-09-03 avec
  odds500/7M — jamais de suppression sèche.)
- **Aucun TODO/FIXME/HACK** dans le code de production.
- **14 workflows, YAML valide**, tous bornés en durée, tous en Python 3.11
  (Vercel, lui, construit en 3.12 — divergence VOULUE, voir §3.8).
- Les 2 fichiers orphelins de la Phase 1 (`api/static/logo.jpg`,
  `.vercel-build-trigger`) ont bien été supprimés.
- **Vérifié sur la PRODUCTION** (`predator-two.vercel.app`, commit `3934fd5`)
  et non seulement en local : les 6 pages rendent en 200, `/api/health`
  annonce la version unique `10.4` et `db_configured: true`,
  `POST /api/audit/run` sans jeton renvoie bien **401**, et `/api/signals`
  rend **14** signaux jouables contre **37** en `?all=1` — le filtre mesuré
  en base (37 actifs, 23 déjà commencés) se retrouve exactement à l'écran.

---

## 5. Ouvert / non vérifié

Honnêteté du document : ce qui suit n'est **pas** réglé.

### 5.1 Wiz : 100 % d'INDISPONIBLE — troisième cause trouvée, la localisation ne tirait jamais

> ⚠️ **ANCIEN WIZ, SUPPRIMÉ le 2026-08-26** (décision opérateur) : la page,
> le moteur à IA et `wiz.yml` décrits ici n'existent plus, et les fichiers
> et tests cités ci-dessous ont été supprimés avec eux. Le Wiz ACTUEL,
> refait le 2026-12-04, est un autre code, SANS IA, avec d'autres gardiens
> (§2). Cette section est conservée comme RÉCIT (la leçon sur les sources
> qui « répondent » sans porter de fait reste valable ailleurs), pas comme
> carte d'un code existant.


**Chronologie des trois causes, toutes mesurées le 2026-08-22.**

1. Matin — les sources ne portaient pas de faits (titres nus de Google News, plafond qui
   jetait les extraits de Bing). Corrigé (`9bd8a6b`).
2. Après-midi — la requête sélectionnait les pages de preview (« team news lineup » est
   leur titre SEO), en ET implicite, en anglais partout. Refondue en groupes OR dans la
   langue de la presse locale, avec la locale du flux (`cb4f44f`). Mesuré en local :
   3 % → 23 % de sources porteuses de faits.
3. Soir — **run 18:46 sur `e6ff5ad` : 13 INDISPONIBLE, 0 verdict, mais 6,2 sources en
   moyenne contre 4,8.** R4 n'est pas en cause (le modèle rend lui-même `arguments: []`,
   aucun rejet loggé). En rejouant la chaîne exacte de prod en local : **`signals.league`
   vaut « Serie A » nu, « Liga Profesional Argentina », « Major League Soccer » — sans le
   préfixe pays que `press_lang` lisait.** La localisation, juste sur le papier, n'avait
   JAMAIS tiré en production pour le Brésil et l'Argentine : Cruzeiro–Flamengo partait en
   requête anglaise (2 items de fait) au lieu de portugaise (7). Le libellé de ligue vient
   de QUATRE sources avec quatre conventions — OddsAPI met le pays en suffixe ou dans le nom,
   Matchbook/api-sports donnent des noms nus ou abrégés, seules les sources gratuites
   préfixent. `press_lang` accepte désormais les quatre, testé sur les 54 libellés réels
   de la base (`TestLangueDeLaPresse`, supprimé avec l'ancien Wiz).

**Ce que le rejeu local a aussi montré**, à garder en tête si le prochain run reste à
100 % : via le routeur IA (pas de clé Mistral en local), un modèle a bien produit un verdict
(VETO, 1 red flag) à partir des mêmes sources — mais en **confondant** le match de
Libertadores déjà joué avec celui de Serie A à venir. Et un modèle à raisonnement a rendu sa
chaîne de pensée au lieu du JSON (non parsable). Donc, si la collecte localisée ne suffit
pas : (a) le prompt ancré devrait rappeler la DATE du match et exiger d'écarter les articles
sur un autre match des mêmes équipes ; (b) `mistral-small-latest` est peut-être trop prudent
pour extraire un fait d'un titre — à comparer avec un modèle plus grand sur le même bloc.

→ La requête de contrôle prévue alors portait sur la table `wiz_analysis` de
l'ancien Wiz, supprimée par `sql/migrate_v10_6_drop_wiz.sql` : elle n'a plus
d'objet (le Wiz actuel écrit `wiz_avis` ; sa lecture : `python scripts/ops.py wiz`).

Indépendant : Tavily `HTTP 432` (quota de plan) et connecteur `web_search` Mistral épuisé —
pas la cause, mais Wiz est privé de ses deux replis.


### 5.2 Deux clés production-safe non obtenues — CLOS (sans objet)

Constat du 2026-08-22 : `OVH_AI_API_KEY` et `SILICONFLOW_API_KEY` étaient
câblées dans les workflows d'alors sans secret posé. Sans objet aujourd'hui :
aucune clé IA n'est plus transmise à un workflow (`scripts/ci_env.py`,
gardien `tests/test_ia_retiree.py::test_aucun_pool_ne_transmet_de_cle_ia`), et
SiliconFlow est hors du registre depuis le 2026-09-03.

### 5.3 ✅ `DASHBOARD_ADMIN_TOKEN` — posé sur Vercel le 2026-08-22 (19:15 UTC)

Fait : jeton généré (`secrets.token_urlsafe(32)`), posé en variable
d'environnement **production** sur Vercel, redéploiement effectué, copie dans
le `.env` local (gitignoré) pour l'opérateur. Vérifié en prod sur l'alias
public : `POST /api/audit/run` sans jeton → **401**, mauvais jeton → **401**,
`GET` → **405**. Le bon jeton n'a volontairement pas été testé en production :
il déclencherait un vrai `audit.yml` de 45 minutes.

Usage : `curl -X POST https://predator-two.vercel.app/api/audit/run -H "X-Predator-Token: $DASHBOARD_ADMIN_TOKEN"`

### 5.4 Non traité délibérément

- **Découpage des gros fichiers** (`run_engine.py`, `core/learning_layer.py`,
  `api/index.py`) — couverts par les tests et stables. Découper un moteur qui gagne de l'argent pour un
  critère de taille : risque > gain.
- **`base.html` Jinja** pour les 6 templates — la duplication du `<head>` et
  de la nav est réelle, mais chaque page a des variations de style voulues.
  À faire seulement si on retouche le dashboard pour une autre raison. La nav
  du bas, elle, est désormais identique partout (vérifiée par smoke test).
- **Entrées mortes de `.env.example`** (`NEWS_API_KEY`, `PERPLEXITY_API_KEY`,
  `BETTERSTACK_*`, `PREDATOR_SECRET`…) — conservées **exprès**, chacune avec
  une mention `⚠️ UNUSED` datée. Elles servent de pierre tombale : sans
  elles, quelqu'un les réintroduit de bonne foi.
- **Closing line des totals/spreads Tier 2 : limite STRUCTURELLE** (mesuré
  2026-09-02, 0/14 tarifés sur 7 jours). Un signal d'une ligue hors
  `SPORT_KEYS` n'existe pas dans le payload OddsAPI (`capture_from_scan`)
  et la voie exchange est h2h-only par contrat (il faut la MÊME ligne que
  le pari — `_line_market_close`). Aucune voie de capture n'existe : à
  accepter, pas à « réparer » — sauf à payer une source qui cote ces
  lignes. Le compteur `count_missed_closing_lines` documente désormais
  ses vraies causes (stock, pas flux).

---

## 6. Comment refaire cet audit

```bash
python -m pytest tests/ -q                      # doit rester à 0 échec
python -m pyflakes $(git ls-files '*.py')       # doit rester vide
python scripts/ops.py doctor                    # credentials
python scripts/ops.py status                    # santé pipeline en un écran
python scripts/ops.py sources                   # chaque source de cotes
python scripts/ops.py revues                    # dates de contrôle écrites dans le code
python scripts/ops.py watchdog                  # le chien de garde Cloudflare tient-il l'horloge ?
python scripts/ops.py marche                    # lecture du marché par ligue (consultative)
```

Le dashboard ne se vérifie **que** par rendu réel — la suite de tests ne rend
aucun template et n'appelle aucune route Flask. Utiliser la skill
`predator-dashboard-check`.
