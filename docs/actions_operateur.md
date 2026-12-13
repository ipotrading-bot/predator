# Actions opérateur — ce que le code ne peut pas faire à ta place

> Journal de gestes DATÉS : chaque section dit l'état du jour qu'elle nomme.
> Les sections marquées RETIRÉ ou CLOS sont conservées comme historique.

> **État au 2026-09-09 (soir), non tenu à jour depuis.** Le proxy Webshare répondait
> « 402 Payment Required » depuis ~15:10 UTC (quota du plan gratuit épuisé),
> ce qui faisait passer les sources de scores pour muettes et écartait 36 à
> 45 matchs par scan. Réglé sans compte à renouveler : le secret
> `FREE_SOURCES_PROXY` a été SUPPRIMÉ (il ne portait plus qu'une URL morte)
> et les sources sortent en direct — c'est déjà ce que fait le job d'audit,
> qui n'a jamais porté ce secret et règle normalement. `core/net.py` garde
> toute la plomberie : reposer un proxy le jour où une source en a besoin
> tient en une commande (§1), par source (`{SOURCE}_PROXY`) ou globalement.
>
> Fait aussi : second book Bet365 posé (§2), Smart Placement essayé et jugé
> insuffisant (§3). Sources RETIRÉES, à ne pas réintroduire : odds500 et 7M
> (mur anti-bot, 2026-09-03), api-sports (comptes gratuits suspendus,
> 2026-09-03), Betfair (2026-09-09, §2ter).

Les gestes décrits ici touchent des comptes EXTERNES (proxy, odds-api.io,
Cloudflare, GitHub). Aucun agent ni workflow ne les fait : ils modifient tes
comptes, pas ce dépôt.
Chacun est réversible et documenté ici avec sa commande exacte, ce qu'on
attend en retour, et comment vérifier que ça a marché.

Tous se lancent depuis la racine du dépôt, avec le `.env` en place.

---

## 1. odds500 — poser le proxy ✅ FAIT le 2026-08-27 — ⛔ SOURCE RETIRÉE le 2026-09-03

> odds.500.com sert un mur anti-bot Tencent EdgeOne en HTTP 200 depuis le
> 2026-09-01 (INCIDENTS.md) ; retirée avec 7M et `core/team_aliases.py`,
> décision opérateur. Cette section reste la marche à suivre pour poser un
> proxy sur une AUTRE source filtrée par IP : `{SOURCE}_PROXY`, ex.
> `ESPN_PROXY`, résolu par `core/net.py`.

### Le constat d'origine

Vérifié le 2026-08-27 : **aucun proxy n'était posé nulle part.** Ni dans
`app_secrets`, ni dans les secrets GitHub Actions, ni dans `.env`. Le bloc
`env:` des workflows porte bien `FREE_SOURCES_PROXY` et `ODDS500_PROXY` —
**vides**. La plomberie est complète depuis le 2026-08-26 ; il ne manque que
la valeur.

Un proxy souscrit chez un fournisseur n'entre pas tout seul dans le pipeline.

### Ce qui a été corrigé côté code

Le relais Cloudflare qui coexistait avec le proxy est **RETIRÉ le
2026-09-10** (INCIDENTS.md, « Le relais resté posé a détourné ESPN ») : un
seul mécanisme, le proxy, et `core/net.py` est inerte sans lui.

### La commande

Le proxy doit avoir une **sortie hors des États-Unis** — de préférence en
Europe. C'est tout l'objet de l'opération : les IP US sont refusées par
500.com.

```bash
# Format attendu : http://utilisateur:motdepasse@hote:port
gh secret set FREE_SOURCES_PROXY --body 'http://user:pass@hote-eu:8080'
```

`FREE_SOURCES_PROXY` couvre **toutes** les sources gratuites ; c'est le seul
proxy que `scripts/ci_env.py` transmet aux jobs (`RELAYS`). Pour n'en cibler
qu'une, poser la variable par source dans `app_secrets` — un secret GitHub
de ce nom n'atteindrait aucun job :

```bash
python scripts/ops.py supabase secrets set ESPN_PROXY 'http://user:pass@hote-eu:8080'
```

`core/net.py` lit `<SOURCE>_PROXY` dans `app_secrets` d'abord, puis dans
l'environnement.

(`ODDS500_PROXY`/`SEVENM_PROXY` ne sont plus transmis par `scripts/ci_env.py`
depuis le 2026-09-03 ; les secrets GitHub homonymes, s'ils existent encore,
sont inertes et peuvent être supprimés.)

### Vérifier — la seule preuve qui compte

Un secret posé ne prouve rien. Ce qui tranche est un run **depuis un runner
GitHub**, parce que c'est là que l'IP est refusée. Un test depuis ce
Codespace ne prouve rien : ici, ça marche déjà sans proxy.

```bash
gh workflow run scan.yml -f mode=standard
gh run list --workflow=scan.yml --limit 1        # récupérer l'id
gh run view <id> --log | grep -i <source>        # ex. espn
```

| ce que tu lis | ce que ça veut dire |
|---|---|
| des lignes de la source avec des matchs (N > 0) | ✅ débloqué |
| `403` | le proxy est emprunté mais la source refuse AUSSI son IP → il faut une autre sortie |
| `Connection refused` / timeout | le proxy lui-même ne répond pas |

(Exemple d'origine, odds500, retiré : la source démarrait en mode ombre et
rendait `[]` tant qu'elle n'avait pas 100 matchs appariés à ≤ 2 points de
divergence.)

---

## 2. odds-api.io — le second slot bookmaker ✅ FAIT le 2026-08-27 · ✅ DE NOUVEAU ACTIF depuis le 2026-09-08

> **2026-09-08 — décision opérateur : Bet365 second book d'exécution**
> (`core.constants.EXECUTION_BOOKS = ("1xbet", "bet365")`). Le slot Bet365
> est interrogé à nouveau, à la condition posée par l'incident du 07/09 :
> le book d'origine est stocké par ligne (`signals.soft_book`,
> `sql/migrate_v10_13_soft_book.sql`) et affiché sur la fiche et dans
> Telegram. Le line shopping se fait à ligne égale ; sur le 1X2 le bloc
> retenu appartient à un seul book. Ajouter un 3e book = une entrée dans
> `EXECUTION_BOOKS` **et** une source qui le sert (odds-api.io n'a que
> 2 slots ; titan007 couvre `SOFT_BOOKS`) — instruction explicite, règle 11.

