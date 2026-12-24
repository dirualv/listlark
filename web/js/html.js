// Building HTML from text without ever forgetting to escape it.
//
// The page shows text that comes from outside (a company name read from somebody else's posting, a note pasted from
// anywhere), so markup is never put together by adding strings. It is written as a template:
//
//     html`<b title="${company}">${company}</b> ${rows}`
//
// Every value between ${ } is escaped, unless it is markup made the same way (another html`…`, or a list of them).
// `raw(text)` marks a piece of markup written by the app itself as safe; it is never used on text from outside.
// `render(element, markup)` is the only place that writes markup into the page, and it only accepts markup made here.

const ENTITIES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

/** Markup that is safe to put in the page as it is. */
export class SafeHtml {
  constructor(text) { this.text = text; }
  toString() { return this.text; }
}

/** `value` as text that can go inside an element or between the quotes of an attribute. */
export function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ENTITIES[c]);
}

/** Markup written by the app itself (an icon, a piece of the catalogue), taken as it is. */
export function raw(markup) {
  return new SafeHtml(String(markup ?? ''));
}

function piece(value) {
  if (value instanceof SafeHtml) return value.text;
  if (Array.isArray(value)) return value.map(piece).join('');
  if (value === null || value === undefined || value === false) return '';
  return esc(value);
}

/** Template tag: html`<p>${text}</p>`. Values are escaped; nested html`…` and lists of them are not escaped twice. */
export function html(strings, ...values) {
  let out = strings[0];
  for (let i = 0; i < values.length; i++) out += piece(values[i]) + strings[i + 1];
  return new SafeHtml(out);
}

/** Several pieces one after another, with `separator` between them (text, or markup made here). Pieces that are
 *  null, undefined, false or "" are left out. */
export function join(pieces, separator = '') {
  return new SafeHtml(pieces.filter(p => p !== null && p !== undefined && p !== false && p !== '').map(piece).join(piece(separator)));
}

/** Put markup made with html`…` into an element. Plain text is refused: it would not have been escaped. */
export function render(element, markup) {
  if (!(markup instanceof SafeHtml)) throw new TypeError('render() only takes markup made with html`…`');
  const page = globalThis.document?.documentElement, top = globalThis.scrollY, tall = top ? page?.scrollHeight : 0;
  element.innerHTML = markup.text;
  // Safari may draw a box again as the user left the one before it, whatever its markup says
  for (const box of element.querySelectorAll('[type="checkbox"]:is(:checked:not([checked]), [checked]:not(:checked))')) box.checked = box.defaultChecked;
  if (!top || globalThis.scrollY === top) return;
  // A page that moves by just what it has grown is the browser's doing: what is being read stays in its place. Safari
  // lays the page out halfway through, with the element still empty, and leaves it where a shorter one ends
  const grown = page ? page.scrollHeight - tall : 0;
  if (Math.abs(globalThis.scrollY - top - grown) > 1) scrollTo(0, top);
}
