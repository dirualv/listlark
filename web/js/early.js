// The only script that runs before the page is drawn (the rest are modules, which run after it): it sets the light
// or dark theme at once, so a dark page never flashes white while everything else loads.
//
// The theme is the one of the settings the page saved ("light", "dark") or, if none was chosen ("auto"), the one of
// the system. js/theme.js keeps it up to date afterwards, with the same rule.
(function () {
  var chosen = 'auto';
  try {
    var saved = JSON.parse(window.__LISTLARK_BOOT__.store['tracking-settings-v1']);
    if (saved && (saved.theme === 'light' || saved.theme === 'dark')) chosen = saved.theme;
  } catch (error) { /* nothing saved yet: the system decides */ }
  var dark = chosen === 'dark' || (chosen === 'auto' && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
})();