> **2026-09-07 — décision opérateur : 1xbet uniquement.** Le moteur ne prend
> plus que le prix du book d'exécution (`core.constants.EXECUTION_BOOK`) et ne
> demande plus que lui à odds-api.io (`usable_bookmakers`). Le slot Bet365 est
> toujours posé mais n'est plus interrogé : le line shopping Bet365 + 1xbet
> avait produit « Al-Adalah +0.5 @ 1.85 » alors que 1xbet ne cotait que +0.25
> et +0.75 (INCIDENTS.md, section sources). Le second slot ne servirait qu'à
> un book sharp, que le plan gratuit refuse. Rien à faire côté compte ; le
> reste de cette section est conservé comme historique.


### Le constat

Le plan autorise **deux** bookmakers ; un seul est posé.

```
Slots posés (1/2) : 1xbet
odds-api.io[soccer]: 8 matchs (0 avec prix sharp) / 60 à venir
```

Huit matchs cotés sur soixante. Le moteur ne peut pas calculer d'edge sur un
match dont il n'a qu'un côté : c'est le goulot du côté soft.

### La commande

```bash
python scripts/odds_api_io_books.py set Bet365 --oui
```

Mesuré le 2026-08-27 sur les 10 prochains matchs : **Bet365 1/10**, et zéro
pour Betano, 888Sport, Marathonbet, Betsson, Betcris, Bodog, Sportingbet BR.
Le slate d'odds-api.io est fait de rencontres que presque aucun book
récréatif ne price — Bet365 est le meilleur candidat mesuré, et le seul à
lignes vraiment indépendantes de 1xbet.

