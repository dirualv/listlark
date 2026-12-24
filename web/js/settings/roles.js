// Settings › Search: the roles to look for. Each one is a chip: a click copies it (to paste it into the search box of
// a job site), its cross takes it away (with "Undo"); new ones are typed below. The searches the AI proposes from the
// profile are offered under them (see searches.js), on the settings page; the welcome guide leaves them out, as
// nothing has been set up for the AI yet. The page keeps the roles (state.js).

import { html, render } from '../html.js';
import { t } from '../i18n.js';
import { MAX_ROLE_LENGTH, checkRole } from '../model.js';
import { server } from '../serversettings.js';
import { data, setRoles } from '../state.js';
import { $, copyText, icon, toast, undoable } from '../ui.js';
import * as searches from './searches.js';

let proposals = true;       // the searches the AI proposes are offered

/** The section, for the settings page and the welcome guide (`guide`: without the searches the AI proposes). */
export function section({ guide = false } = {}) {
  proposals = !guide;
  return html`<section class="section" id="set-roles"><h3>${t('settings.roles.title')}</h3><p>${t(guide ? 'welcome.roles.text' : 'settings.roles.text')}</p>
    <div class="roles" id="roles-list"></div><p class="said warn" id="roles-limit" role="status"></p>
    <form class="add-line" id="form-role"><input class="in" id="role-new" placeholder="${t('settings.roles.placeholder')}" aria-label="${t('settings.roles.placeholder')}" autocomplete="off">
      <button class="btn">${icon('plus')}${t('settings.add')}</button></form>${proposals ? searches.block() : ''}</section>`;
}

/** Draw the roles as they are now. */
export function paint() {
  const list = $('#roles-list');
  if (!list) return;
  render(list, data.roles.length ? html`${data.roles.map(role => html`<span class="role">
    <button type="button" class="name" data-copy-role="${role}" title="${t('settings.roles.copy')}">${role}</button>
    <button type="button" class="remove" data-remove-role="${role}" title="${t('settings.roles.remove')}" aria-label="${t('settings.roles.remove.label', { role })}">${icon('x')}</button></span>`)}`
    : html`<span class="none">${t('settings.roles.none')}</span>`);
  const max = server.settings.search.max_roles;
  $('#roles-limit').textContent = max && data.roles.length > max ? t('settings.roles.limit', { count: max }) : '';
  if (proposals) searches.paint();
}

function addRole() {
  const input = $('#role-new'), { role, problem } = checkRole(input.value, data.roles);
  if (!role) return input.focus();
  if (problem) {
    input.setCustomValidity(problem === 'repeated' ? t('settings.roles.repeated') : t('settings.roles.unsearchable', { max: MAX_ROLE_LENGTH }));
    return input.reportValidity();
  }
  setRoles([...data.roles, role]);
  input.value = '';
  paint();
  input.focus();
}

/** A form of this section sent: true if it was its own. */
export function submit(form) {
  if (form.id !== 'form-role') return false;
  addRole();
  return true;
}

/** Typing inside the page: true if it was in this section. */
export function input(event) {
  if (event.target.id !== 'role-new') return false;
  event.target.setCustomValidity('');
  return true;
}

/** A change inside the page: true if it was one of this section's (the ticks of the proposed searches). */
export function change(event) {
  return proposals && searches.change(event) === true;
}

/** A click inside the page: true if it was one of this section's. */
export function click(event) {
  const on = selector => event.target.closest(selector);
  if (on('[data-copy-role]')) {
    copyText(on('[data-copy-role]').dataset.copyRole).then(copied => toast(copied ? t('copy.done') : t('copy.failed')));
    return true;
  }
  if (on('[data-remove-role]')) {
    const role = on('[data-remove-role]').dataset.removeRole, undo = setRoles(data.roles.filter(saved => saved !== role));
    paint();
    $('#role-new')?.setCustomValidity('');
    undoable(t('settings.roles.removed', { role }), () => { const done = undo(); paint(); return done; });
    return true;
  }
  return proposals && searches.click(event) === true;
}
