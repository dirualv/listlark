// Settings › General › When the computer starts: whether Listlark starts by itself, without a window, from the next
// login on; and, where it runs in the background until the session ends (the downloaded program, Windows and Linux),
// the button that closes it for good, as closing its window does not.
//
// It says how Listlark runs on this computer, which only the server knows (GET /api/v1/service): the widget stays out
// of sight until it answers, and for good where there is nothing to choose.

import { html, render } from '../html.js';
import { t } from '../i18n.js';
import { changeService, getService, quitServer } from '../api.js';
import { refreshSchedule } from '../serversettings.js';
import { $ } from '../ui.js';
import { mustWait } from '../press.js';
import { failure, keepFocus } from './shared.js';

let service = null;             // { available, enabled, can_quit }, once the server has said it
let said = null;                // { text, tone }: how the last change went
let working = false;            // the server has not answered yet: another click changes nothing, and nothing is disabled,
                                // as that would take the keyboard away from the control
let wanted = null;              // what the switch shows meanwhile

/** The section, in the group General of the settings page. paint() fills it in, or leaves it out of sight. */
export function section() {
  return html`<section class="section" id="set-startup" hidden></section>`;
}

/** Ask the server how it runs, and draw it. */
export async function paint() {
  said = null;
  draw();
  try { service = await getService(); }
  catch { service = null; }     // an older server, or none: nothing to choose
  draw();
}

function draw() {
  const element = $('#set-startup');
  if (!element || mustWait(draw)) return;
  element.hidden = !service?.available && !service?.can_quit;
  keepFocus(element, () => render(element, element.hidden ? html`` : html`
    ${service.available ? html`<div class="sch-h"><h3 id="startup-h">${t('startup.title')}</h3>
      <label class="switch"><input type="checkbox" role="switch" id="startup-on" aria-labelledby="startup-h"${wanted ?? service.enabled ? html` checked` : ''}><span class="track" aria-hidden="true"></span></label></div>
    <p>${t('startup.text')}</p>` : html`<h3>${t('startup.running')}</h3>`}
    <p class="said${said?.tone ? ' ' + said.tone : ''}" role="status">${said?.text ?? ''}</p>
    ${service.can_quit ? html`<div class="line-of startup-quit"><button type="button" class="btn sm" id="startup-quit">${t('startup.quit')}</button>
      <span class="fine">${t('startup.quit.text')}</span></div>` : ''}`));
}

async function apply(enabled) {
  working = true;
  wanted = enabled;
  said = null;
  draw();
  try {
    service = await changeService(enabled);
    said = { text: t(service.enabled ? 'startup.on' : 'startup.off'), tone: 'ok' };
    refreshSchedule().catch(() => {});          // the automatic sync says how it runs here
  } catch (error) {
    said = { text: failure(error), tone: 'error' };
  }
  working = false;
  wanted = null;
  draw();
}

async function quit() {
  working = true;
  said = null;
  draw();
  try {
    await quitServer();
  } catch (error) {
    working = false;
    said = { text: failure(error), tone: 'error' };
    return draw();
  }
  working = false;
  const cover = document.createElement('div');
  cover.className = 'closed-cover';
  cover.setAttribute('role', 'alert');
  render(cover, html`<h1>${t('startup.closed.title')}</h1><p>${t('startup.closed.text')}</p>`);
  document.body.append(cover);
  window.close();               // only the browser's own window for Listlark lets the page do it: elsewhere, the cover stays
}

export function change(event) {
  if (event.target.id !== 'startup-on') return false;
  if (working) draw();
  else apply(event.target.checked);
  return true;
}

export function click(event) {
  if (!event.target.closest('#startup-quit')) return false;
  if (!working) quit();
  return true;
}
