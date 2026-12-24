// The keys of the page, as the list in the settings and the "?" menu show them. What each key does is in main.js
// (and, for the keys of one screen, in that screen).

import { html } from './html.js';
import { t } from './i18n.js';
import * as offers from './views/offers.js';

// [the keys, the key of what they do]
const GENERAL = [
  [['1', '2', '3', '4'], 'shortcuts.tabs'],
  [['/'], 'shortcuts.search'],
  [['N'], 'shortcuts.new'],
  [['Z'], 'shortcuts.undo'],
  [['M'], 'shortcuts.profile'],
  [[','], 'shortcuts.settings'],
  [['?'], 'shortcuts.help'],
];

/** The rows of the list of shortcuts: the keys on the left, what they do on the right. */
export function shortcutRows() {
  return html`${[...GENERAL, ...offers.shortcuts].map(([keys, text]) => html`<span>${keys.map(key => html`<kbd>${key}</kbd>`)}</span><span>${t(text)}</span>`)}`;
}
