import { category, esc, heading, button } from './views.js';

const deadlineFormat = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
});

export function evidence(url, label) {
  if (!url) return '';
  try {
    const link = new URL(url);
    if (!['https:', 'http:'].includes(link.protocol)) return '';
    return `<a class="evidence" href="${esc(link.href)}" target="_blank" rel="noopener noreferrer">
      <img loading="lazy" referrerpolicy="no-referrer" src="${esc(link.href)}" alt="${esc(label)}"></a>`;
  } catch { return ''; }
}

export function queue(data, review) {
  const reports = data.reports.filter(r => (r.status === 'Low-Confidence') === review);
  const area = data.wards.map(w => w.name).join(', ') || 'No ward assigned';
  const cards = reports.map(r => {
    const ward = data.wards.find(w => w.id === r.ward_id);
    const due = r.sla_deadline ? deadlineFormat.format(new Date(r.sla_deadline)) : 'Awaiting review';
    return `<article class="panel officer-report">
      ${evidence(r.photo_url, 'Submitted issue')}
      <div><div class="ticket-line"><small>#${esc(r.id.slice(0,8))}</small>
      <span class="tag grey" data-status="${esc(r.status)}">${esc(r.status)}</span></div>
      <h2>${category(r.category)}</h2><p>${esc(r.description || 'No citizen note')}</p>
      <p class="hint">${esc(ward?.name)} · ${esc(r.departments?.name || 'Department pending')}</p>
      <p class="hint">Deadline · ${esc(due)}${r.field_worker ? ' · Worker · ' + esc(r.field_worker) : ''}</p>
      <div class="actions">${controls(r)}</div></div></article>`;
  }).join('');
  return heading(review ? 'Classification review' : 'Ward work queue', area)
    + (cards || '<section class="panel"><p class="empty">No tickets awaiting action in this queue.</p></section>');
}

function controls(r) {
  const action = (key, title) => button('officer-' + key, title, 'secondary', r.id);
  if (r.status === 'Low-Confidence') return action('review', 'Review classification') + action('dismiss', 'Dismiss report');
  if (r.status === 'In Progress') return action('resolve', 'Submit resolution');
  if (r.status === 'Escalated') return (r.field_worker ? '' : action('start', 'Assign worker')) + action('resolve', 'Submit resolution');
  return action('start', 'Assign worker and start');
}
