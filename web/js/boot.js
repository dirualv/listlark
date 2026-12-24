// What the server wrote into the page when it served it: everything the page had saved (`store`, with the version
// of each value in `store_versions`) and, besides, things the page can do without: `api` (which API the server
// speaks), `version`, `profile`, `ui`, `features`, `settings`, `offers`, `extensions`, `problems`. Only `store` is
// needed; the rest is always asked for with care (BOOT.ui?.default_roles), because it may not be there.
//
// Without its data the page does not start at all: nothing that imports this module runs.

import { language, setLanguage, t } from './i18n.js';

export const BOOT = window.__LISTLARK_BOOT__;
if (!BOOT || typeof BOOT.store !== 'object' || BOOT.store === null) {
  // The page has arrived without its data: going on would be working with empty lists and saving them over the real ones
  setLanguage('');
  document.documentElement.lang = language();
  document.body.textContent = t('boot.no_data');
  throw new Error('Listlark: the page was loaded without its data');
}