⛔ Ne pas prendre MelBet, 1xBit ou Betwinner : même famille que 1xbet, mêmes
lignes, un slot payé pour recopier le premier. Le script les refuse.

⛔ Aucun book sharp n'est atteignable : `Betfair Exchange` rend
`403 — sharp or exchange book […] only available on our paid plans`.
Reconfirmé en direct le 2026-08-27.

### Refaire la mesure sur un échantillon plus large

Le relevé ci-dessus porte sur 10 matchs (limite de `/odds/multi`) pris à une
heure creuse. Pour trancher sur une base plus solide, en début de journée
quand le budget est intact :

```bash
python scripts/odds_api_io_books.py list                        # les 276 books du plan
python scripts/odds_api_io_books.py suggest Bet365 Betway 10BET # 1 requête par candidat
```

`--marge` entame sciemment la marge de sûreté du budget journalier si besoin.

### Vérifier

```bash
python scripts/odds_api_io_books.py list       # doit afficher « Slots posés (2/2) »
```

Puis, au prochain scan, la ligne `odds-api.io[soccer]: … | books=1xbet,Bet365`
et un nombre de matchs cotés en hausse. Aucun déploiement n'est nécessaire :
`selected_bookmakers()` relit le compte à chaque run.

Réversible : `python scripts/odds_api_io_books.py clear`.

---

## 2bis. odds-api.io — un pool de comptes ⏳ CÔTÉ CODE PRÊT le 2026-08-28 · ⛔ BLOQUÉ CÔTÉ FOURNISSEUR le 2026-09-08

> **2026-09-08 17:38 UTC, constaté par l'opérateur sur odds-api.io/pricing :**
> « New free API keys are paused indefinitely. » Aucun second compte gratuit
> n'est possible ; la clé gratuite actuelle est donc IRREMPLAÇABLE (plafond
> 400/500 à respecter d'autant plus). Le plan gratuit reste « 2 recreational
> bookmakers · 500/jour » ; les books sharp et exchange exigent un plan payant.
> Tarifs relevés le même jour : Solo £49/mois (2 books, 5 000 req/h),
> Starter £99 (5 books), Growth £179 (10 books), Pro £229 (15 books).
> Passer au payant = décision opérateur (règle 13 : budget chiffré, critère
> de retrait daté, test gardien dans le même commit). Le code du pool
> (`core/odds_api_io.candidate_keys`) reste valable pour une clé payante
> posée dans `ODDS_API_IO_KEYS`. Le reste de cette section est conservé comme
> procédure, elle ne s'applique qu'à une clé obtenue.

### Le constat

Le plan gratuit se compte PAR COMPTE : 500 requêtes/jour et 2 bookmakers.
Avec un seul compte, à 13:00 UTC le 2026-08-28 le compteur était à 221/400,
tout dépensé pour le football ; tennis, basketball, MMA, baseball et hockey
sortaient en « rythme de dépense » à chaque tick. Le code accepte désormais
plusieurs comptes (`core/odds_api_io.candidate_keys`) : budget tenu par
compte, rythme de dépense sur le total, compte refusé (401/403/429) écarté
pour le run et requête rejouée sur le suivant.

⚠️ C'est un geste de COMPTE EXTERNE, et il n'est pas neutre : plusieurs
comptes gratuits chez un même fournisseur peuvent contrevenir à ses
conditions. api-sports a SUSPENDU le compte pour dépassement le 2026-08-20
— un compte suspendu l'est pour de bon. Le budget reste à 400 sur 500 par
compte, la marge ne se mange pas.

### La commande

1. Créer le ou les comptes supplémentaires sur odds-api.io, récupérer
   chaque clé.
2. Les poser dans `app_secrets` (lues avant l'environnement, sans
   redéploiement) :

   ```bash
   python scripts/ops.py supabase secrets set ODDS_API_IO_KEYS "<clé2>,<clé3>"
   ```

   `ODDS_API_IO_KEY` reste le compte n° 1.
