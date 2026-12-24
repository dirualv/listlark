// Settings › target roles: searches proposed from the profile. The AI reads the profile (and the roles already
// searched for) and proposes target roles, each with the other names employers publish it under and why it fits; the
// user ticks the ones to add. Their names go into the target roles, which the page keeps (state.js), and their other
// names into the server's settings, where a sync uses them (POST /api/v1/searches/accept). Nothing proposed is used
// until it is ticked and added.
//
// It is reached from the section of the target roles, and from the Offers screen when there are no roles yet.

import { html, render } from '../html.js';
import { language, t } from '../i18n.js';
import * as format from '../format.js';
import { acceptSearches, proposeSearches } from '../api.js';
import { sameText } from '../model.js';
import { data, setRoles } from '../state.js';
import { $, $$, icon, undoable } from '../ui.js';
import { currentEngine } from './engine.js';
import { elapsed, engineLabel, failure, sayIn } from './shared.js';

// What the user has to do first, by the code of the refusal: [the section where it is done, the text of the link]
const FIRST = { profile_missing: ['set-cv', 'ai.searches.go_profile'], cv_missing: ['set-cv', 'ai.searches.go_profile'], ai_engine_not_chosen: ['set-engine', 'ai.searches.go_engine'] };

let state = { phase: 'idle', roles: [], error: '', code: '', startedAt: 0 };
let clock = null;

/** Its part of the section of the target roles (see roles.js). */
export function block() {
  return html`<div class="propose" id="searches"></div>`;
}

/** Draw it as it is now (each time the page is drawn: a proposal stays until it is added or dropped). */
export function paint() {
  const box = $('#searches');
  if (!box) return;
  if (state.phase === 'asking') {
    return render(box, html`<div class="working" role="status">${icon('sync', 'spin')}<div><b>${t('ai.searches.asking', { engine: engineLabel(currentEngine()) })}</b><span id="searches-elapsed">${elapsed(state.startedAt)}</span></div></div>`);
  }
  if (state.phase === 'error') {
    const first = FIRST[state.code];
    return render(box, html`<p class="said error">${state.error}</p><div class="line-of">
      ${first ? html`<button type="button" class="btn sm" data-go-section="${first[0]}">${t(first[1])}</button>` : html`<button type="button" class="btn sm" id="searches-start">${t('ai.searches.retry')}</button>`}
      <button type="button" class="btn sm quiet" id="searches-close">${t('ai.searches.close')}</button></div>`);
  }
  if (state.phase === 'list') {
    if (!state.roles.length) {
      return render(box, html`<p class="said">${t('ai.searches.none')}</p><div class="line-of"><button type="button" class="btn sm quiet" id="searches-close">${t('ai.searches.close')}</button></div>`);
    }
    return render(box, html`<div class="proposals"><h4>${t('ai.searches.title')}</h4>
      ${state.roles.map((role, index) => {
        const already = data.roles.some(saved => sameText(saved, role.name));
        return html`<label class="proposal"><input type="checkbox" data-proposal="${index}"${role.ticked ? html` checked` : ''}>
          <span class="t"><b>${role.name}</b>${already ? html` <span class="state off">${t('ai.searches.already')}</span>` : ''}
            ${role.why ? html`<span>${role.why}</span>` : ''}
            ${role.other_names.length ? html`<span class="aka">${t('ai.searches.aka', { names: format.list(role.other_names) })}</span>` : ''}</span></label>`;
      })}
      <div class="line-of"><button type="button" class="btn sm primary" id="searches-add"${state.roles.some(role => role.ticked) ? '' : html` disabled`}>${t('ai.searches.add')}</button>
        <button type="button" class="btn sm quiet" id="searches-close">${t('ai.searches.close')}</button></div>
      <p class="fine">${t('ai.searches.note')}</p></div>`);
  }
  render(box, html`<p class="fine propose-line">${t('ai.searches.hint')} <button type="button" class="go-link" id="searches-start">${t('ai.searches.start')}</button></p>`);
}

/** Ask the AI for searches (the button of the section, or the Offers screen when there are no roles yet). */
export async function start() {
  if (state.phase === 'asking') return;
  state = { phase: 'asking', roles: [], error: '', code: '', startedAt: Date.now() };
  paint();
  clock = setInterval(() => { const line = $('#searches-elapsed'); if (line) line.textContent = elapsed(state.startedAt); }, 1000);
  try {
    const answer = await proposeSearches(data.roles, language());
    const roles = (Array.isArray(answer?.roles) ? answer.roles : []).filter(role => role && typeof role.name === 'string' && role.name.trim())
      .map(role => ({ name: role.name.trim(), why: typeof role.why === 'string' ? role.why : '',
        other_names: (Array.isArray(role.other_names) ? role.other_names : []).filter(name => typeof name === 'string' && name.trim()), ticked: false }));
    state = { ...state, phase: 'list', roles };
  } catch (error) {
    state = { ...state, phase: 'error', error: failure(error), code: error?.code || '' };
  } finally {
    clearInterval(clock);
    paint();
  }
}

async function add() {
  const chosen = state.roles.filter(role => role.ticked);
  if (!chosen.length) return;
  const fresh = chosen.map(role => role.name).filter((name, index, names) => !data.roles.some(saved => sameText(saved, name))
    && names.findIndex(other => sameText(other, name)) === index);
  const button = $('#searches-add');
  if (button) button.disabled = true;
  try {
    if (chosen.some(role => role.other_names.length)) await acceptSearches(chosen.map(role => ({ name: role.name, other_names: role.other_names })));
  } catch (error) {
    if (button) button.disabled = false;
    sayIn($('.proposals .fine'), failure(error), 'error');
    return;
  }
  const undo = fresh.length ? setRoles([...data.roles, ...fresh]) : null;
  state = { phase: 'idle', roles: [], error: '', code: '', startedAt: 0 };
  paint();
  undoable(fresh.length ? t('ai.searches.added', { count: fresh.length }) : t('ai.searches.names_added'), undo);
}

/** A click inside the page: true if it was one of this part's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('#searches-start')) { start(); return true; }
  if (on('#searches-close')) { state = { phase: 'idle', roles: [], error: '', code: '', startedAt: 0 }; paint(); return true; }
  if (on('#searches-add')) { add(); return true; }
  return false;
}

/** A change inside the page: true if it was one of this part's. */
export function change(event) {
  const box = event.target.closest('[data-proposal]');
  if (!box) return false;
  state.roles[Number(box.dataset.proposal)].ticked = box.checked;
  const button = $('#searches-add');
  if (button) button.disabled = !$$('[data-proposal]').some(input => input.checked);
  return true;
}
