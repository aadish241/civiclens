import { api, session, signIn, signOut, clearSession } from './api.js';
import { queue, evidence } from './officer.js';
import { pages, labels, category, esc, icon, button, overview, configuration } from './views.js';
const $ = (s) => document.querySelector(s);
const modal = $('#modal'),
  content = $('#content');
let days = 30,
  data = null,
  refreshTimer,
  directoryTab = 'wards',
  generation = 0,
  noticeTimer;
const officerPages = { queue: 'Ward work queue', review: 'Classification review' };
function currentPages() { return data?.role === 'official' ? officerPages : pages; }
function page() {
  const requested = location.hash.slice(1);
  return Object.hasOwn(currentPages(), requested) ? requested : Object.keys(currentPages())[0];
}
function notice(message) {
  clearTimeout(noticeTimer);
  $('#notice').textContent = message;
  noticeTimer = setTimeout(() => {
    $('#notice').textContent = '';
  }, 4500);
}
function shell() {
  const current = page();
  const titles = currentPages(), officer = data?.role === 'official';
  document.title = `${titles[current]} · CivicLens`;
  $('#nav').hidden = !data;
  $('#nav').innerHTML = Object.entries(titles)
    .map(
      ([key, name]) =>
        `<a href="#${key}" ${key === current ? 'aria-current="page"' : ''}>${icon(officer ? 'reports' : key)}${name}</a>`,
    )
    .join('');
  $('#crumb').textContent = session() ? titles[current] : 'Staff sign in';
  $('#identity').textContent = data?.officer || data?.admin || 'Municipal staff';
  $('#access').textContent = data ? (officer ? 'Ward officer' : 'City administrator') : session() ? 'Checking access' : 'Signed out';
  $('#initials').textContent = data ? (officer ? 'WO' : 'CA') : 'CL';
  $('#session').hidden = !session();
  $('#refresh').hidden = !data;
}
function render() {
  shell();
  if (!data) return;
  if (data.role === 'official') {
    content.innerHTML = queue(data, page() === 'review');
    return;
  }
  content.innerHTML =
    page() === 'overview' ? overview(data, days) : configuration(page(), data, directoryTab);
}
function signedOut() {
  clearSession();
  clearTimeout(refreshTimer);
  data = null;
  generation++;
  $('#updated').textContent = '';
  shell();
  showSignIn();
}
async function load({ background = false } = {}) {
  const version = ++generation;
  clearTimeout(refreshTimer);
  if (!session()) {
    signedOut();
    return;
  }
  if (!background) {
    data = null;
    shell();
    $('#updated').textContent = '';
    content.innerHTML = '<p class="empty" role="status">Loading city records…</p>';
  }
  try {
    const result = await api('workspace?days=' + days);
    if (version !== generation) return;
    data = result;
    $('#updated').textContent = 'Updated ' + new Date().toLocaleTimeString([], { hour:'2-digit', minute:'2-digit' });
    render();
  } catch (err) {
    if (version !== generation) return;
    if (!session() || [401, 403].includes(err.status)) {
      if (modal.open) modal.close();
      signedOut();
      content.querySelector('.error').textContent = err.message;
    } else {
      data = null;
      shell();
      $('#updated').textContent = '';
      content.innerHTML = `<section class="panel"><h2>City records unavailable</h2><p class="hint">${esc(err.message)}</p>${button('refresh', 'Try again')}</section>`;
    }
  } finally {
    if (version === generation && session()) refreshTimer = setTimeout(refreshVisible, 30000);
  }
}
function refreshVisible(){
  if(session() && !document.hidden && !modal.open) load({background: true});
}
function showDialog(title, body) {
  $('#modal-content').innerHTML =
    `<div class="section-head"><h2 id="dialog-title">${esc(title)}</h2><button class="close" aria-label="Close dialog" type="button">×</button></div>${body}`;
  modal.setAttribute('aria-labelledby', 'dialog-title');
  $('#modal-content .close').onclick = () => modal.close();
  if (!modal.open) modal.showModal();
}
function form(title, fields, label, onSave, success) {
  showDialog(
    title,
    `<form class="form">${fields}<p class="error" role="alert"></p><div class="actions"><button type="button" class="secondary cancel">Cancel</button><button type="submit" class="primary">${esc(label)}</button></div></form>`,
  );
  const el = $('#modal form');
  el.querySelector('.cancel').onclick = () => modal.close();
  el.onsubmit = async (ev) => {
    ev.preventDefault();
    const save = el.querySelector('[type=submit]');
    if (save.disabled) return;
    save.disabled = true;
    el.querySelector('.error').textContent = '';
    try {
      await onSave(Object.fromEntries(new FormData(el)));
      modal.close();
      notice(success);
    } catch (err) {
      if (!session() && data) {
        signedOut();
        modal.close();
        notice('Sign in again to continue.');
        return;
      }
      // Authorization failures during sign-in still belong in the sign-in dialog.
      if (modal.open && el.isConnected) el.querySelector('.error').textContent = err.message;
      else notice(err.message);
    } finally {
      save.disabled = false;
    }
  };
}
function field(label, control) {
  return `<label class="field">${esc(label)}${control}</label>`;
}
function input(name, value = '', extra = '') {
  return `<input required name="${name}" value="${esc(value)}" ${extra}>`;
}
function options(values, current) {
  return values
    .map(
      ([val, label]) =>
        `<option value="${esc(val)}" ${val === current ? 'selected' : ''}>${esc(label)}</option>`,
    )
    .join('');
}
function select(name, values, current) {
  return `<select name="${name}" required>${options(values, current)}</select>`;
}
function showSignIn() {
  content.innerHTML = `<section class="panel login-panel"><h1>Municipal staff sign in</h1>
    <p class="hint">Use your CivicLens officer or city administrator account.</p>
    <form class="form">${field('Email',input('email','','type="email" autocomplete="username"'))}
    ${field('Password',input('password','','type="password" autocomplete="current-password"'))}
    <p class="error" role="alert"></p><button class="primary" type="submit">Sign in</button></form></section>`;
  const form = content.querySelector('form');
  form.onsubmit = async event => {
    event.preventDefault();
    const submit = form.querySelector('button');
    if (submit.disabled) return;
    submit.disabled = true;
    form.querySelector('.error').textContent = '';
    try {
      const values = new FormData(form);
      await signIn(values.get('email').trim(), values.get('password'));
      form.reset();
      await load();
    } catch (err) {
      form.querySelector('.error').textContent = err.message;
    } finally {
      submit.disabled = false;
    }
  };
}
async function save(path, method, body) {
  await api(path, method, body);
  await load();
}
function editRecord(kind, id) {
  if (!data) return;
  const record = id ? data[kind].find((r) => r.id === id) : {};
  if (!record) return;
  const names = {
    departments: 'department',
    wards: 'ward',
    routing: 'routing rule',
    sla: 'SLA target',
  };
  let fields = '';
  if (kind === 'departments' || kind === 'wards')
    fields += field('Name', input('name', record.name, 'maxlength="120"'));
  if (kind === 'wards') {
    fields +=
      field('Ward code', input('code', record.code, 'maxlength="30"')) +
      field(
        'Boundary · GeoJSON Polygon',
        `<textarea name="boundary" required spellcheck="false" placeholder='{"type":"Polygon","coordinates":[…]}'>${esc(record.boundary ? JSON.stringify(record.boundary) : '')}</textarea>`,
      ) +
      '<p class="muted">Use longitude, latitude pairs. Close each ring by repeating its first point.</p>';
  }
  if (kind === 'routing') {
    if (id)
      fields += `<p>${category(record.category)} · ${esc(data.wards.find((w) => w.id === record.ward_id)?.name || 'City default')}</p>`;
    else
      fields +=
        field('Category', select('category', Object.entries(labels))) +
        field(
          'Ward',
          select(
            'ward_id',
            data.wards.map((w) => [w.id, w.name]),
          ),
        );
    fields += field(
      'Destination department',
      select(
        'department_id',
        data.departments.map((d) => [d.id, d.name]),
        record.department_id,
      ),
    );
  }
  if (kind === 'sla')
    fields +=
      `<p>${category(record.category)} · ${esc(record.severity)} severity</p>` +
      field(
        'Resolution target (hours)',
        input('resolution_hours', record.resolution_hours, 'type="number" min="1" max="2147483647" step="1"'),
      );
  form(
    `${id ? 'Edit' : 'Add'} ${names[kind]}`,
    fields,
    'Save changes',
    async (v) => {
      if (kind === 'wards')
        try {
          v.boundary = JSON.parse(v.boundary);
        } catch {
          throw new Error('Enter a valid GeoJSON Polygon.');
        }
      if (kind === 'sla') v.resolution_hours = Number(v.resolution_hours);
      if (kind === 'routing' && id)
        Object.assign(v, { category: record.category, ward_id: record.ward_id });
      await save(kind + (id ? '/' + id : ''), id ? 'PUT' : 'POST', v);
    },
    'Changes saved.',
  );
}
async function inspectCluster(id) {
  const cluster = data.clusters.find((c) => c.id === id);
  if (!cluster) return;
  showDialog('Cluster review', '<p class="empty">Loading linked reports…</p>');
  const view = $('#modal-content').firstChild;
  let reports;
  try {
    reports = await api(`clusters/${id}/reports`);
  } catch (err) {
    if (modal.open && view === $('#modal-content').firstChild)
      showDialog('Cluster review', `<p class="error">${esc(err.message)}</p>`);
    return;
  }
  if (!modal.open || view !== $('#modal-content').firstChild) return;
  const info = `<p class="hint">${esc(cluster.description || 'Flagged reports')} · ${esc(cluster.status)}</p><ul class="review-reports">${reports.map((r) => `<li>${evidence(r.photo_url, 'Report ' + r.id.slice(0,8))}<strong>${esc(r.id.slice(0, 8))}</strong> · ${category(r.category)} · ${esc(r.status)}${r.description ? `<br>${esc(r.description)}` : ''}</li>`).join('')}</ul>`;
  if (cluster.status !== 'flagged') {
    showDialog('Cluster review', info);
    return;
  }
  const choices = [
    ['review', 'Mark reviewed'],
    ['dismiss', 'Dismiss flag'],
  ];
  if (reports.length) choices.push(['suspend', 'Suspend reporting by the selected reporter']);
  if (reports.length > 1 && cluster.kind !== 'burst') choices.push(['merge', 'Merge all reports into the selected report']);
  form(
    'Cluster review',
    info +
      field('Decision', select('action', choices)) +
      `<div id="member" hidden>${field(
        'Selected report',
        select(
          'complaint_id',
          reports.map((r) => [r.id, `${r.id.slice(0, 8)} · ${r.description || r.category}`]),
        ),
      )}</div>` +
      '<p id="decision-note" class="muted"></p>',
    'Review decision',
    async (v) => {
      const needsMember = ['merge', 'suspend'].includes(v.action);
      const decision = choices.find(([action]) => action === v.action)[1];
      // Present the irreversible decision separately from the initial selection.
      if (
        !window.confirm(
          `${decision}${needsMember ? ' (' + v.complaint_id.slice(0, 8) + ')' : ''}? This will finish the cluster review.`,
        )
      ) {
        throw new Error('Decision cancelled.');
      }
      await save(`clusters/${id}/review`, 'POST', {
        action: v.action,
        complaint_id: needsMember ? v.complaint_id : null,
      });
    },
    'Cluster review recorded.',
  );
  const decision = $('#modal select[name=action]');
  decision.onchange = () => {
    $('#member').hidden = !['suspend', 'merge'].includes(decision.value);
    $('#member select').disabled = $('#member').hidden;
    $('#decision-note').textContent =
      decision.value === 'merge'
        ? 'Other reports will be linked to the selected report and closed.'
        : decision.value === 'suspend'
          ? 'The reporter will lose access to filing reports and upvoting.'
          : '';
  };
  decision.onchange();
}
$('#session').onclick = async () => {
  const logout = signOut();
  signedOut();
  try {
    await logout;
  } catch {
    notice('Signed out on this device.');
  }
};
$('#refresh').onclick = () => load();
document.addEventListener('visibilitychange', refreshVisible);
content.addEventListener('click', (ev) => {
  const target = ev.target.closest('[data-action]');
  if (!target) return;
  const { action, id } = target.dataset;
  if (action === 'refresh') return load();
  if (action === 'check-classifier' && data?.role === 'admin') {
    target.disabled = true;
    target.textContent = 'Checking classifier…';
    api('diagnostics/classifier', 'POST').then(result => {
      if (session() && data?.role === 'admin') showDialog('Classifier check',
        `<p>The server classified the demo pothole photo as <strong>${esc(category(result.category))}</strong> using ${esc(result.model)}.</p><p>${esc(result.ai_description || '')}</p>`);
    }).catch(err => {
      if (session() && data?.role === 'admin') showDialog('Classifier check', `<p class="error">${esc(err.message)}</p>`);
    }).finally(() => { target.disabled = false; target.textContent = 'Check classifier'; });
    return;
  }
  if (action === 'assign-area' && data?.role === 'admin') {
    const ward = data.wards.find(w => w.id === id);
    return form('Assign area officer', field(ward.name, select('officer_id',
      data.officers.map(o => [o.id, o.display_name]), ward.area_officer_id)),
      'Save assignment', values => save('wards/' + id + '/officer', 'PUT', values), 'Officer assigned.');
  }
  if (action.startsWith('officer-') && data?.role === 'official') {
    const op = action.slice(8);
    const path = 'officer/tickets/' + id;
    const fields = {
      start: field('Field worker or crew', input('worker', '', 'maxlength="120"')),
      review: field('Confirmed category', select('category', Object.entries(labels))) +
        field('Severity', select('severity', ['low','medium','high'].map(v => [v,v]))),
      resolve: field('Repair photo', '<input required type="file" name="resolution_photo" accept="image/jpeg,image/png,image/webp">') +
        field('Work completed', '<textarea required maxlength="2000" name="resolution_notes"></textarea>'),
      dismiss: field('Reason for dismissal', '<textarea required maxlength="2000" name="notes"></textarea>'),
    };
    const titles = {start:'Assign worker',review:'Confirm classification',resolve:'Submit resolution',dismiss:'Dismiss report'};
    return form(titles[op], fields[op], titles[op], async values => {
      if (op === 'resolve') {
        const upload = new FormData();
        for (const [key, value] of Object.entries(values)) upload.append(key, value);
        await save(path + '/resolve', 'POST', upload);
      } else await save(path + '/action', 'POST', { action: op, ...values });
    }, 'Ticket updated.');
  }
  if (action === 'directory-tab') {
    directoryTab = id;
    render();
    return;
  }
  if (action === 'cluster') return inspectCluster(id);
  if (action === 'remove-routing' && data) {
    form(
      'Remove ward override',
      '<p>This ward will use the city-wide rule for this category.</p>',
      'Remove override',
      () => save('routing/' + id, 'DELETE'),
      'Ward override removed.',
    );
    return;
  }
  if (action.startsWith('edit-') || action.startsWith('add-')) editRecord(action.split('-')[1], id);
});
content.addEventListener('change', (ev) => {
  if (ev.target.id === 'days') {
    days = Number(ev.target.value);
    load();
  }
});
window.addEventListener('hashchange', render);
modal.addEventListener('close', () => {
  if (!modal.open) $('#modal-content').replaceChildren();
  if (session() && data) {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refreshVisible, 30000);
  }
});
load();