3. Poser les 2 books de CHAQUE nouveau compte — une réponse est toujours
   servie par UN compte, donc chaque compte doit se suffire :

   ```bash
   python scripts/odds_api_io_books.py suggest --compte 2
   python scripts/odds_api_io_books.py set <book> --compte 2
   ```

### Vérifier

```bash
python scripts/ops.py sources        # odds-api.io : « N compte(s) · #1: books=… · #2: books=… »
```

Puis, au prochain scan, `odds-api.io[soccer]: … | comptes=2/2 | n/800 req`,
et les sports du matin qui sortaient en « rythme de dépense » repartent.
Un compte sans bookmaker se voit à la sonde ET au scan (« compte #N :
aucun bookmaker sélectionné — écarté »).

---

## 2ter. Betfair — RETIRÉ ⛔ le 2026-09-09 (décision opérateur, règle 13)

Chronologie : 0 marché chargé depuis le 2026-07-09 (géo-blocage des runners,
puis certificat jamais associé), proxy Londres le 2026-09-08, ban du compte
le soir même, suspension par clé meta, nouveau compte le 2026-09-09 sans clé
d'application possible (`APP_KEY_CREATION_FAILED`) — « laisse tomber, oublie,
abandonne ». Retrait complet le jour même : `fetch_betfair_prices` et ses
appels (run_engine, audit_engine), les cinq secrets `BETFAIR_*` du pool
`scripts/ci_env.py` (workflows régénérés par `--write`) et de GitHub, les
tests `test_betfair_*`. Les clés `meta.betfair_suspendu` et
`meta.betfair_login_backoff_until` ne sont plus lues par personne ; elles
peuvent rester ou être vidées, sans effet.

Ne PAS réintroduire Betfair : le proxy fait sortir le compte d'un territoire
autorisé (interdit par Betfair), et Matchbook (depuis juillet) puis Smarkets
(depuis le 2026-09-08) tiennent le Tier 1.5 et la closing line.

## 3. Cloudflare — Smart Placement ⚠️ ESSAYÉ, INSUFFISANT — RETIRÉ le 2026-09-10

Le relais Cloudflare (`predator-relay`) et son Smart Placement sont retirés
du code, des pools de `scripts/ci_env.py` et du dépôt (INCIDENTS.md, « Le
relais resté posé a détourné ESPN »). Reste un geste de compte : supprimer
le Worker `predator-relay` sur Cloudflare et les secrets GitHub
`FREE_SOURCES_RELAY` / `FREE_SOURCES_RELAY_TOKEN` (`gh secret delete`, ou
`python scripts/ops.py secrets-prune --run`). Inertes depuis le retrait,
ils ne sont plus transmis à aucun job.

---

## 4. Groq/Tavily — nettoyer les secrets GitHub ⏳ CÔTÉ CODE FAIT le 2026-09-02

Groq et Tavily sont SUPPRIMÉS du pipeline (décision opérateur du 2026-09-02,
récit dans INCIDENTS.md § « Groq et Tavily SUPPRIMÉS »). Plus aucun workflow
ne transmet ces clés (gardien :
`tests/test_ci_env.py::test_aucun_pool_ne_transmet_groq_ou_tavily`), mais les
SECRETS GitHub, eux, existent encore — inertes, et un secret inerte finit
toujours par être rebranché par erreur.

### Le geste

```bash
for s in GROQ_API_KEY GROQ_API_KEY_2 GROQ_API_KEY_3 GROQ_API_KEY_4 \
         GROQ_API_KEY_5 TAVILY_API_KEY; do
  gh secret delete "$s" 2>/dev/null && echo "supprimé : $s"
done
```

Optionnel : fermer les comptes Groq (5 organisations) et Tavily eux-mêmes —
plus rien ici ne les consomme.

### Optionnel — TheSportsDB Patreon

La source de scores TheSportsDB tourne sur la clé publique gratuite (« 123 »).
Un compte Patreon (thesportsdb.com, quelques $/mois) lève les limites et
débloque `eventsday` complet ; poser alors la clé :

