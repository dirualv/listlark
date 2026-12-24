// Private extensions: add-ons the user keeps in their data folder, outside the app (see listlark/extensions.py).
// The server says which ones are switched on (BOOT.extensions: [{ name, script, style }]); each brings a style sheet
// and a script, which are loaded here once the page is up. What a script may use of the page is in the global
// `listlark`:
//
//     listlark.panels                     the element an extension adds its panel to, at the end of Statistics
//     listlark.request(path, options)     ask the server (its own routes are /api/x/<name>/…) and get the JSON it
//                                        answers. When it fails it throws an Error with `kind` ("network": the server
//                                        is not running, or "http"), `status`, `data` (the body of the answer) and
//                                        `message` (the `error` of that body, in words)
//     listlark.store                      what the page keeps: getItem, setItem and removeItem, for texts under keys
//                                        that start with "tracking-"
//     listlark.escape(text)               text made safe to put in markup
//     listlark.language()                 the language of the page: "en", "es" or "de"
//     listlark.ago(moment)                "42 min ago", in that language
//     listlark.shortDate(day)             "16 Dec", for a day like "2031-12-16"
//
// Inside that element, the classes .panel, .panel-title and .icon-btn are already dressed (see app.css), and the
// colours of the page are its variables (--text, --muted, --line, --ac…), which follow its light and dark themes.

import { esc } from './html.js';
import { language } from './i18n.js';
import * as format from './format.js';
import { request } from './api.js';
import { store } from './state.js';

/** Load the extensions the server lists. Their files are served by the app itself, under /x/<name>/. */
export function loadExtensions(extensions) {
  const own = address => typeof address === 'string' && address.startsWith('/x/');
  const list = (Array.isArray(extensions) ? extensions : []).filter(extension => extension && (own(extension.script) || own(extension.style)));
  if (!list.length) return;
  window.listlark = {
    panels: document.getElementById('ext-panels'),
    request,
    store: { getItem: key => store.getItem(key), setItem: (key, value) => store.setItem(key, value), removeItem: key => store.removeItem(key) },
    escape: esc,
    language,
    ago: moment => format.ago(moment),
    shortDate: day => format.shortDate(day),
  };
  for (const extension of list) {
    if (own(extension.style)) document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: extension.style }));
    if (own(extension.script)) document.body.append(Object.assign(document.createElement('script'), { src: extension.script, async: false }));
  }
}
