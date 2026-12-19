const $ = id => document.getElementById(id);
const paths = {
  play: 'M6 4.7Q6 2 8.5 3.5L20 10.6Q22 12 20 13.4L8.5 20.5Q6 22 6 19.3Z',
  pause: 'M5 4H10V20H5ZM14 4H19V20H14Z',
  edit: 'M15 5l4 4M4 20l5-1L21 7q1-1 0-2l-2-2q-1-1-2 0L5 15z',
  lock: 'M7 10V7a5 5 0 0 1 10 0v3M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2ZM12 14v3',
  down: 'M6 9l6 6 6-6', close: 'M5 5l14 14M5 19L19 5', plus: 'M12 4v16M4 12h16',
  info: 'M22 12A10 10 0 1 1 2 12a10 10 0 1 1 20 0M12 11v5m0-9v.4',
  keys: 'M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2M6 9h.2M10 9h.2M14 9h.2M18 9h.2M6 12h.2M10 12h.2M14 12h.2M18 12h.2M8 15h8',
  userPlus: 'M15 20v-1a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v1M12.5 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M19 7v7m-3.5-3.5h7',
  volume: 'M11 4 5.5 9H2v6h3.5l5.5 5ZM15 8.5a5 5 0 0 1 0 7M18 5a9.5 9.5 0 0 1 0 14',
  quiet: 'M11 4 5.5 9H2v6h3.5l5.5 5ZM16 9l6 6m0-6-6 6',
  back: 'M8 2 4 6l4 4M4 6h9a8 8 0 1 1-7.5 11',
  forward: 'M16 2l4 4-4 4M20 6h-9a8 8 0 1 0 7.5 11',
  cc: 'M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2M10 10c-4-3-5 7 0 4M17 10c-4-3-5 7 0 4',
  theater: 'M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2M3 16h18',
  full: 'M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5',
  shrink: 'M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5',
  folder: 'M3 17V6q0-2 2-2h5l2 3h7q2 0 2 2v2M3 18l2-7h17l-2 8q-.3 1-2 1H5q-2 0-2-2Z',
  sliders: 'M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
  micOff: 'M3 3l18 18M9 9v2a3 3 0 0 0 4.6 2.5M9 5a3 3 0 0 1 6 0v5m4 0a8 8 0 0 1-.7 4M5 10v1a7 7 0 0 0 11.6 5.3M12 18v4m-3 0h6',
  mic: 'M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0ZM5 10v1a7 7 0 0 0 14 0v-1M12 18v4M9 22h6',
  phones: 'M3 16v-4a9 9 0 0 1 18 0v4M3 14h4q1 0 1 1v5H5q-2 0-2-2zM21 14h-4q-1 0-1 1v5h3q2 0 2-2z',
  phonesOff: 'M3 3l18 18M3 16v-4q0-4 2.5-6M9 3.5A9 9 0 0 1 21 12v4M3 14h4q1 0 1 1v5H5q-2 0-2-2zM21 14h-3M16 16v4h3',
  crown: 'M2 6l5.6 4L12 3l4.4 7L22 6l-3 12H5ZM6 21h12',
  send: 'M21 3 3 10q-2 1 .5 2l7 2 2 7q.6 2 1.7 0L21 3ZM10.5 14 21 3',
  copy: 'M9 8h10q2 0 2 2v9q0 2-2 2H9q-2 0-2-2v-9q0-2 2-2M16 5V4q0-1-2-1H5q-2 0-2 2v9q0 2 1 2h1',
  upload: 'M12 16V3M7 8l5-5 5 5M3 15v4q0 2 2 2h14q2 0 2-2v-4'
};
function icon(key) {
  const solid = ['play','pause'].includes(key);
  const number = ['back','forward'].includes(key) ? '<text x="12" y="16.8" fill="currentColor" stroke="none" font-size="8.5" font-weight="800" text-anchor="middle">10</text>' : '';
  return `<svg aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" fill="${solid?'currentColor':'none'}" stroke-width="${solid?1:1.9}" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[key]}"/>${number}</svg>`;
}
function glyph(el,key,label) {
  el.innerHTML = icon(key);
  if (label) { el.title = label; el.setAttribute('aria-label', label); }
}
document.querySelectorAll('[data-icon]').forEach(e => glyph(e,e.dataset.icon,e.getAttribute('aria-label')));
const colors = ['#ffc174','#b2bafb','#85d8bd','#fa998c','#a0d4f7','#ee9bc7'];
function face(i) {
  const color = colors[i] || colors[0];
  const eyes = ['<path d="M14 23l4 1-4 1M30 23l-4 1 4 1"/>','<circle cx="16" cy="24" r="1.7" fill="currentColor"/><circle cx="28" cy="24" r="1.7" fill="currentColor"/>','<path d="M14 24q2-4 4 0M26 24q2-4 4 0"/>'];
  return `<svg viewBox="0 0 44 44" class="face" aria-hidden="true" style="background:${color}"><path d="M5 46V14q0-4 4-2l7 5q6-2 12 0l7-5q4-2 4 2v32" fill="#25232a"/><g stroke="${color}" color="${color}" stroke-width="1.7" fill="none" stroke-linecap="round" stroke-linejoin="round">${eyes[(i+1)%3]}<path d="M18 29q2 3 4 0 2 3 4 0"/></g><path fill="#fd9375" d="M20 26h4l-2 2z"/></svg>`;
}
