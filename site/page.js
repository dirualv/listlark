// The download page. It is complete and in English as it comes; this puts it in the language of whoever opens it, offers
// the program for their computer, and shows how to open that one. Nothing is stored and nothing is sent anywhere: the
// language that is chosen goes in the address (?lang=es), and so can the system (?os=windows).

import TEXTS from './texts.js';

export const FILES = { mac: 'Listlark-macOS.dmg', windows: 'Listlark-Windows.exe', linux: 'Listlark-Linux.tar.gz' };
export const NAMES = { mac: 'Mac', windows: 'Windows', linux: 'Linux' };
const LATEST = 'https://github.com/dirualv/listlark/releases/latest/download/';

/** The language of the page: the one asked for, else the first one of the browser's that there is, else English. */
export function pickLanguage(asked, browser) {
  return [asked, ...browser.map(name => name.toLowerCase().split('-')[0])].find(name => Object.hasOwn(TEXTS, name ?? '')) ?? 'en';
}

/** The computer of whoever opens it: { os, phone }. A phone or a tablet cannot run Listlark (an iPad says that it is a
 *  Mac, but Macs have no touch screen). `asked`: the system in the address, if any. */
export function pickSystem(asked, agent, touchPoints) {
  const phone = /Android|iPhone|iPod|iPad/.test(agent) || (/Macintosh/.test(agent) && touchPoints > 1);
  const found = /Windows/.test(agent) ? 'windows' : /Linux|X11|CrOS/.test(agent) && !phone ? 'linux' : 'mac';
  return { os: Object.hasOwn(NAMES, asked ?? '') ? asked : found, phone };
}

/** The pieces of a text: [{ text, bold }]. What is **between asterisks** is bold. */
export function pieces(text) {
  return text.split('**').map((part, i) => ({ text: part, bold: i % 2 === 1 })).filter(piece => piece.text);
}

// ---------- the page ----------

const $$ = (selector, from = document) => [...from.querySelectorAll(selector)];
let lang, os, phone;

const t = key => TEXTS[lang][key];

function element(tag, text, attributes = {}) {
  const made = document.createElement(tag);
  made.textContent = text;
  for (const [name, value] of Object.entries(attributes)) made.setAttribute(name, value);
  return made;
}

function draw() {
  document.documentElement.lang = lang;
  for (const place of $$('[data-t]')) place.replaceChildren(...pieces(t(place.dataset.t)).map(piece => piece.bold ? element('b', piece.text) : piece.text));
  for (const place of $$('[data-t-label]')) place.setAttribute('aria-label', t(place.dataset.tLabel));
  for (const button of $$('[data-lang]')) button.setAttribute('aria-pressed', button.dataset.lang === lang);
  for (const shot of $$('source[data-shot]')) shot.srcset = `img/${shot.dataset.shot}-${lang}-dark.webp`;
  for (const shot of $$('img[data-shot]')) {
    shot.src = `img/${shot.dataset.shot}-${lang}-light.webp`;
    shot.alt = t(`alt.${shot.dataset.shot}`);
  }
  drawSystem();
}

function drawSystem() {
  document.documentElement.dataset.os = os;
  for (const part of $$('[data-for]')) part.hidden = part.dataset.for !== os;
  for (const button of $$('button[data-os]')) button.setAttribute('aria-pressed', button.dataset.os === os);
  for (const link of $$('[data-download]')) link.href = LATEST + FILES[os];
  for (const label of $$('[data-label]')) label.textContent = t('get').replace('{system}', NAMES[os]);
  for (const size of $$('[data-size]')) size.textContent = t(`size.${os}`);
  const others = Object.keys(NAMES).filter(name => name !== os);
  for (const also of $$('[data-also]')) {
    also.replaceChildren(...t('also').split(/(\{[ab]\})/).map(part => {
      const other = others[['{a}', '{b}'].indexOf(part)];
      return other ? element('a', NAMES[other], { href: LATEST + FILES[other], 'data-other': other }) : part;
    }));
  }
}

/** The browser is downloading the program: the next thing to look at is how to open it. */
function downloading() {
  document.querySelector('#started').hidden = false;
  document.querySelector('#open').scrollIntoView();
}

function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('button[data-lang]')) {
    lang = on('button[data-lang]').dataset.lang;
    const address = new URL(location.href);
    address.searchParams.set('lang', lang);
    history.replaceState(null, '', address);
    draw();
  } else if (on('button[data-os]')) {
    os = on('button[data-os]').dataset.os;
    document.querySelector('#started').hidden = true;
    drawSystem();
  } else if (on('[data-other]')) {
    os = on('[data-other]').dataset.other;
    // After the browser has followed the link, which is drawn again
    setTimeout(() => { drawSystem(); downloading(); });
  } else if (on('[data-download]')) {
    downloading();
  }
}

if (typeof document !== 'undefined') {                  // the tests load this file without a page
  const asked = new URLSearchParams(location.search);
  lang = pickLanguage(asked.get('lang'), navigator.languages);
  ({ os, phone } = pickSystem(asked.get('os'), navigator.userAgent, navigator.maxTouchPoints));
  for (const part of $$('[data-no-script]')) part.hidden = true;
  for (const part of $$('.langs, .seg')) part.hidden = false;
  for (const part of $$('[data-get]')) part.hidden = phone;
  for (const part of $$('[data-phone]')) part.hidden = !phone;
  document.addEventListener('click', click);
  draw();
}
