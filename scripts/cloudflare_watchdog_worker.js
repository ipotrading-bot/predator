// Chien de garde des crons GitHub Actions — Worker Cloudflare.
//
// POURQUOI : mesuré le 2026-08-27, le scheduler GitHub ne livrait qu'une
// fraction des crons du dépôt (closing_line ~5 % — 3 ticks sur ~63, l'audit
// de 12:00 UTC jamais tiré, un trou de 9 h sur scan.yml), alors que chaque
// run livré était vert. Ce Worker tourne toutes les 10 minutes et, pour
// chaque workflow surveillé, vérifie l'âge du dernier run : s'il dépasse le
// seuil (cadence nominale + marge), il déclenche un workflow_dispatch de
// rattrapage via l'API GitHub.
//
// CE QUE CE N'EST PAS : un poller GitHub de plus. La leçon du 2026-07-07
// (on_demand.yml, 288 déclenchements/jour qui étouffaient le scheduler)
// interdit d'ajouter des schedules GitHub ; ce Worker vit HORS de GitHub et
// ne dispatche que quand un cron a démontrablement raté — jamais en doublon
// d'un run frais. Les groupes `concurrency` des workflows sérialisent le cas
// limite (cron GitHub en retard qui atterrit juste après un rattrapage).
//
// INVARIANTS (gardés par tests/test_watchdog_worker.py) :
//  - chaque fichier surveillé existe et porte `workflow_dispatch:` ;
//  - la PÉRIODE RÉELLE d'un seuil — le premier passage du Worker (toutes les
//    10 min) où l'âge le dépasse — n'est jamais inférieure à la cadence
//    nominale du cron le plus fréquent du workflow : le chien de garde ne
//    tire donc jamais plus vite que le schedule qu'il supplée. Pour scan.yml
//    et closing_line.yml elle lui est ÉGALE (voir WATCH) ;
//  - la FRAÎCHEUR ne rattrape scan.yml qu'en `reprice` (gratuit : aucune clé
//    payante dans son pool) ; le scan payant `standard` passe par CRENEAUX,
//    dont les heures doivent être exactement celles du cron `standard` de
//    scripts/ci_scan_mode.py::CRON_MODES ;
//  - tout rattrapage nommé doit porter un run_name que scan.yml sait produire
//    (run-name), sinon le Worker ne verrait jamais son propre dispatch et
//    redispatcherait à chaque passage ;
//  - un run annulé ne compte nulle part ; un créneau n'est honoré que par un
//    run en cours ou réussi (voir `compte` et `sertLeCreneau`) ;
//  - aucun secret dans ce fichier : le PAT est un secret du Worker
//    (WATCHDOG_PAT), posé par scripts/deploy_watchdog_worker.py.
//
// Déploiement : python scripts/deploy_watchdog_worker.py (idempotent).

const REPO = "ipotrading-bot/predator";

// FRAÎCHEUR — « plus rien depuis N minutes ». Valable seulement pour une
// cadence RÉGULIÈRE. Le Worker passe toutes les 10 min : un workflow est
// redispatché au premier passage où son âge dépasse stale_min, donc tous les
// (multiple de 10 immédiatement au-dessus de stale_min) — c'est sa PÉRIODE
// RÉELLE dès que GitHub ne livre plus le cron, ce qui est le cas ordinaire.
//
// scan.yml et closing_line.yml : seuil placé JUSTE SOUS la cadence nominale
// (2026-10-11). Mesuré du 6 au 11/10 : GitHub livrait ~6 reprice sur 24 et
// 5 ticks de clôture sur 72 par jour ; avec des seuils à cadence + marge
// (75 et 25), le reprice tournait toutes les 80 min au lieu de 60 et la
// clôture toutes les 30 min au lieu de 20 (dernier prix capté 14 min avant
// le coup d'envoi en médiane, 29 min au p90), alors qu'au moins 64 des 152
// recommandés du 27/09 au 11/10 naissaient d'un reprice. À 55 et 15, la
// période réelle EST la cadence prévue. Les deux sont gratuits (aucune clé
// payante dans leur pool) et un cron GitHub qui arrive quand même derrière
// n'est qu'un tick de plus, sérialisé par `concurrency`.
// audit.yml et reports.yml gardent cadence + marge : rien de mesuré ne
// demande de les serrer.
const WATCH = [
  { file: "scan.yml",         stale_min: 55,  inputs: { mode: "reprice" } },
  { file: "closing_line.yml", stale_min: 15,  inputs: {} },
  { file: "audit.yml",        stale_min: 190, inputs: {} },   // cadence 3 h (45 */3) depuis le 2026-09-05
  { file: "reports.yml",      stale_min: 130, inputs: { report: "rapport" } },
];

