/* The hidden finds. Facts about IIT and Cynocor come from data/knowledge.json: keep them in step.
   'hint' shows on the end screen until the secret is found, then 'note' does. */
export const SECRETS = [
  { id: 'ayubowan', group: 'Sri Lanka', name: 'Ayubowan', hint: 'Tap Cynobot before you run', note: 'The Sinhala greeting. It wishes you a long life.' },
  { id: 'thambili', group: 'Sri Lanka', name: 'Thambili', hint: 'Find something orange to drink', note: 'King coconut. One sip takes one hit for you.' },
  { id: 'class22', group: 'IIT', name: 'The first 22', hint: 'Collect 22 batteries', note: 'IIT began in 1990 with 22 students and 6 lecturers.' },
  { id: 'gradcap', group: 'IIT', name: 'Graduation day', hint: 'Dress for the big day', note: 'IIT was the first private institute in Sri Lanka to offer British degrees.' },
  { id: 'notfound', group: 'IIT', name: '404', hint: 'Run until nothing is found', note: '404 m: finish line not found. Keep running.' },
  { id: 'wolf', group: 'Cynocor', name: 'The wolf', hint: 'Catch the silver medal', note: 'Cynocor’s wolf. Batteries run to you for a while.' },
  { id: 'pack', group: 'Cynocor', name: 'Pack mode', hint: 'Tap Cynobot five times, quickly', note: 'Cynobot is the first human-sized robot Cynocor built.' },
  { id: 'dial94', group: 'Cynocor', name: 'Call home', hint: 'Reach the code for Sri Lanka', note: '+94 is Sri Lanka’s dialling code, and home to Cynocor.' },
];

/* The list for the result screen: a column for each place, hints for what is still hidden. */
export function secretsHtml(list) {
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
  const column = (group) => {
    const all = list.filter((x) => x.group === group);
    return `<section><h3>${esc(group)}: ${all.filter((x) => x.found).length} of ${all.length}</h3>${all.map((x) => `<p class="${x.found ? 'found' : ''}"><b>${esc(x.found ? x.name : 'Secret')}</b>${esc(x.found ? x.note : x.hint)}</p>`).join('')}</section>`;
  };
  return `<div class="r3-secrets">${[...new Set(list.map((x) => x.group))].map(column).join('')}</div>`;
}

export function createSecrets(onFind) {
  const found = new Set();
  return {
    find(id) {
      if (found.has(id)) return false;
      const s = SECRETS.find((x) => x.id === id);
      if (!s) return false;
      found.add(id); onFind(s, found.size);
      return true;
    },
    has: (id) => found.has(id),
    list: () => SECRETS.map((s) => ({ ...s, found: found.has(s.id) })),
  };
}