```bash
gh secret set THESPORTSDB_API_KEY   # et/ou app_secrets via ops.py
```

### Vérifier

Le premier `audit.yml` après le déploiement doit régler les signaux en
attente sans une seule ligne « compound-mini » ni « Tavily » dans son log —
chercher à la place les lignes `SETTLE` des sources de scores structurées
(api-sports, citée ici le 2026-09-02, a été retirée le lendemain). ⚠️ Si le log montre des erreurs réseau sur
statsapi.mlb.com/thesportsdb.com depuis les runners (leçon ESPN : filtrage
par IP possible), router par `FREE_SOURCES_PROXY` — la plomberie de
`core/net.py` existe déjà.

---

## 5. api-sports — nouveau compte ✅ FAIT le 2026-09-02

Le compte suspendu le 2026-08-20 l'était pour de bon (voir §2bis) et sa
suspension affamait le settlement : audit en échec 8 runs sur 12 depuis le
30/08, `settlement_starved_at` frais, apprentissage gelé faute de lignes
réglées. L'opérateur a créé un nouveau compte gratuit
(dashboard.api-football.com) et fourni la clé en session ; posée dans
`app_secrets` :

    python scripts/ops.py supabase secrets set API_SPORTS_KEY <clé>

Vérifié dans la foulée par `ops.py sources` : les 4 sports répondent OK,
plan Free 0/100. `core/secret_store.py` lisant Supabase avant
l'environnement, aucun redéploiement ni secret GitHub n'a été nécessaire.
La preuve finale est l'audit suivant : des lignes `SETTLE api-sports` au
log et plus de `RUN STÉRILE`.

⚠️ **2026-09-03 : ce second compte a été SUSPENDU en moins de 24 h**, à
moins de 100 requêtes par API et par jour — donc pas pour le quota, pour la
règle « un compte gratuit par personne » (INCIDENTS.md, fin de la section
« Un budget de requêtes ne se sert pas « premier arrivé » »). Ne PAS refaire un troisième compte gratuit : il
retombera. **Décision prise le 2026-09-03 : vivre sans.** `core/api_sports.py`
est supprimé, `API_SPORTS_KEY` retirée d'`app_secrets`, les pools de secrets
ne transmettent plus aucune clé api-sports. titan007 + Matchbook portent le
sharp Tier 2, ESPN/MLB statsapi/TheSportsDB le règlement.

Reste à faire de ton côté (403 depuis un Codespace) : supprimer les secrets
GitHub `API_FOOTBALL_KEY`, `API_SPORTS_KEY`, `API_BASKETBALL_KEY`,
`API_BASEBALL_KEY` (Settings → Secrets → Actions). Ils ne sont plus lus,
c'est du ménage, pas une urgence.

## 6. Secrets GitHub des fournisseurs IA retirés — à SUPPRIMER (2026-09-03)

Six fournisseurs sont sortis du registre `core/ai_router.py` le 2026-09-03
(cerebras, chutes, sambanova, scaleway, cloudflare Workers AI, zhipu — voir
INCIDENTS.md). Plus aucun workflow ne les nomme (`ci_env.py --write`
rejoué, gardien `tests/test_ci_env.py::CLES_SUPPRIMEES`). Les secrets, eux,
restent posés côté GitHub tant qu'on ne les retire pas à la main :

    Settings → Secrets and variables → Actions → supprimer
    CEREBRAS_API_KEY, CHUTES_API_KEY, SAMBANOVA_API_KEY, SCALEWAY_API_KEY,
    ZHIPU_API_KEY, CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID

**Depuis le 2026-09-04 la liste n'est plus tenue à la main** : elle se
DÉRIVE de l'historique git des workflows (tout `secrets.X` lu un jour et
plus lu à HEAD). Le même geste couvre LineFeed, api-sports, Groq/Tavily,
odds500/7M, siliconflow/upstage — tout ce que les retraits ont laissé
derrière eux :

```bash
python scripts/ops.py secrets-prune          # affiche les `gh secret delete` exacts
python scripts/ops.py secrets-prune --run    # les exécute (compte personnel requis)
```