// CRÉNEAUX — pour une cadence IRRÉGULIÈRE, la fraîcheur ne marche pas. Le scan
// `standard` a des écarts de 2 h à 7 h (le trou de nuit 23:03→06:03) : un
// stale_min supérieur au plus petit écart (120 min) tirerait en pleine nuit,
// aux heures que le recalage du 2026-09-03 a précisément écartées. On compare
// donc au dernier créneau DÛ.
//
// Et on ne compte que les runs nommés `Scan standard` (run-name de scan.yml) :
// c'est là que se jouait l'angle mort du 2026-09-04. La surveillance par
// FICHIER voyait scan.yml éternellement frais — les ticks reprice horaires, y
// compris ceux que ce Worker dispatche lui-même, ne le laissent jamais
// vieillir jusqu'au seuil. Un cron `standard` perdu n'était donc pas seulement
// « non rattrapé » : il était invisible. Mesuré sur les 4 créneaux dus après
// le recalage : 19:03 livré +40 min, 21:03 jamais livré, 23:03 livré +1 h 47,
// 06:03 jamais livré — pendant que ~10 reprice/jour partaient, tous « sains ».
//
// DÉPENSE : rattraper un `standard` coûte un vrai scan (crédits OddsAPI +
// budgets gratuits). Le commentaire d'origine refusait ce rattrapage au nom de
// « l'arbitrage de cadence » du 2026-08-22 — arbitrage écrit quand le pool
// OddsAPI était MORT. Mesure du 2026-09-04 : 31 crédits/jour consommés pour
// une allocation de 118/j, titan007 à 12/500. DÉCISION OPÉRATEUR du
// 2026-09-04 : rattraper. Ne pas revenir en arrière sans une nouvelle mesure
// de consommation.
const CRENEAUX = [
  { file: "scan.yml", run_name: "Scan standard", minute: 3,
    hours: [6, 9, 11, 13, 16, 19, 21, 23], grace_min: 5,
    inputs: { mode: "standard" } },
];

// RUNS QUI NE COMPTENT PAS. Le verrou `concurrency` de scan.yml et d'audit.yml
// ne garde qu'UN run en attente par groupe : un troisième arrivant ANNULE le
// run en attente, sans qu'il ait créé un seul job (audit du 2026-12-08 21:10,
// annulé à 21:12 par un cron de scan.yml ; audit suivant 356 min plus tard).
// Un run annulé n'a rien fait : il ne compte ni dans l'âge d'un workflow ni
// pour un créneau.
const compte = (run) => run.conclusion !== "cancelled";

// Un créneau n'est HONORÉ que par un run en cours (queued/in_progress — un
// rattrapage déjà parti) ou réussi. Un `Scan standard` terminé sans succès
// le RÉSERVE seulement pendant RECLAMATION_MIN après sa fin : il a pu poser
// la réclamation de scripts/ci_scan_mode.py (SLOT_CLAIM_TTL_MIN), et un
// rattrapage parti avant qu'elle expire se dégraderait en `reprice` — gratuit,
// nommé « Scan standard », il honorerait le créneau sans l'avoir servi.
const RECLAMATION_MIN = 20;
const ECHECS_MAX = 2;
function sertLeCreneau(run, now) {
  if (run.status !== "completed" || run.conclusion === "success") return true;
  if (!compte(run)) return false;
  const fin = Date.parse(run.updated_at || run.created_at);
  return (now - fin) / 60000 < RECLAMATION_MIN;
}

async function gh(env, path, init = {}) {
  return fetch(`https://api.github.com${path}`, {
    // Jamais de réponse en cache : une liste de runs périmée fait dispatcher
    // un rattrapage déjà servi (2026-09-28/29, voir `runsFrais`).
    cache: "no-store",
    ...init,
    headers: {
      "Authorization": `Bearer ${env.WATCHDOG_PAT}`,
      "Accept": "application/vnd.github+json",
      "User-Agent": "predator-watchdog",
      "Cache-Control": "no-cache",
      ...(init.headers || {}),
    },
  });
}

