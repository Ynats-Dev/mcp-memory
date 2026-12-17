// Captures du README (docs/captures), prises sur le serveur de démonstration.
// Usage : node captures.js <url> <dossier de sortie> [fr|en]  (lancé par captures.sh)
const { chromium } = require('playwright-core');
const path = require('path');

const U = process.argv[2] || 'http://127.0.0.1:8799';
const D = path.resolve(process.argv[3] || path.join(__dirname, '../../docs/captures'));
const LANGUE = process.argv[4] === 'en' ? 'en' : 'fr';
const RESEAU = LANGUE === 'en' ? 'infrastructure/network/status' : 'infrastructure/reseau/etat';

(async () => {
  const navigateur = await chromium.launch();
  const erreurs = [];
  for (const theme of ['light', 'dark']) {
    const contexte = await navigateur.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, colorScheme: theme,
                                                  locale: LANGUE === 'en' ? 'en-US' : 'fr-FR' });
    await contexte.addCookies([{ name: 'langue', value: LANGUE, url: U }]);
    const p = await contexte.newPage();
    p.on('pageerror', e => erreurs.push(e.message));
    await p.goto(U + '/connexion');
    await p.fill('[name=identifiant]', 'admin');
    await p.fill('[name=mdp]', 'demonstration');
    await Promise.all([p.waitForNavigation(), p.click('.primaire')]);
    const capture = async (url, nom) => {
      if (url) await p.goto(U + url);
      await p.waitForTimeout(250);
      const fichier = path.join(D, nom + (theme === 'dark' ? '-sombre' : '') + '.png');
      await p.screenshot({ path: fichier });
      console.log('  ' + path.relative(process.cwd(), fichier));
    };
    await capture('/', 'accueil');
    if (theme === 'dark') break;
    await capture('/doc/infrastructure/resume', 'document');
    await capture('/admin/memoire/sante', 'sante');
    await capture('/claude/hooks', 'hooks');
    await p.goto(U + '/editer/' + RESEAU);
    await p.click('button[data-mode=cote]');
    await capture(null, 'editeur');
    await p.goto(U + '/');
    await p.keyboard.press('Meta+k');
    await p.waitForTimeout(200);
    await p.keyboard.type('erp');
    await capture(null, 'palette');
    await contexte.close();
  }
  await navigateur.close();
  if (erreurs.length) { console.error('Erreurs JavaScript :', erreurs); process.exit(1); }
})().catch(e => { console.error(e.message); process.exit(1); });