⛔ Depuis un Codespace la commande ne peut QUE afficher : le token est un
token d'application sans permission `secrets` (403, constaté le 2026-09-04
sur `gh secret list` puis sur chaque `delete`). Le GITHUB_TOKEN d'un
workflow n'a pas ce droit non plus — aucune automatisation possible côté
dépôt, c'est un geste de compte.

⚠️ `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` servent ENCORE en local
(fichier de credentials gitignoré) au script du Worker chien de garde
(`scripts/deploy_watchdog_worker.py`) : on les retire de GitHub, pas du poste.
Un secret inutile posé n'est pas une panne, c'est une capacité qu'on croit
avoir.

## 6bis. Couche IA retirée — secrets IA à SUPPRIMER (2026-12-13)

Le routeur IA (`core/ai_router.py`) et `ops.py ai` sont retirés sur ta
décision (INCIDENTS.md, « Couche IA »). Plus rien ne lit ces secrets.

Fait le 2026-12-13 :

- `app_secrets` : `OLLAMA_SEARCH_KEY` supprimée. Il n'y reste que
  `BSD_API_KEY`, `ODDS_API_IO_KEY`, `ODDS_API_KEY` et `ODDS_API_KEYS`.
- Vercel : vérifié, aucune clé IA n'y est posée.

**Reste à faire de TON côté : les secrets GitHub Actions.** Ni le
Codespace (403) ni `GH_TOKEN` (401) n'ont le droit de les supprimer. Sur
une machine où `gh auth status` montre ton compte (un 404 veut dire « déjà
absent », ce n'est pas un échec) :

    for k in CHUTES_API_KEY COHERE_API_KEY GEMINI_API_KEY GEMINI_API_KEY_ALT \
      GEMINI_API_KEY_AUDIT GROQ_API_KEY GROQ_API_KEY_2 GROQ_API_KEY_3 \
      GROQ_API_KEY_4 GROQ_API_KEY_5 MISTRAL_API_KEY MODELSCOPE_API_KEY \
      NEBIUS_API_KEY NVIDIA_NIM_API_KEY OLLAMA_API_KEY OPENROUTER_API_KEY \
      OVH_AI_API_KEY PERPLEXITY_API_KEY SAMBANOVA_API_KEY SCALEWAY_API_KEY \
      SILICONFLOW_API_KEY TAVILY_API_KEY UPSTAGE_API_KEY ZHIPU_API_KEY; do
      gh secret delete "$k" --repo ipotrading-bot/predator
    done

Ou, depuis le site : Settings → Secrets and variables → Actions, supprimer
ces noms un par un.

La liste vient de `python scripts/ops.py secrets-prune`, qui calcule les
secrets qu'un workflow a lus un jour et qu'aucun ne lit plus. Ici, on n'en
garde que les clés d'IA. Les autres orphelins de cette liste (relais,
proxies, `NEWS_API_KEY`, `RAPIDAPI_KEY`, Cloudflare,
`VERCEL_URL`) ne sont pas des clés IA : ils sont laissés à ta décision.
Retire aussi ces noms de ton fichier de credentials local.

## Le goulot qui suivait — CLOS le 2026-09-03

