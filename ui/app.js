(() => {
  'use strict';

  let latestState = null;
  let activeFilter = 'all';
  let searchQuery = '';

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function showToast(message, isError = false) {
    const region = $('toast-region');
    const el = document.createElement('div');
    el.className = 'toast' + (isError ? ' error' : '');
    el.textContent = message;
    region.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function initTheme() {
    const saved = localStorage.getItem('dumptruck_ui_theme') || 'light';
    document.documentElement.setAttribute('data-theme', saved);
    $('btn-theme').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme') || 'light';
      const next = cur === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('dumptruck_ui_theme', next);
    });
  }

  function formatManilaClock(dateObj) {
    return new Intl.DateTimeFormat('en-PH', {
      timeZone: 'Asia/Manila',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: true,
    }).format(dateObj);
  }

  function formatCountdown(isoString) {
    if (!isoString) return 'Not scheduled';
    const targetMs = Date.parse(isoString);
    if (Number.isNaN(targetMs)) return '—';
    const diffSec = Math.floor((targetMs - Date.now()) / 1000);
    if (diffSec <= 0) return 'Due now';
    const hrs = Math.floor(diffSec / 3600);
    const mins = Math.floor((diffSec % 3600) / 60);
    if (hrs > 0) return `in ${hrs}h ${String(mins).padStart(2, '0')}m`;
    return `in ${mins}m ${String(diffSec % 60).padStart(2, '0')}s`;
  }

  function initTimeline() {
    const startH = 9;
    const endH = 20;
    const spanMin = (endH - startH) * 60;
    const pct = (h, m = 0) => (((h - startH) * 60 + m) / spanMin) * 100;

    const ticks = $('timeline-ticks');
    const frag = document.createDocumentFragment();
    for (let h = 9; h <= 19; h++) {
      const el = document.createElement('span');
      el.className = 't-tick autopilot';
      el.style.left = `${pct(h, 10)}%`;
      el.title = `Autopilot · ${h}:10`;
      frag.appendChild(el);
    }
    for (let h = 9; h <= 20; h++) {
      for (const m of [5, 25, 45]) {
        if (h === 20 && m > 5) continue;
        const el = document.createElement('span');
        el.className = 't-tick inbox';
        el.style.left = `${pct(h, m)}%`;
        el.title = `Messenger Watch · ${h}:${String(m).padStart(2, '0')}`;
        frag.appendChild(el);
      }
    }
    const learn = document.createElement('span');
    learn.className = 't-tick learn';
    learn.style.left = `${pct(19, 15)}%`;
    learn.title = 'Hermes Daily Digest · 19:15';
    frag.appendChild(learn);
    ticks.appendChild(frag);

    const axis = $('timeline-axis');
    for (const h of [9, 11, 13, 15, 17, 19, 20]) {
      const sp = document.createElement('span');
      sp.textContent = `${h}:00`;
      axis.appendChild(sp);
    }
  }

  function updateClockAndNeedle() {
    const now = new Date();
    $('manila-clock').textContent = formatManilaClock(now);
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Asia/Manila',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(now).split(':');
    const mins = parseInt(parts[0], 10) * 60 + parseInt(parts[1], 10);
    const pct = Math.max(0, Math.min(100, ((mins - 9 * 60) / (11 * 60)) * 100));
    $('timeline-needle').style.left = `${pct}%`;
  }

  async function apiPost(path, payload = {}) {
    const resp = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok || data.ok === false) {
      throw new Error(data.error || data.message || `HTTP ${resp.status}`);
    }
    return data;
  }

  function formatPhp(v) {
    if (!v) return '';
    const n = Number(String(v).replace(/[^0-9.]/g, ''));
    return Number.isFinite(n) && n > 0 ? '₱' + n.toLocaleString('en-PH') : v;
  }

  function renderLeads(leads) {
    const tbody = $('leads-tbody');
    const q = searchQuery.trim().toLowerCase();
    const filtered = (leads || []).filter((r) => {
      if (activeFilter !== 'all' && (r.Outreach_Status || 'Pending') !== activeFilter) return false;
      if (!q) return true;
      return [r.Operator_Name, r.Group_Name, r.Location, r.Truck_Type, r.Post_Snippet]
        .join(' ')
        .toLowerCase()
        .includes(q);
    });

    if (!filtered.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty-msg">No matching 18 CBM dump truck leads.</td></tr>';
      return;
    }

    tbody.innerHTML = filtered.map((r) => {
      const rates = [
        r.Rate_PHP_Per_Month ? `${formatPhp(r.Rate_PHP_Per_Month)}/mo` : '',
        r.Rate_PHP_Per_Day ? `${formatPhp(r.Rate_PHP_Per_Day)}/day` : '',
        r.Rate_PHP_Per_Trip ? `${formatPhp(r.Rate_PHP_Per_Trip)}/trip` : '',
        r.Rate_PHP_Per_CBM ? `${formatPhp(r.Rate_PHP_Per_CBM)}/cbm` : '',
      ].filter(Boolean).join('<br>');

      const st = r.Outreach_Status || 'Pending';
      const stCls = st === 'Quoted' ? 'green' : st === 'Contacted' || st === 'Replied' ? 'blue' : 'amber';
      const postLink = r.Post_URL
        ? `<a href="${escapeHtml(r.Post_URL)}" target="_blank" rel="noopener">${escapeHtml(r.Operator_Name)}</a>`
        : `<strong>${escapeHtml(r.Operator_Name)}</strong>`;

      const pg = r.price_grade || {};
      const pgCls = pg.tier === 'tier1_best' ? 'green' : pg.tier === 'on_target' ? 'blue' : pg.tier === 'negotiate' ? 'amber' : '';
      const pgBadge = pg.label && pg.tier !== 'pending'
        ? `<div style="margin-top:4px"><span class="badge ${pgCls}">${escapeHtml(pg.label)}</span></div>`
        : '';

      const profIdMatch = String(r.Author_Profile_URL || '').match(/profile\.php\?id=(\d{6,})/i);
      const chatTid = r.Messenger_Thread_ID || ((st === 'Contacted' || st === 'Replied' || st === 'Quoted' || st === 'Booked') && profIdMatch ? profIdMatch[1] : '');
      const viaMatch = String(r.Notes || '').match(/\[via ([^\]]+)\]/);
      const viaBadge = viaMatch ? `<span class="badge" style="margin-left:4px">via ${escapeHtml(viaMatch[1])}</span>` : '';

      return `<tr>
        <td class="mono">${escapeHtml(r.Rank)}</td>
        <td>
          ${postLink}
          <div style="font-size:11.5px;color:var(--muted)">${escapeHtml(r.Group_Name || 'FB Group')}</div>
          ${r.Phone_Number ? `<div class="mono" style="font-size:11px">${escapeHtml(r.Phone_Number)}</div>` : ''}
        </td>
        <td>
          <strong>${escapeHtml(r.Truck_Capacity_CBM || '≥18')} CBM</strong> ${escapeHtml(r.Truck_Type || '10W')}
          ${r.Unit_Count ? `<div style="font-size:11.5px;color:var(--muted)">${escapeHtml(r.Unit_Count)} units</div>` : ''}
        </td>
        <td>${escapeHtml(r.Location || '—')}</td>
        <td class="mono">${rates || '<span style="color:var(--muted)">Pending quote</span>'}${pgBadge}</td>
        <td>
          <span class="badge ${r.Driver_Included === 'Yes' ? 'green' : ''}">Driver: ${escapeHtml(r.Driver_Included || '?')}</span>
          <span class="badge ${r.Fuel_Included === 'Yes' ? 'green' : ''}">Diesel: ${escapeHtml(r.Fuel_Included || '?')}</span>
        </td>
        <td>
          <span class="badge ${stCls}">${escapeHtml(st)}</span>
          ${chatTid ? `<a class="badge blue" style="margin-left:4px;text-decoration:none" target="_blank" rel="noopener" href="https://www.facebook.com/messages/t/${escapeHtml(chatTid)}">Open Chat</a>` : ''}${viaBadge}
          <div style="font-size:11px;color:var(--muted);margin-top:3px">C: ${escapeHtml(r.Comment_Status || 'Pending')} · DM: ${escapeHtml(r.DM_Status || 'Pending')}</div>
        </td>
      </tr>`;
    }).join('');
  }

  function renderGroups(groups) {
    const tbody = $('groups-tbody');
    if (!groups || !groups.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-msg">No Facebook groups yet. Click "Discover FB Groups" or add one above.</td></tr>';
      return;
    }
    tbody.innerHTML = groups.map((g) => `<tr>
      <td><a href="${escapeHtml(g.Group_URL)}" target="_blank" rel="noopener">${escapeHtml(g.Group_Name || g.Group_ID)}</a></td>
      <td><span class="badge">${escapeHtml(g.Source || 'search')}</span></td>
      <td>${escapeHtml(g.Privacy || 'Unknown')}</td>
      <td class="mono">${escapeHtml(g.Last_Scanned || 'Never')}</td>
      <td class="mono">${escapeHtml(g.Matching_Posts_Found || '0')}</td>
    </tr>`).join('');
  }

  function renderAttention(st) {
    const box = $('attention-list');
    const items = [];
    for (const rule of (st.playbook?.pending_rules || [])) {
      items.push(`<div class="att-item">
        <div><strong>Playbook Rule</strong><small>${escapeHtml(rule)}</small></div>
        <button type="button" class="btn btn-secondary" data-approve="${escapeHtml(rule)}">Approve</button>
      </div>`);
    }
    for (const nh of (st.needs_human || []).slice(0, 8)) {
      items.push(`<div class="att-item">
        <div>
          <strong>${escapeHtml(nh.operator || 'Messenger Thread')}</strong>
          <small>${escapeHtml(nh.reason || 'needs_human')} · ${escapeHtml(nh.snippet || '')}</small>
        </div>
        ${nh.thread_id ? `<a class="btn btn-secondary" target="_blank" rel="noopener" href="https://www.facebook.com/messages/t/${escapeHtml(nh.thread_id)}">Open</a>` : ''}
      </div>`);
    }
    for (const ds of (st.debug_shots || []).slice(0, 6)) {
      items.push(`<div class="att-item">
        <div>
          <strong>Flight Recorder: ${escapeHtml(ds.tag || 'debug')} · ${escapeHtml(ds.operator || 'page')}</strong>
          <small>${escapeHtml(ds.at || '')} · ${escapeHtml(ds.reason || ds.url || '')}</small>
        </div>
        ${ds.screenshot ? `<a class="btn btn-secondary" target="_blank" rel="noopener" href="/api/debug-shots/${encodeURIComponent(ds.screenshot)}">View Shot</a>` : ''}
      </div>`);
    }
    box.innerHTML = items.length ? items.join('') : '<p class="empty-msg">No items waiting for human review.</p>';
  }

  function renderState(st) {
    latestState = st;

    const pChrome = $('pill-chrome');
    pChrome.className = 'pill ' + (st.cdp_online ? 'ok' : 'err');
    $('val-chrome').textContent = st.cdp_online ? 'Online' : 'Offline';

    const pHermes = $('pill-hermes');
    const isBuiltin = st.scheduler_mode === 'builtin';
    pHermes.className = 'pill ' + (st.hermes_online ? 'ok' : 'warn');
    $('val-hermes').textContent = isBuiltin ? 'Built-in' : (st.hermes_online ? 'Running' : 'Idle');

    $('val-groups').textContent = String(st.groups_total || 0);
    const capVal = Number(st.daily_cap);
    const capLabel = Number.isFinite(capVal) && capVal === 0 ? '∞' : String(Number.isFinite(capVal) ? capVal : 20);
    $('val-quota').textContent = `${st.engaged_today || 0} / ${capLabel}`;

    const killBtn = $('btn-toggle-pause');
    const killLbl = $('label-toggle-pause');
    if (st.pause_file) {
      killBtn.classList.add('resumed');
      killLbl.textContent = 'Resume Sends';
    } else {
      killBtn.classList.remove('resumed');
      killLbl.textContent = 'Pause Sends';
    }

    const banner = $('alert-banner');
    if (st.paused) {
      banner.classList.remove('hidden');
      banner.classList.toggle('danger', String(st.cooldown_reason || '').includes('checkpoint'));
      $('alert-title').textContent = st.cooldown_active ? 'Facebook safety cooldown active' : 'Live sends paused';
      $('alert-detail').textContent = st.pause_reason || 'PAUSE_AUTOMATION active';
      const actions = $('alert-actions');
      actions.innerHTML = st.cooldown_active
        ? '<button type="button" class="btn btn-secondary" id="btn-clear-cd">Clear Cooldown</button>'
        : '<button type="button" class="btn btn-primary" id="btn-resume-banner">Resume Live Sends</button>';
      if ($('btn-clear-cd')) {
        $('btn-clear-cd').onclick = async () => {
          try {
            const r = await apiPost('/api/clear-cooldown', { force: false });
            showToast(r.message);
            refresh();
          } catch (err) {
            showToast(err.message, true);
          }
        };
      }
      if ($('btn-resume-banner')) {
        $('btn-resume-banner').onclick = async () => {
          try {
            const r = await apiPost('/api/resume');
            showToast(r.message);
            refresh();
          } catch (err) {
            showToast(err.message, true);
          }
        };
      }
    } else {
      banner.classList.add('hidden');
    }

    const jobs = st.jobs || [];
    $('schedule-summary').textContent = jobs.length
      ? (isBuiltin
          ? `${jobs.length} built-in scheduled jobs active (Standalone EXE)`
          : `${jobs.length} Hermes cron jobs active on profile 'dump-truck-agent'`)
      : 'No scheduled jobs active yet — launch DumpTruckAgent.exe or run setup_dumptruck_crons.ps1';
    $('schedule-list').innerHTML = jobs.length
      ? jobs.map((j) => `<div class="job-row">
          <div><strong>${escapeHtml(j.label)}</strong><small>${escapeHtml(j.description || j.schedule)}</small></div>
          <div class="job-right">
            <div class="mono" style="font-weight:600">${escapeHtml(formatCountdown(j.next_run_at))}</div>
            <small class="mono">${escapeHtml(j.schedule)}</small>
          </div>
        </div>`).join('')
      : '<p class="empty-msg">Run setup_dumptruck_crons.ps1 to register automated schedules.</p>';

    const c = st.lead_counts || {};
    const failedCount = (c.Failed || 0) + (c.Restricted || 0);
    $('leads-sub').textContent = `${st.leads_total || 0} leads · Quoted: ${c.Quoted || 0} · Contacted: ${c.Contacted || 0} · Pending: ${c.Pending || 0}${failedCount ? ` · Failed: ${failedCount}` : ''}`;
    const btnRetry = $('btn-retry-failed');
    if (btnRetry) {
      btnRetry.textContent = failedCount ? `Retry Failed Leads (${failedCount})` : 'Retry Failed Leads';
    }
    $('groups-sub').textContent = `${st.groups_total || 0} total (${st.groups_active || 0} active)`;

    renderLeads(st.leads);
    renderGroups(st.groups);
    renderAttention(st);
    $('log-box').textContent = (st.logs && st.logs.length) ? st.logs.join('\n') : 'No activity logged yet.';
  }

  async function refresh() {
    try {
      const resp = await fetch('/api/state', { cache: 'no-store' });
      const data = await resp.json();
      renderState(data);
    } catch (err) {
      showToast('Dashboard API error: ' + err.message, true);
    }
  }

  function wireEvents() {
    $('btn-toggle-pause').addEventListener('click', async () => {
      try {
        const path = latestState && latestState.pause_file ? '/api/resume' : '/api/pause';
        const res = await apiPost(path);
        showToast(res.message);
        refresh();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    if ($('btn-retry-failed')) {
      $('btn-retry-failed').addEventListener('click', async () => {
        try {
          const res = await apiPost('/api/leads/retry-failed');
          showToast(res.message);
          refresh();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    }

    if ($('btn-switch-account')) {
      $('btn-switch-account').addEventListener('click', async () => {
        if (!window.confirm('Clear 24h Facebook cooldown and reset today\'s DM quota for a newly signed-in Facebook account?')) {
          return;
        }
        try {
          const res = await apiPost('/api/account/clear-cooldown', { reset_daily_quota: true, unpause: true });
          showToast(res.message);
          refresh();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    }

    document.querySelectorAll('[data-action]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const action = btn.getAttribute('data-action');
        try {
          const res = await apiPost('/api/action', { action });
          showToast(res.message);
          setTimeout(refresh, 1200);
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    $('add-group-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const input = $('group-url-input');
      try {
        const res = await apiPost('/api/groups/add', { url: input.value.trim() });
        input.value = '';
        showToast(res.message);
        refresh();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('lead-filters').addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-filter]');
      if (!btn) return;
      activeFilter = btn.getAttribute('data-filter');
      document.querySelectorAll('#lead-filters .tab').forEach((t) => t.classList.toggle('active', t === btn));
      if (latestState) renderLeads(latestState.leads);
    });

    $('lead-search').addEventListener('input', (ev) => {
      searchQuery = ev.target.value || '';
      if (latestState) renderLeads(latestState.leads);
    });

    $('attention-list').addEventListener('click', async (ev) => {
      const btn = ev.target.closest('[data-approve]');
      if (!btn) return;
      try {
        const res = await apiPost('/api/playbook/approve', { rule: btn.getAttribute('data-approve') });
        showToast(res.message);
        refresh();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  }

  initTheme();
  initTimeline();
  wireEvents();
  updateClockAndNeedle();
  setInterval(updateClockAndNeedle, 1000);
  refresh();
  setInterval(refresh, 10000);
})();
