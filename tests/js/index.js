// The tests of the page's own code (web/js) and of the download page (site/), for whoever develops them. They need Node 22.7 or later and nothing else:
//
//     node --test tests/js/
//
// Node no longer walks a folder given as argument: it runs this file, which loads every *.test.js next to it.
// Only the modules that work without a browser are tested here (dates, texts, formats, the data model, the figures,
// the offers and their filters, the words for the server's errors, and the requests to the server, the store and what
// follows the AI meters, the three against a pretend one), and what a few sections of the settings say. How the page
// looks and behaves is checked in a browser.

import { readdirSync } from 'node:fs';

for (const name of readdirSync(import.meta.dirname).filter(file => file.endsWith('.test.js')).sort()) {
  await import('./' + name);
}
