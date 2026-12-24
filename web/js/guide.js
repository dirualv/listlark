// The setup guide (#guide), as data: its steps, in order, and which of them this installation already has. Nothing
// here touches the page or asks the server: views/guide.js does, and puts it all into words.
//
// Each step has an address of its own, #guide/<step>; #guide alone is the one to do next. How a step is:
//
//     'done'        it is set up
//     'todo'        it is not, yet
//     'as_is'       nothing has been chosen, and it works all the same (no location filter: every offer is shown)
//     'attention'   switched on, but it lacks something it needs (LinkedIn without the Apify key)
//     null          not known: the server has not said
//
// `known` is what the page knows of the installation, each part null while it is not known: { roles, location (as
// settingsmodel.readSettings gives it), sources (the same), syncedAt, engine (GET /api/v1/ai/engine), profile (GET
// /api/v1/profile), meters (GET /api/v1/meters), schedule, replies (GET /api/v1/replies), details, appWindow (as
// appwindow.appWindow gives it) }.

/** The steps by their part of the guide: `start`, without which there are no offers to look at, and `more`, all of it
 *  optional. */
export const GUIDE_GROUPS = { start: ['roles', 'where', 'sources', 'search'], more: ['ai', 'schedule', 'replies', 'details', 'window'] };
export const GUIDE_STEPS = Object.values(GUIDE_GROUPS).flat();

/** The step an address of the guide names (what follows "guide/"), however it is written; "" if none, or one it does
 *  not know. */
export function guideStep(name) {
  const wanted = typeof name === 'string' ? name.trim().toLowerCase() : '';
  return GUIDE_STEPS.includes(wanted) ? wanted : '';
}

/** The address of a step, without its "#": "guide/roles"; of none, the guide itself. */
export function guideAddress(step) {
  const known = guideStep(step);
  return known ? `guide/${known}` : 'guide';
}

/** The three things the AI needs to assess the offers: { engine, profile, meters }, each true, false or null (not
 *  known). */
export function aiParts({ engine, profile, meters }) {
  return {
    engine: engine ? engine.ready === true : null,
    profile: profile ? !!profile.profile : null,
    meters: meters ? meters.enabled === true : null,
  };
}

const READERS = {
  roles: ({ roles }) => roles.length ? 'done' : 'todo',
  where({ location }) {
    if (!location?.mode) return null;
    if (location.mode === 'any') return 'as_is';
    return location.mode === 'custom' || location.choices?.country ? 'done' : 'todo';
  },
  // one that works is enough to start; another that is on and cannot work is worth a look
  sources({ sources }) {
    const all = Object.values(sources || {});
    if (!all.length) return null;
    const on = all.filter(source => source.enabled);
    if (!on.some(source => source.ready)) return 'todo';
    return on.every(source => source.ready) ? 'done' : 'attention';
  },
  search: ({ syncedAt }) => syncedAt ? 'done' : 'todo',
  ai(known) {
    const parts = aiParts(known);
    if (Object.values(parts).includes(null)) return null;
    if (parts.engine && parts.profile && parts.meters) return 'done';
    // an engine chosen that cannot be used yet, or the meters on with nothing to assess with
    return !parts.engine && (known.engine.engine || parts.meters) ? 'attention' : 'todo';
  },
  schedule: ({ schedule }) => !schedule ? null : !schedule.enabled ? 'todo' : schedule.how === 'unavailable' ? 'attention' : 'done',
  replies: ({ replies }) => !replies ? null : !replies.enabled ? 'todo' : replies.ready && replies.engine ? 'done' : 'attention',
  details: ({ details }) => details.length ? 'done' : 'todo',
  // in a tab, a browser that does not offer to install it does not say whether it already is
  window: ({ appWindow }) => appWindow.own || appWindow.installed ? 'done' : appWindow.offered ? 'todo' : null,
};

/** How every step is: { roles: "done", where: "as_is"… }. */
export function guideStates(known) {
  return Object.fromEntries(GUIDE_STEPS.map(step => [step, READERS[step](known)]));
}

/** Is everything set up? A window of its own that cannot be told from here is not held against it. */
export function allDone(states) {
  return GUIDE_STEPS.every(step => states[step] === 'done' || (step === 'window' && states[step] === null));
}

/** How many steps are left before there are offers to look at; null while one of them is not known. */
export function stepsMissing(states) {
  const needed = GUIDE_GROUPS.start.map(step => states[step]);
  return needed.includes(null) ? null : needed.filter(state => state === 'todo').length;
}

/** The step to open the guide at: the first of those left before there are offers or, with none left, the first of
 *  all. */
export function guideNext(states) {
  return GUIDE_GROUPS.start.find(step => states[step] === 'todo') || GUIDE_STEPS[0];
}

/** The step after this one; "" after the last. */
export function stepAfter(step) {
  return GUIDE_STEPS[GUIDE_STEPS.indexOf(step) + 1] || '';
}