(odds500, 7M et le pont d'alias sont retirés ; relevé conservé pour mémoire.)

odds500 était débloquée, mais **le pont d'alias n'avait encore rien produit.**
Relevé le 2026-08-28 00:32 UTC, après plusieurs runs avec le proxy actif :

    team_aliases          12 lignes, inchangé depuis le 2026-08-22
    sitemap 7M            854 identifiants, curseur à 90
    matchs passés mémorisés  41
    par run               30 identifiants balayés, budget 80 req/jour
    résultat              « 14 match(s) écarté(s) faute d'alias fiable »

Les noms d'odds500 sont en chinois et l'appariement se fait par temps + ligue
+ STRUCTURE de cotes, jamais par nom. Tant que le dictionnaire ne se remplit
pas, 14 matchs sharp sur 15 partent à la poubelle à chaque run.

À ce rythme, balayer le sitemap entier demande ~11 jours. Ce qui n'est PAS
encore établi, c'est si l'intersection entre les rencontres à venir de 7M et
le slate d'odds500 est seulement suffisante pour produire des alias — elle
n'a jamais pu être mesurée, odds500 ayant été bloquée jusqu'ici.

**Le signe qui tranche : `team_aliases` doit dépasser 12.** S'il n'a pas
bougé d'ici deux jours, ce n'est pas de la lenteur, c'est que le pont ne
fonctionne pas et il faut le diagnostiquer.

```bash
python scripts/ops.py supabase sql "select count(*) from team_aliases"
```

---

## Ce qu'aucun de ces gestes ne règle

- **Le tennis**, au 2026-08-27, n'avait de source sharp que par OddsAPI
  (clés dynamiques `tennis_*`) : 81 des 141 refus « Échec prix Sharp »
  mesurés ce jour-là (Tier 1 éteint) étaient du tennis. Depuis : Tier 1
  rallumé le 2026-09-01, Matchbook cote aussi le tennis
  (`core/matchbook.SPORT_IDS`), et odds-api.io le sert côté soft.
- **7M** est parti avec odds500 le 2026-09-03 : un dictionnaire de noms sans
  source à traduire.
- **Les marchés de prédiction** (Polymarket, puis Kalshi) sont RETIRÉS le
  2026-12-13, décision opérateur : une mesure de consensus qui n'émettait
  jamais, sans lecteur, 0 match apparié au dernier scan relu. Rien à faire
  côté opérateur : aucune clé, aucun secret.

---

## Claude Code — le serveur MCP Supabase est ÉPINGLÉ et en lecture seule

`.mcp.json` lance `./scripts/mcp_supabase.sh` avec `--read-only` et
`--project-ref` ; c'est ce script qui épingle la version exacte du serveur
(`npx -y @supabase/mcp-server-supabase@<version>`, plus de `@latest`).
Deux décisions, deux raisons :

- **Version épinglée** : même principe que `requirements*.txt` (verrouillé au
  `==`, transitives comprises — décision D2). `@latest` laissait npm décider
  à chaque session de ce qui tourne avec un jeton d'accès Supabase en main ;
  aucun tiers ne décide de ce qui s'exécute ici. Pour monter de version :
  `npm view @supabase/mcp-server-supabase version`, mettre à jour
  `scripts/mcp_supabase.sh` À LA MAIN, et relire le changelog avant.
- **`--read-only`** : une session Claude n'a aucune raison d'écrire en base
  par le MCP. Les écritures légitimes passent par le pipeline (workflows) ou
  par `scripts/ops.py supabase sql` sous contrôle opérateur. C'est la même
  logique que la règle dure n°9 (archiver, jamais supprimer) : le chemin qui
  ne peut pas détruire n'a pas besoin qu'on lui fasse confiance.

Gardien : `tests/test_claude_config.py` (refuse tout `@latest` dans
`.mcp.json` et dans `scripts/mcp_supabase.sh`, vérifie la validité JSON des
fichiers `.claude/`).

### Plugins (2026-09-02) — installés en scope user, PAS dans le dépôt

État de la machine au 2026-09-02, non vérifiable depuis le dépôt.
Installés sur ce devcontainer via le CLI (`claude plugin install
…@claude-plugins-official`) : `security-guidance`, `commit-commands`,
`pr-review-toolkit`, `vercel`, `github`, `context7`, `pyright-lsp`. Un
scope « user » est machine-local : à refaire sur un autre poste
(`/plugin` ou le même CLI).

Le plugin `supabase` (supabase-community) a été examiné et **écarté** : sa
config MCP pointe le service HÉBERGÉ `https://mcp.supabase.com/mcp` — pas
de version épinglable (le comportement change côté serveur) ni de
`--read-only`. Le `.mcp.json` du dépôt (version épinglée dans
`scripts/mcp_supabase.sh`, lecture seule)
reste la référence ; ne pas le remplacer par ce plugin.
