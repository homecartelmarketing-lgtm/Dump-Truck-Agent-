(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  let state = null;
  let errorsOnly = true;
  let workerFilter = '';
  let leadStatusFilter = 'all';
  let leadSearch = '';

  function esc(v) {
    return String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function toast(msg) {
    const el = document.createElement('div');
    el.className = 'toast';
    el.textContent = msg;
    $('toast-wrap').appendChild(el);
    setTimeout(() => el.remove(), 3500);
  }

  function fmtPhp(v) {
    if (!v) return '';
    const n = Number(String(v).replace(/[^0-9.]/g, ''));
    return Number.isFinite(n) && n > 0 ? '₱' + n.toLocaleString('en-PH') : v;
  }

  function fmtAge(sec) {
    if (sec < 60) return `${sec}s ago`;
    if (sec < 3600) return `${Math.floor(sec / 60)}m ago`;
    return `${Math.floor(sec / 3600)}h ago`;
  }

  async function api(path, opts = {}) {
    const resp = await fetch(path, opts);
    if (resp.status === 401) {
      $('login-overlay').classList.remove('hidden');
      throw new Error('Unauthorized');
    }
    const data = await resp.json();
    if (!resp.ok || data.ok === false) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  function renderWorkers(workers) {
    const box = $('workers-grid');
    if (!workers || !workers.length) {
      box.innerHTML = '<p class="empty">No worker PCs connected yet. Add DUMPTRUCK_HUB_URL &amp; DUMPTRUCK_HUB_TOKEN in your PC .env file.</p>';
      return;
    }
    box.innerHTML = workers.map((w) => {
      const dotCls = !w.online ? 'err' : (w.paused || w.remote_pause ? 'warn' : 'ok');
      const capStr = Number(w.daily_cap) === 0 ? '∞' : String(w.daily_cap ?? 20);
      const pauseBtn = w.remote_pause
        ? `<button type="button" class="btn btn-ok" data-pause-worker="${esc(w.worker_name)}" data-pause-val="0">Resume PC</button>`
        : `<button type="button" class="btn btn-danger" data-pause-worker="${esc(w.worker_name)}" data-pause-val="1">Pause PC</button>`;
      return `<div class="worker-card">
        <div class="worker-top">
          <div class="worker-name"><span class="dot ${dotCls}"></span>${esc(w.worker_name)}</div>
          ${pauseBtn}
        </div>
        <div class="worker-meta">
          <span class="badge ${w.online ? 'ok' : 'err'}">${w.online ? 'Online' : 'Offline'} · ${fmtAge(w.age_seconds || 0)}</span>
          <span class="badge ${w.cdp_online ? 'ok' : 'err'}">Chrome :9227 ${w.cdp_online ? 'OK' : 'Offline'}</span>
          <span class="badge blue">Phase: ${esc(w.phase || 'idle')}</span>
          <span class="badge mono">Today: ${esc(w.engaged_today || 0)} / ${capStr}</span>
          ${w.remote_pause ? '<span class="badge warn">Remote Paused</span>' : ''}
        </div>
        ${w.last_error ? `<div class="err-box"><strong>Last Error:</strong> ${esc(w.last_error)}</div>` : ''}
        ${w.last_log_tail ? `<details><summary class="sub" style="cursor:pointer">View Live Log Tail</summary><pre class="log-box mono">${esc(w.last_log_tail)}</pre></details>` : ''}
      </div>`;
    }).join('');

    box.querySelectorAll('[data-pause-worker]').forEach((btn) => {
      btn.onclick = async () => {
        const wname = btn.getAttribute('data-pause-worker');
        const paused = btn.getAttribute('data-pause-val') === '1';
        try {
          await api('/api/workers/pause', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ worker_name: wname, paused }),
          });
          toast(`${wname}: ${paused ? 'Remote pause sent' : 'Remote resume sent'}`);
          refresh();
        } catch (err) {
          toast(err.message);
        }
      };
    });
  }

  function renderEvents(events) {
    const tb = $('events-tbody');
    if (!events || !events.length) {
      tb.innerHTML = '<tr><td colspan="6" class="empty">No matching events/errors.</td></tr>';
      return;
    }
    tb.innerHTML = events.map((e) => {
      const lvl = (e.level || 'info').toLowerCase();
      const cls = lvl === 'error' || lvl === 'critical' ? 'err' : lvl === 'warn' ? 'warn' : 'blue';
      return `<tr>
        <td class="mono" style="white-space:nowrap">${esc((e.created_at || '').replace('T', ' ').slice(0, 19))}</td>
        <td><strong>${esc(e.worker_name)}</strong></td>
        <td><span class="badge ${cls}">${esc(lvl)}</span> <span class="mono">${esc(e.step || '')}</span></td>
        <td class="mono">${esc(e.error_code || '—')}</td>
        <td>${esc(e.operator_name || '—')}</td>
        <td>${esc(e.message || '')}${e.detail ? `<div class="sub mono">${esc(e.detail)}</div>` : ''}</td>
      </tr>`;
    }).join('');
  }

  function renderLeads(leads) {
    const q = leadSearch.trim().toLowerCase();
    const filtered = (leads || []).filter((r) => {
      if (leadStatusFilter !== 'all' && (r.Outreach_Status || 'Pending') !== leadStatusFilter) return false;
      if (!q) return true;
      return [r.Operator_Name, r.Group_Name, r.Location, r.Phone_Number, r.Truck_Type, r.found_by_worker, r.Post_Snippet]
        .join(' ').toLowerCase().includes(q);
    });
    $('leads-count-sub').textContent = String(filtered.length);
    const tb = $('leads-tbody');
    if (!filtered.length) {
      tb.innerHTML = '<tr><td colspan="7" class="empty">No matching dump truck leads.</td></tr>';
      return;
    }
    tb.innerHTML = filtered.map((r) => {
      const st = r.Outreach_Status || 'Pending';
      const stCls = st === 'Quoted' ? 'ok' : st === 'Contacted' || st === 'Replied' ? 'blue' : st === 'Failed' ? 'err' : 'warn';
      const rates = [
        r.Rate_PHP_Per_Month ? `${fmtPhp(r.Rate_PHP_Per_Month)}/mo` : '',
        r.Rate_PHP_Per_Day ? `${fmtPhp(r.Rate_PHP_Per_Day)}/day` : '',
        r.Rate_PHP_Per_Trip ? `${fmtPhp(r.Rate_PHP_Per_Trip)}/trip` : '',
        r.Rate_PHP_Per_CBM ? `${fmtPhp(r.Rate_PHP_Per_CBM)}/cbm` : '',
      ].filter(Boolean).join('<br>');
      const pg = r.price_grade || {};
      const pgCls = pg.tier === 'tier1_best' ? 'ok' : pg.tier === 'on_target' ? 'blue' : 'warn';
      const pgBadge = pg.label ? `<div style="margin-top:3px"><span class="badge ${pgCls}">${esc(pg.label)}</span></div>` : '';
      const opHtml = r.Post_URL
        ? `<a href="${esc(r.Post_URL)}" target="_blank" rel="noopener">${esc(r.Operator_Name)}</a>`
        : `<strong>${esc(r.Operator_Name)}</strong>`;
      const profMatch = String(r.Author_Profile_URL || '').match(/profile\.php\?id=(\d{6,})/i);
      const chatTid = r.Messenger_Thread_ID || ((st === 'Contacted' || st === 'Replied' || st === 'Quoted' || st === 'Booked') && profMatch ? profMatch[1] : '');
      return `<tr>
        <td class="mono">${esc(r.Rank)}</td>
        <td>
          ${opHtml}
          <div class="sub">${esc(r.Group_Name || 'FB Group')}</div>
          ${r.Phone_Number ? `<div class="mono sub">${esc(r.Phone_Number)}</div>` : ''}
        </td>
        <td><strong>${esc(r.Truck_Capacity_CBM || '≥18')} CBM</strong> ${esc(r.Truck_Type || '10W')}</td>
        <td>${esc(r.Location || '—')}</td>
        <td class="mono">${rates || '<span class="sub">Pending</span>'}${pgBadge}</td>
        <td>
          <span class="badge">${esc(r.found_by_worker || 'local')}</span>
          ${r.contacted_by_worker && r.contacted_by_worker !== r.found_by_worker ? `<div class="sub">DM: ${esc(r.contacted_by_worker)}</div>` : ''}
        </td>
        <td>
          <span class="badge ${stCls}">${esc(st)}</span>
          ${chatTid ? `<a class="badge blue" style="margin-left:4px" target="_blank" rel="noopener" href="https://www.facebook.com/messages/t/${esc(chatTid)}">Open Chat</a>` : ''}
          <div class="sub">C: ${esc(r.Comment_Status || 'Pending')} · DM: ${esc(r.DM_Status || 'Pending')}</div>
        </td>
      </tr>`;
    }).join('');
  }

  function syncWorkerDropdown(workers) {
    const sel = $('filter-worker');
    const cur = sel.value;
    sel.innerHTML = '<option value="">All PCs</option>' +
      (workers || []).map((w) => `<option value="${esc(w.worker_name)}">${esc(w.worker_name)}</option>`).join('');
    sel.value = cur;
  }

  async function refresh() {
    try {
      const qs = new URLSearchParams({
        errors_only: errorsOnly ? '1' : '0',
        worker: workerFilter,
      });
      state = await api(`/api/dashboard?${qs.toString()}`);
      $('login-overlay').classList.add('hidden');
      $('db-backend').textContent = state.db_backend || 'db';
      $('kpi-workers').textContent = `${state.workers_online || 0} / ${state.workers_total || 0}`;
      $('kpi-leads').textContent = String(state.leads_total || 0);
      $('kpi-contacted').textContent = String((state.lead_counts || {}).Contacted || 0);
      $('kpi-quoted').textContent = String((state.lead_counts || {}).Quoted || 0);
      $('kpi-errors').textContent = String(state.errors_recent || 0);
      const fCnt = ((state.lead_counts || {}).Failed || 0) + ((state.lead_counts || {}).Restricted || 0);
      if ($('btn-retry-failed')) {
        $('btn-retry-failed').textContent = fCnt ? `Retry Failed (${fCnt})` : 'Retry Failed Leads';
      }
      $('last-sync').textContent = `Updated ${(state.generated_at || '').replace('T', ' ').slice(11, 19)} UTC`;
      syncWorkerDropdown(state.workers);
      renderWorkers(state.workers);
      renderEvents(state.events);
      renderLeads(state.leads);
    } catch (_) {
      // Login overlay handles 401 cleanly
    }
  }

  function init() {
    const savedTheme = localStorage.getItem('dt_hub_theme') || 'light';
    document.documentElement.setAttribute('data-theme', savedTheme);
    $('btn-theme').onclick = () => {
      const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('dt_hub_theme', next);
    };
    $('btn-refresh').onclick = () => refresh();
    if ($('btn-retry-failed')) {
      $('btn-retry-failed').onclick = async () => {
        try {
          const res = await api('/api/leads/retry-failed', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
          alert(res.message || `Reset ${res.reset_count || 0} failed lead(s) to Pending.`);
          refresh();
        } catch (err) {
          alert(err.message);
        }
      };
    }
    $('btn-errors-only').onclick = () => {
      errorsOnly = true;
      $('btn-errors-only').className = 'btn btn-primary';
      $('btn-all-events').className = 'btn btn-secondary';
      refresh();
    };
    $('btn-all-events').onclick = () => {
      errorsOnly = false;
      $('btn-errors-only').className = 'btn btn-secondary';
      $('btn-all-events').className = 'btn btn-primary';
      refresh();
    };
    $('filter-worker').onchange = (e) => { workerFilter = e.target.value; refresh(); };
    $('lead-search').oninput = (e) => { leadSearch = e.target.value; if (state) renderLeads(state.leads); };
    $('lead-filters').querySelectorAll('.seg-btn').forEach((b) => {
      b.onclick = () => {
        $('lead-filters').querySelectorAll('.seg-btn').forEach((x) => x.classList.remove('active'));
        b.classList.add('active');
        leadStatusFilter = b.getAttribute('data-st') || 'all';
        if (state) renderLeads(state.leads);
      };
    });
    $('login-form').onsubmit = async (e) => {
      e.preventDefault();
      $('login-err').classList.add('hidden');
      try {
        await api('/api/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ password: $('login-password').value }),
        });
        $('login-password').value = '';
        refresh();
      } catch (err) {
        $('login-err').textContent = err.message;
        $('login-err').classList.remove('hidden');
      }
    };
    refresh();
    setInterval(refresh, 15000);
  }

  init();
})();