// LECTURE PÉRIMÉE (2026-09-28/29). Le Worker a dispatché des rattrapages de
// runs qui existaient déjà : audit.yml (cadence 3 h) à 10:01, 10:11, 10:41,
// 10:51, 11:31 et 11:51 le 29/09 ; neuf `Scan standard` en trop le 28/09,
// huit le 29/09 avant midi (tous dégradés en reprice par
// scripts/ci_scan_mode.py, donc sans crédit payé deux fois) ; à 07:41 un
// standard ET un reprice dans le même passage, 20 min après un standard.
// La liste GitHub lue par le Worker manquait donc par moments les runs des
// dernières heures, alors que la même requête faite ailleurs était juste —
// cause non reproduite (aucun incident GitHub déclaré ces jours-là, une
// seule version du Worker à 100 %).
// Parade qui ne dépend pas de la cause : avant de dispatcher, RELIRE par une
// requête de forme différente (sans filtre `branch`, filtrée ici) et ne
// dispatcher que si les deux lectures concluent au retard. Une lecture en
// plus, et seulement quand un rattrapage est sur le point de partir.
async function runsFrais(env, file, perPage) {
  const r = await gh(env, `/repos/${REPO}/actions/workflows/${file}/runs?per_page=${perPage}`);
  if (!r.ok) return null;
  const data = await r.json();
  return (data.workflow_runs || []).filter((run) => run.head_branch === "main");
}

/** Le dernier créneau dû (ms epoch UTC) à l'instant `now`, ou null. */
function dernierCreneauDu(hours, minute, now) {
  const d = new Date(now);
  const desc = [...hours].sort((a, b) => b - a);
  for (let jour = 0; jour < 2; jour++) {
    for (const h of desc) {
      const c = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - jour,
                         h, minute, 0, 0);
      if (c <= now) return c;
    }
  }
  return null;
}

/** true si un rattrapage vient d'être dispatché (HTTP 204) pour ce créneau. */
async function creneau(env, w, now) {
  const du = dernierCreneauDu(w.hours, w.minute, now);
  if (du === null) return false;
  const retard = (now - du) / 60000;
  const quand = new Date(du).toISOString().slice(11, 16);
  // Délai de grâce : 5 min depuis le 2026-09-05 (25 avant). Le Worker est
  // désormais le PREMIER à servir un créneau — au tick suivant l'heure due,
  // soit H+7 au plus tard — et le cron GitHub n'est plus que la roue de
  // secours. Mesuré ce jour-là : crons livrés de +65 à +115 min sur des
  // créneaux calés à T-2h30, donc des scans qui n'émettaient plus que des
  // fantômes (< T-2h) : 137 lignes sur 198 depuis le 27 août. Dispatcher
  // tôt ne coûte plus un double scan : un cron en retard derrière ce
  // dispatch se dégrade en `reprice` (scripts/ci_scan_mode.py, créneau
  // déjà servi) et le groupe `concurrency` sérialise le cas limite.
  if (retard < w.grace_min) {
    console.log(`${w.file} ${w.run_name}: créneau ${quand} dû il y a ${retard.toFixed(0)} min — dans le délai de grâce`);
    return false;
  }
  const r = await gh(env, `/repos/${REPO}/actions/workflows/${w.file}/runs?per_page=50&branch=main`);
  if (!r.ok) {
    console.log(`${w.file}: liste des runs HTTP ${r.status}`);
    return false;
  }
  const data = await r.json();
  // Un rattrapage déjà dispatché porte le MÊME run-name : il honore le
  // créneau et empêche donc un second dispatch, `queued` compris. Un run
  // échoué ou annulé ne l'honore pas (voir sertLeCreneau).
  const honore = (runs) => runs.some(
    (run) => (run.name === w.run_name || run.display_title === w.run_name)
             && Date.parse(run.created_at) >= du
             && sertLeCreneau(run, now));
  if (honore(data.workflow_runs || [])) {
    console.log(`${w.file} ${w.run_name}: créneau ${quand} honoré`);
    return false;
  }
  // Un scan qui retombe à chaque essai (moteur cassé) ne se rattrape pas en
  // boucle jusqu'au créneau suivant : ECHECS_MAX essais échoués par créneau,
  // soit un seul rattrapage après l'échec du premier.
  const echecs = (data.workflow_runs || []).filter(
    (run) => (run.name === w.run_name || run.display_title === w.run_name)
             && Date.parse(run.created_at) >= du
             && run.status === "completed" && compte(run)
             && run.conclusion !== "success").length;
  if (echecs >= ECHECS_MAX) {
    console.log(`${w.file} ${w.run_name}: créneau ${quand} — ${echecs} essais échoués, abandonné`);
    return false;
  }
  // Relecture impossible : on dispatche comme avant (un créneau manqué coûte
  // plus cher qu'un doublon, que scripts/ci_scan_mode.py dégrade en reprice).
  const relue = await runsFrais(env, w.file, 50);
  if (relue !== null && honore(relue)) {
    console.log(`${w.file} ${w.run_name}: créneau ${quand} — LECTURE PÉRIMÉE ` +
                `(la relecture le voit servi), pas de dispatch`);
    return false;
  }
  const d = await gh(env, `/repos/${REPO}/actions/workflows/${w.file}/dispatches`,
                     { method: "POST", body: JSON.stringify({ ref: "main", inputs: w.inputs }) });
  console.log(`${w.file} ${w.run_name}: créneau ${quand} manqué de ${retard.toFixed(0)} min -> dispatch HTTP ${d.status}`);
  return d.status === 204;
}

