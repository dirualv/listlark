import test from 'node:test';
import assert from 'node:assert/strict';
import { SafeHtml, esc, html, join, raw, render } from '../../web/js/html.js';

test('values are escaped, wherever they land', () => {
  const nasty = '<img src=x onerror="alert(1)"> & \'quotes\'';
  assert.equal(String(html`<b title="${nasty}">${nasty}</b>`),
    '<b title="&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; &#39;quotes&#39;">&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; &#39;quotes&#39;</b>');
  assert.equal(esc('</script>'), '&lt;/script&gt;');
  assert.equal(esc(null), '');
  assert.equal(esc(0), '0');
});

test('markup made here is not escaped twice, and lists are joined', () => {
  const rows = ['a<b', 'c&d'].map(text => html`<li>${text}</li>`);
  assert.equal(String(html`<ul>${rows}</ul>`), '<ul><li>a&lt;b</li><li>c&amp;d</li></ul>');
  assert.equal(String(html`${raw('<svg/>')}${html`<i>${'x'}</i>`}`), '<svg/><i>x</i>');
});

test('nothing, false and null leave no trace; numbers are written', () => {
  assert.equal(String(html`[${null}${undefined}${false}${''}${0}${12.5}]`), '[012.5]');
});

test('join puts a separator between the pieces that are there', () => {
  assert.equal(String(join(['a', null, html`<b>b</b>`, '', false, 'c<'], ' · ')), 'a · <b>b</b> · c&lt;');
  assert.equal(String(join(['a', 'b'], html`<i>→</i>`)), 'a<i>→</i>b');
  assert.equal(String(join(['a', 'b'], ' < ')), 'a &lt; b');
});

// A pretend element: `drawn(text)` is called with whatever is put into it
const element = (drawn = () => {}) => {
  let markup = '';
  return { get innerHTML() { return markup; }, set innerHTML(text) { markup = text; drawn(text); }, querySelectorAll: () => [] };
};

test('render only takes markup made here', () => {
  const box = element();
  render(box, html`<p>${'1 < 2'}</p>`);
  assert.equal(box.innerHTML, '<p>1 &lt; 2</p>');
  assert.throws(() => render(box, '<p>plain text</p>'), TypeError);
  assert.equal(box.innerHTML, '<p>1 &lt; 2</p>');
  assert.ok(html`x` instanceof SafeHtml);
});

test('drawing an element again leaves the page where it was, though the browser moves it', context => {
  context.after(() => { delete globalThis.scrollY; delete globalThis.scrollTo; });
  globalThis.scrollY = 603;
  globalThis.scrollTo = (left, top) => { globalThis.scrollY = top; };
  render(element(() => { globalThis.scrollY = 125; }), html`<p>text</p>`);
  assert.equal(globalThis.scrollY, 603);
});

test('but not when the browser keeps what is being read in its place, with a page that has grown above it', context => {
  const page = { scrollHeight: 2000 };
  context.after(() => { delete globalThis.scrollY; delete globalThis.scrollTo; delete globalThis.document; });
  globalThis.document = { documentElement: page };
  globalThis.scrollY = 603;
  globalThis.scrollTo = (left, top) => { globalThis.scrollY = top; };
  for (const [height, kept] of [[2094, 697], [1950, 553]]) {
    render(element(() => { globalThis.scrollY += height - page.scrollHeight; page.scrollHeight = height; }), html`<p>text</p>`);
    assert.equal(globalThis.scrollY, kept);
  }
});

test('a box is drawn as its markup says, though the browser remembers the one before it', () => {
  const box = { checked: true, defaultChecked: false };
  render({ ...element(), querySelectorAll: () => [box] }, html`<input type="checkbox">`);
  assert.equal(box.checked, false);
});
