// Light or dark. The page follows the system until the user chooses one, in the settings or with the button of the
// header; js/early.js has already set it once, before the first paint, with this same rule.

import { t } from './i18n.js';
import { $, $$ } from './ui.js';

// One query for the whole life of the page: it is the one that says when the system changes
let query;
const system = () => query ?? (query = globalThis.matchMedia?.('(prefers-color-scheme: dark)') ?? null);

/** "light" or "dark", for a setting ("auto", "light" or "dark") on a system that is dark or not. */
export function resolveTheme(setting, systemIsDark) {
  return setting === 'dark' || (setting !== 'light' && systemIsDark) ? 'dark' : 'light';
}

/** Show the page in the theme of the setting, and the button of the header with the icon of the other one. */
export function applyTheme(setting) {
  const theme = resolveTheme(setting, !!system()?.matches);
  document.documentElement.dataset.theme = theme;
  // the title bar of the window Listlark has as an app goes with the page, not with the system
  const background = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
  if (background) for (const tag of $$('meta[name="theme-color"]')) tag.content = background;
  const button = $('#btn-theme'), label = theme === 'dark' ? t('theme.to_light') : t('theme.to_dark');
  $('use', button).setAttribute('href', theme === 'dark' ? '#i-sun' : '#i-moon');
  button.title = label;
  button.setAttribute('aria-label', label);
  return theme;
}

/** Keep the theme up to date: `setting()` gives the one of the settings, and `choose(theme)` saves the one the user
 *  picks with the button of the header (the opposite of the one in sight). */
export function initTheme(setting, choose) {
  applyTheme(setting());
  system()?.addEventListener('change', () => applyTheme(setting()));
  $('#btn-theme').addEventListener('click', () => choose(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
}