async function tick(env) {
  const now = Date.now();
  // Fichiers dont un créneau vient d'être dispatché DANS CE PASSAGE. Avec un
  // reprice toutes les 60 min, le passage qui sert un créneau `standard`
  // trouve aussi scan.yml « vieux de 60 min » : la liste GitHub ne montre
  // pas encore le run dispatché une seconde plus tôt, et un reprice partirait
  // derrière chaque scan standard, pour rien. Ce run-là EST le tick du passage.
  const servis = new Set();
  for (const w of CRENEAUX) {
    try {
      if (await creneau(env, w, now)) servis.add(w.file);
    } catch (e) {
      console.log(`${w.file} ${w.run_name}: ${e}`);
    }
  }

  for (const w of WATCH) {
    try {
      if (servis.has(w.file)) {
        console.log(`${w.file}: créneau dispatché à ce passage — fraîcheur non évaluée`);
        continue;
      }
      const r = await gh(
        env,
        `/repos/${REPO}/actions/workflows/${w.file}/runs?per_page=10&branch=main`,
      );
      if (!r.ok) {
        console.log(`${w.file}: liste des runs HTTP ${r.status}`);
        continue;
      }
      const data = await r.json();
      // Le dernier run qui COMPTE : un run annulé est sauté (voir `compte`).
      // Un run `queued`/`in_progress` compte : son created_at est posé, donc
      // un rattrapage déjà dispatché n'est jamais re-dispatché.
      const last = (data.workflow_runs || []).find(compte);
      const ageMin = last
        ? (Date.now() - Date.parse(last.created_at)) / 60000
        : Infinity;
      if (ageMin <= w.stale_min) {
        console.log(`${w.file}: frais (${ageMin.toFixed(0)} min)`);
        continue;
      }
      // Même relecture que pour les créneaux ; impossible → on dispatche.
      const relue = await runsFrais(env, w.file, 10);
      const dernierRelu = relue && relue.find(compte);
      const ageRelu = dernierRelu
        ? (Date.now() - Date.parse(dernierRelu.created_at)) / 60000
        : Infinity;
      if (relue !== null && ageRelu <= w.stale_min) {
        console.log(`${w.file}: LECTURE PÉRIMÉE (${ageMin.toFixed(0)} min lus, ` +
                    `${ageRelu.toFixed(0)} min relus), pas de dispatch`);
        continue;
      }
      const d = await gh(
        env,
        `/repos/${REPO}/actions/workflows/${w.file}/dispatches`,
        { method: "POST", body: JSON.stringify({ ref: "main", inputs: w.inputs }) },
      );
      // 204 = dispatché. Tout autre code est loggé mais jamais retenté dans
      // le même tick : le prochain passage (10 min) refera le constat.
      console.log(
        `${w.file}: en retard de ${ageMin.toFixed(0)} min -> dispatch HTTP ${d.status}`,
      );
    } catch (e) {
      console.log(`${w.file}: ${e}`);
    }
  }
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(tick(env));
  },
  // Pas de surface HTTP : ce Worker n'a pas besoin de sous-domaine (les
  // crons Cloudflare s'exécutent sans URL publique — contrairement au
  // relais, qui lui doit être joignable).
  async fetch() {
    return new Response("predator-watchdog: cron only", { status: 404 });
  },
};
