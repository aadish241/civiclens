import { formatDate, summarize, dailySeries } from './metrics.js';
const pages = {
  overview: 'Overview',
  directory: 'Wards & departments',
  routing: 'Routing rules',
  sla: 'SLA targets',
  clusters: 'Flagged clusters',
};
const labels = {
  pothole: 'Pothole',
  garbage: 'Garbage',
  water_leak: 'Water leak',
  streetlight: 'Streetlight',
  other: 'Other',
};
const paths = {
  overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  directory: 'M3 8l9-5 9 5z M5 10v8m5-8v8m4-8v8m5-8v8M3 21h18',
  routing: 'M5 20V6m0 7h8a5 5 0 005-5V4m-4 4 4-4 4 4',
  sla: 'M12 4a8.5 8.5 0 100 17 8.5 8.5 0 000-17z M12 8v5l3 2 M9 2h6',
  clusters: 'M12 3l9 4v6c0 4-5 7-9 9-4-2-9-5-9-9V7z M12 8v5m0 3v1',
  reports: 'M6 3h12v18H6z M9 8h6m-6 4h6m-6 4h4',
  open: 'M3 7h7l2 2h9l-2 10H4z',
  check: 'M4 12l5 5L20 6',
  calendar: 'M4 5h16v15H4z M8 3v4m8-4v4M4 10h16',
};
function icon(key) {
  return `<svg aria-hidden="true" class="icon" viewBox="0 0 24 24"><path d="${paths[key]}"/></svg>`;
}
function esc(value) {
  return String(value ?? '').replace(
    /[&<>"']/g,
    (s) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[s],
  );
}
function category(key) {
  return esc(labels[key] || key);
}
function prettyDate(value) {
  return formatDate.format(new Date(value));
}
function showHours(v) {
  return v == null ? '—' : `${Number(v.toFixed(1))} h`;
}
function table(headers, content) {
  return content
    ? `<div class="table-wrap"><table><thead><tr>${headers.map((h) => `<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${content}</tbody></table></div>`
    : '<p class="empty">No records in this view.</p>';
}
function section(title, subtitle, body) {
  return `<section class="panel"><div class="section-head"><div><h2>${esc(title)}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}</div></div>${body}</section>`;
}
function button(action, label, style = 'secondary', id = '') {
  return `<button class="${style}" data-action="${action}" data-id="${esc(id)}">${esc(label)}</button>`;
}
function heading(title, subtitle, actions = '') {
  return `<div class="heading"><div><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div><div class="actions">${actions}</div></div>`;
}
function tag(text, tone = 'grey') {
  return `<span class="tag ${tone}">${esc(text)}</span>`;
}
function edit(kind, row) {
  return button(`edit-${kind}`, 'Edit', 'action', row.id);
}
const receivedTime = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
});
function recentReports(data) {
  const wards = new Map(data.wards.map(ward => [ward.id, ward.name]));
  const latest = data.reports.slice(-10).reverse();
  return section('Latest complaints', 'Most recently submitted in the selected period · India Standard Time',
    table(['Report ID', 'Received', 'Category', 'Ward', 'Status'], latest.map(report =>
      `<tr><td title="${esc(report.id)}">${esc(report.id.slice(0,8))}</td>
       <td>${esc(receivedTime.format(new Date(report.created_at)))}</td><td>${category(report.category)}</td>
       <td>${esc(wards.get(report.ward_id) || 'Unassigned')}</td><td><span class="tag grey" data-status="${esc(report.status)}">${esc(report.status)}</span></td></tr>`
    ).join('')));
}
function renderTrend(series) {
  const width = 620,
    height = 208,
    x0 = 34,
    x1 = 607,
    y0 = 16,
    y1 = 172;
  const max = Math.max(4, ...series.map((d) => d.count));
  const step = Math.max(1, Math.ceil(max / 4)),
    limit = step * 4;
  const point = (d, i) => [
    x0 + ((x1 - x0) * i) / Math.max(1, series.length - 1),
    y1 - ((y1 - y0) * d.count) / limit,
  ];
  const points = series.map(point);
  const line = points.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join(' ');
  const ticks = Array.from({ length: 5 }, (_, i) => {
    const y = y1 - ((y1 - y0) * i) / 4;
    return `<line x1="${x0}" x2="${x1}" y1="${y}" y2="${y}"/><text x="${x0 - 7}" y="${y + 4}" text-anchor="end">${i * step}</text>`;
  }).join('');
  const labels = [0, 0.25, 0.5, 0.75, 1]
    .map((fraction, i) => {
      const index = Math.round(fraction * (series.length - 1));
      return `<text x="${points[index][0]}" y="199" text-anchor="${i === 0 ? 'start' : i === 4 ? 'end' : 'middle'}">${prettyDate(series[index].date)}</text>`;
    })
    .join('');
  return `<svg class="trend" viewBox="0 0 ${width} ${height}" role="img" aria-label="Daily report volume, ${prettyDate(series[0].date)} to ${prettyDate(series.at(-1).date)}, peak ${Math.max(...series.map((s) => s.count))} reports.">
  <defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="var(--primary)" stop-opacity=".38"/><stop offset="100%" stop-color="var(--primary)" stop-opacity=".02"/></linearGradient></defs>
  ${ticks}<path fill="url(#area)" d="${line} L${x1} ${y1} L${x0} ${y1} Z"/><path d="${line}" fill="none" stroke="var(--primary)" stroke-width="3" stroke-linejoin="round"/>${labels}
  ${points.map(([x, y], i) => `<circle cx="${x}" cy="${y}" r="5" fill="transparent"><title>${prettyDate(series[i].date)} · ${series[i].count} reports</title></circle>`).join('')}</svg>`;
}
function overview(data, days) {
  const all = summarize(data.reports);
  const stats = [
    ['Reports received', all.count, 'Filed in this period', 'reports'],
    ['Open reports', all.open, 'Awaiting closure or resolution', 'open'],
    [
      'SLA compliance',
      all.compliance === null ? '—' : `${all.compliance}%`,
      `${all.onTime} of ${all.eligible} eligible on time`,
      'check',
    ],
    ['Avg. resolution', showHours(all.hours), `${all.resolved} resolved reports`, 'sla'],
  ];
  const tiles = stats
    .map(
      ([label, val, detail, key]) =>
        `<div class="tile"><div class="tile-label">${label}<span class="tile-icon">${icon(key)}</span></div><strong>${val}</strong><small>${detail}</small></div>`,
    )
    .join('');
  const groups = new Map(data.departments.map((d) => [d.id, { name: d.name, items: [] }]));
  for (const r of data.reports) {
    if (!groups.has(r.department_id))
      groups.set(r.department_id, {
        name: r.department_id ? 'Unknown department' : 'Unassigned',
        items: [],
      });
    groups.get(r.department_id).items.push(r);
  }
  const departments = [...groups.values()]
    .map((d) => ({ name: d.name, ...summarize(d.items) }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
  const series = dailySeries(data.reports, data.today, days);
  const workload = [...departments]
    .sort((a, b) => b.open - a.open || a.name.localeCompare(b.name))
    .slice(0, 5);
  const ranking = workload
    .map(
      (d) =>
        `<div class="load-item"><div><span>${esc(d.name)}</span><strong>${d.open}</strong></div><div class="track"><span style="width:${(100 * d.open) / Math.max(1, workload[0].open)}%"></span></div></div>`,
    )
    .join('');
  const dateSelector = `<label class="period">${icon('calendar')}<select aria-label="Reporting period" id="days">${[7, 30, 90].map((n) => `<option value="${n}" ${n === days ? 'selected' : ''}>Last ${n} days</option>`).join('')}</select></label>`;
  return (
    heading(
      'City overview',
      'Complaint activity and service performance across Patiala.',
      button('check-classifier', 'Check classifier') + dateSelector,
    ) +
    `<div class="tiles">${tiles}</div><div class="charts">` +
    section(
      'Complaint activity',
      'Reports received each day',
      renderTrend(series) +
        `<div class="chart-foot"><span class="key">Reports received</span><span>India Standard Time</span></div>`,
    ) +
    section(
      'Department workload',
      'Top departments by open reports',
      `<div class="load-list">${ranking || '<p class="empty">No departments yet.</p>'}</div>`,
    ) +
    `</div>` +
    recentReports(data) +
    section(
      'Department performance',
      `Reports filed in the last ${days} days`,
      table(
        ['Department', 'Reports', 'Open', 'Resolved', 'Avg. resolution', 'Within SLA'],
        departments
          .map(
            (d) =>
              `<tr><td>${esc(d.name)}</td><td>${d.count}</td><td>${d.open}</td><td>${d.resolved}</td><td>${showHours(d.hours)}</td><td>${d.compliance === null ? '—' : tag(d.compliance + '%', d.compliance < 75 ? 'warn' : '')}</td></tr>`,
          )
          .join(''),
      ),
    )
  );
}
function configuration(page, data, tab) {
  const dep = (id) => esc(data.departments.find((d) => d.id === id)?.name || 'Unknown department');
  const ward = (id) => esc(data.wards.find((w) => w.id === id)?.name || 'Unknown ward');
  const actions = (kind, label) => button('add-' + kind, label, 'primary');
  if (page === 'directory') {
    const isWard = tab === 'wards',
      kind = isWard ? 'wards' : 'departments';
    const headers = isWard ? ['Code', 'Ward', 'Area officer'] : ['Department'];
    headers.push('Actions');
    const tabs = ['wards', 'departments']
      .map(
        (t) =>
          `<button class="quiet" data-action="directory-tab" data-id="${t}" aria-pressed="${t === tab}">${t === 'wards' ? 'Wards' : 'Departments'}</button>`,
      )
      .join('');
    return (
      heading(
        pages[page],
        'Manage municipal boundaries and service departments.',
        actions(kind, isWard ? 'Add ward' : 'Add department'),
      ) +
      `<div class="filters">${tabs}</div>` +
      section(
        isWard ? 'Municipal wards' : 'City departments',
        '',
        table(
          headers,
          data[kind]
            .map(
              (row) =>
                `<tr>${isWard ? `<td>${esc(row.code)}</td>` : ''}<td>${esc(row.name)}</td>
                ${isWard ? `<td>${esc(data.officers.find(o => o.id === row.area_officer_id)?.display_name || 'Unassigned')}</td>` : ''}
                <td>${edit(kind, row)} ${isWard && data.officers.length ? button('assign-area', 'Assign officer', 'action', row.id) : ''}</td></tr>`,
            )
            .join(''),
        ),
      )
    );
  }
  if (page === 'routing')
    return (
      heading(
        pages[page],
        'Choose which department receives each category of complaint.',
        actions('routing', 'Add ward override'),
      ) +
      section(
        'Assignment rules',
        'Ward-specific rules take priority over city defaults.',
        table(
          ['Category', 'Scope', 'Department', 'Actions'],
          data.routing
            .map(
              (r) =>
                `<tr><td>${category(r.category)}</td><td>${r.ward_id ? ward(r.ward_id) : tag('City default')}</td><td>${dep(r.department_id)}</td><td>${edit('routing', r)} ${r.ward_id ? button('remove-routing', 'Remove', 'action', r.id) : ''}</td></tr>`,
            )
            .join(''),
        ),
      )
    );
  if (page === 'sla')
    return (
      heading(pages[page], 'Set the time departments have to resolve newly routed complaints.') +
      section(
        'Resolution targets',
        'Hours from assignment, by category and severity.',
        table(
          ['Category', 'Severity', 'Target', 'Actions'],
          [...data.sla]
            .sort(
              (a, b) =>
                a.category.localeCompare(b.category) ||
                ['low', 'medium', 'high'].indexOf(a.severity) -
                  ['low', 'medium', 'high'].indexOf(b.severity),
            )
            .map(
              (r) =>
                `<tr><td>${category(r.category)}</td><td>${tag(r.severity, r.severity === 'high' ? 'warn' : 'grey')}</td><td>${esc(r.resolution_hours)} h</td><td>${edit('sla', r)}</td></tr>`,
            )
            .join(''),
        ),
      )
    );
  return (
    heading(pages.clusters, 'Inspect related complaints and record a moderation decision.') +
    section(
      'Review queue',
      'Flagged groups and previous decisions.',
      table(
        ['Cluster', 'Reports', 'Flagged', 'Status', 'Details'],
        data.clusters
          .map(
            (c) =>
              `<tr><td>${esc(c.description || c.id)}</td><td>${c.complaint_ids.length}</td><td>${prettyDate(c.created_at)}</td><td>${tag(c.status, c.status === 'flagged' ? 'warn' : 'grey')}</td><td>${button('cluster', 'Inspect', 'action', c.id)}</td></tr>`,
          )
          .join(''),
      ),
    )
  );
}
export { pages, labels, category, esc, icon, heading, button, overview, configuration, prettyDate };
