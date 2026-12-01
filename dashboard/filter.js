const filters = document.querySelector('#filters');
const cases = [...document.querySelectorAll('[data-case-card]')];
const caseRows = [...document.querySelectorAll('[data-case-row]')];
const indices = [...document.querySelectorAll('[data-index-case]')];
const triageEmpty = [...document.querySelectorAll('[data-empty-triage]')];
const navButtons = [...document.querySelectorAll('[data-wb-case]')];
const overviewTabs = [...document.querySelectorAll('[data-overview-tab]')];
const overviewPanes = [...document.querySelectorAll('[data-overview-pane]')];
const modeButtons = [...document.querySelectorAll('[data-wb-mode]')];
const prevBtn = document.querySelector('#wb-prev');
const nextBtn = document.querySelector('#wb-next');
const wbInfo = document.querySelector('#wb-info');
const sidebar = document.querySelector('#wb-sidebar');
const backdrop = document.querySelector('#drawer-backdrop');
const dockCasesBtn = document.querySelector('#dock-cases');
const dockOverviewBtn = document.querySelector('#dock-overview');
const dockTopBtn = document.querySelector('#dock-top');

const metrics = {
  claims: ['overclaims', 'claims'],
  required: ['missing', 'required'],
  unresolved: ['unresolved', null]
};

let viewMode = 'single'; // 'single' | 'all'
let activeCaseId = cases.length ? cases[0].dataset.caseCard : '';
let visibleCaseIds = [];

const closeDrawer = document.querySelector('#drawer-close');

function setDrawer(open, returnFocus = true) {
  if (sidebar.classList.contains('is-drawer-open') === open) return;
  sidebar.classList.toggle('is-drawer-open', open);
  backdrop.classList.toggle('is-drawer-open', open);
  dockCasesBtn.setAttribute('aria-expanded', String(open));
  if (open) {
    sidebar.setAttribute('role', 'dialog');
    sidebar.setAttribute('aria-modal', 'true');
    const selected = sidebar.querySelector('[aria-current="true"]:not([hidden])');
    (selected || closeDrawer).focus();
  } else {
    sidebar.removeAttribute('role');
    sidebar.removeAttribute('aria-modal');
    if (returnFocus) dockCasesBtn.focus({preventScroll:true});
  }
}

function setOverviewTab(tabId) {
  for (const btn of overviewTabs) {
    const selected = btn.dataset.overviewTab === tabId;
    btn.setAttribute('aria-selected', String(selected));
    btn.tabIndex = selected ? 0 : -1;
  }
  for (const pane of overviewPanes) {
    pane.hidden = pane.dataset.overviewPane !== tabId;
  }
}

function setStageTab(itemEl, which) {
  const btns = itemEl.querySelectorAll('[data-stage-target]');
  const live = itemEl.querySelector('.trace-stage:not(.retrospective)');
  const retro = itemEl.querySelector('.trace-stage.retrospective');
  for (const b of btns) {
    const selected = b.dataset.stageTarget === which;
    b.setAttribute('aria-selected', String(selected));
    b.tabIndex = selected ? 0 : -1;
  }
  if (live) live.classList.toggle('is-stage-hidden', which !== 'live');
  if (retro) retro.classList.toggle('is-stage-hidden', which !== 'retro');
}

function renderWorkbench() {
  if (!visibleCaseIds.includes(activeCaseId)) activeCaseId = visibleCaseIds[0] || '';
  const idx = visibleCaseIds.indexOf(activeCaseId);
  const count = visibleCaseIds.length;
  dockCasesBtn.textContent = 'เลือกเคส (' + count + ')';
  document.querySelector('#wb-empty').hidden = count !== 0;

  for (const c of cases) {
    const id = c.dataset.caseCard;
    if (!visibleCaseIds.includes(id)) {
      c.classList.add('wb-inactive');
    } else if (viewMode === 'all') {
      c.classList.remove('wb-inactive');
    } else {
      c.classList.toggle('wb-inactive', id !== activeCaseId);
    }
  }
  for (const btn of navButtons) {
    const id = btn.dataset.wbCase;
    btn.hidden = !visibleCaseIds.includes(id);
    btn.classList.toggle('is-active', viewMode === 'single' && id === activeCaseId);
    btn.setAttribute('aria-current', String(viewMode === 'single' && id === activeCaseId));
  }
  for (const row of caseRows) {
    row.classList.toggle('is-active-row', viewMode === 'single' && row.dataset.caseRow === activeCaseId);
  }
  for (const mb of modeButtons) {
    mb.setAttribute('aria-pressed', mb.dataset.wbMode === viewMode ? 'true' : 'false');
  }
  if (prevBtn) prevBtn.disabled = viewMode === 'all' || idx <= 0;
  if (nextBtn) nextBtn.disabled = viewMode === 'all' || idx >= visibleCaseIds.length - 1;
  if (wbInfo) {
    if (!count) {
      wbInfo.textContent = 'ไม่พบเคสที่ตรงกับตัวกรอง';
    } else if (viewMode === 'all') {
      wbInfo.textContent = 'แสดงพร้อมกันทั้งหมด ' + visibleCaseIds.length + ' เคส';
    } else {
      const curr = cases.find(c => c.dataset.caseCard === activeCaseId);
      const title = curr ? curr.querySelector('h2').textContent.split(' · ')[0] : activeCaseId;
      wbInfo.textContent = 'เคสที่ ' + (idx + 1) + ' / ' + visibleCaseIds.length + ' · ' + title;
    }
  }
}

function showMatching() {
  const { agent, domain, caseId, result } = filters.elements;
  const totals = { overclaims: 0, claims: 0, missing: 0, required: 0, unresolved: 0 };
  const queueCounts = {};
  let matchingRuns = 0;
  const shown = new Set();

  for (const entry of cases) {
    const runs = [...entry.querySelectorAll('[data-run-agent]')];
    const matchCase = (!domain.value || domain.value === entry.dataset.domain) &&
      (!caseId.value || caseId.value === entry.dataset.caseCard) &&
      (!result.value || result.value === entry.dataset.outcome);
    for (const run of runs) {
      const matchRun = matchCase && (!agent.value || agent.value === run.dataset.runAgent);
      if (!matchRun) continue;
      matchingRuns += 1;
      shown.add(entry.dataset.caseCard);
      for (const key of Object.keys(totals)) totals[key] += Number(run.dataset[key]);
    }
    entry.hidden = !shown.has(entry.dataset.caseCard);
  }

  visibleCaseIds = cases.map(c => c.dataset.caseCard).filter(id => shown.has(id));
  for (const row of caseRows) row.hidden = !shown.has(row.dataset.caseRow);
  for (const item of indices) {
    const { indexCase, indexAgent, triage } = item.dataset;
    item.hidden = !shown.has(indexCase) || (!!agent.value && !!indexAgent && indexAgent !== agent.value);
    if (!item.hidden && triage) queueCounts[triage] = (queueCounts[triage] || 0) + 1;
  }
  for (const [metric, [numerator, denominator]] of Object.entries(metrics)) {
    const value = denominator === null ? totals[numerator] : totals[numerator] + '/' + totals[denominator];
    document.querySelector('#metric-' + metric).textContent = value;
  }
  for (const empty of triageEmpty) {
    const key = empty.dataset.emptyTriage;
    const count = queueCounts[key] || 0;
    empty.hidden = count !== 0;
    document.querySelector('#metric-' + key).textContent = count;
  }
  document.querySelector('#filter-status').textContent = 'แสดง ' + shown.size + ' เคส · นับ ' + matchingRuns + ' รัน';
  document.querySelector('#empty').hidden = matchingRuns !== 0;
  renderWorkbench();
}

function revealTarget(id) {
  if (!id) return;
  const target = document.getElementById(id);
  if (!target) return;

  // 1) If target is inside an overview pane, switch to that overview tab
  const ovPane = target.closest('[data-overview-pane]');
  if (ovPane) {
    setOverviewTab(ovPane.dataset.overviewPane);
  }

  // 2) If target is a case or inside a case, select that case in Workbench
  const caseEl = target.closest('[data-case-card]');
  if (caseEl) {
    const cid = caseEl.dataset.caseCard;
    if (!visibleCaseIds.includes(cid)) {
      filters.reset();
      showMatching();
    }
    activeCaseId = cid;
    renderWorkbench();
  }

  // 3) If target is a trace-stage or inside one, switch the item's trace tab
  const stageEl = target.closest('.trace-stage');
  if (stageEl) {
    const itemEl = stageEl.closest('.item');
    if (itemEl) {
      setStageTab(itemEl, stageEl.classList.contains('retrospective') ? 'retro' : 'live');
    }
  }

  // 4) Open enclosing <details> if any (e.g. SHA-256)
  const details = target.closest('details');
  if (details && !details.open) details.open = true;

  if (target.closest('[hidden]')) return;
  setDrawer(false, false);
  target.scrollIntoView({ block: 'nearest', behavior: 'auto' });
  if (target.hasAttribute('tabindex')) target.focus({ preventScroll: true });
}

// Event bindings
filters.addEventListener('change', showMatching);
filters.addEventListener('reset', () => requestAnimationFrame(showMatching));

function navigate(id) {
  // Native fragment navigation preserves deep links, browser Back and Forward.
  if (window.location.hash === '#' + id) revealTarget(id);
  else window.location.hash = id;
}

function activateTab(tab) {
  const hash = '#' + tab.getAttribute('aria-controls');
  if (window.location.hash !== hash) history.pushState(null, '', hash);
  if (tab.dataset.overviewTab) setOverviewTab(tab.dataset.overviewTab);
  else setStageTab(tab.closest('.item'), tab.dataset.stageTarget);
}
for (const btn of overviewTabs) btn.addEventListener('click', () => activateTab(btn));
for (const btn of modeButtons) {
  btn.addEventListener('click', () => {
    viewMode = btn.dataset.wbMode;
    renderWorkbench();
  });
}
function chooseCase(id) {
  if (!id) return;
  viewMode = 'single';
  setDrawer(false, false);
  navigate(id);
}
for (const btn of navButtons) btn.addEventListener('click', () => chooseCase(btn.dataset.wbCase));
prevBtn.addEventListener('click', () => chooseCase(visibleCaseIds[visibleCaseIds.indexOf(activeCaseId) - 1]));
nextBtn.addEventListener('click', () => chooseCase(visibleCaseIds[visibleCaseIds.indexOf(activeCaseId) + 1]));

document.addEventListener('click', (event) => {
  const stage = event.target.closest('[data-stage-target]');
  if (stage) activateTab(stage);
  const link = event.target.closest('a[href^="#"]');
  if (link && !event.defaultPrevented && event.button === 0 &&
      !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
    // Make the fragment visible before the browser scrolls, even on a repeated click.
    revealTarget(link.hash.slice(1));
  }
});

dockCasesBtn.addEventListener('click', () => setDrawer(!sidebar.classList.contains('is-drawer-open')));
closeDrawer.addEventListener('click', () => setDrawer(false));
backdrop.addEventListener('click', () => setDrawer(false));
dockOverviewBtn.addEventListener('click', () => {
  setDrawer(false, false);
  navigate('case-overview');
});
dockTopBtn.addEventListener('click', () => {
  setDrawer(false, false);
  navigate('summary');
});
window.matchMedia('(max-width: 920px)').addEventListener('change', event => {
  if (!event.matches) setDrawer(false, false);
});

document.addEventListener('keydown', (event) => {
  if (sidebar.classList.contains('is-drawer-open')) {
    if (event.key === 'Escape') {
      event.preventDefault();
      setDrawer(false);
    } else if (event.key === 'Tab') {
      const controls = [...sidebar.querySelectorAll('button:not([hidden]):not(:disabled)')];
      const first = controls[0], last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault(); last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault(); first.focus();
      }
    }
    return;
  }
  const tab = event.target.closest('[role="tab"]');
  if (!tab || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  const tabs = [...tab.parentElement.querySelectorAll('[role="tab"]')];
  const offset = event.key === 'ArrowRight' ? 1 : -1;
  const next = event.key === 'Home' ? tabs[0] : event.key === 'End' ? tabs.at(-1)
    : tabs[(tabs.indexOf(tab) + offset + tabs.length) % tabs.length];
  event.preventDefault();
  next.focus();
  next.click();
});

function restoreLocation() {
  const hash = window.location.hash.slice(1);
  if (hash) revealTarget(hash);
  else {
    setOverviewTab('table');
    viewMode = 'single';
    activeCaseId = visibleCaseIds[0] || '';
    renderWorkbench();
  }
}
setOverviewTab('table');
for (const item of document.querySelectorAll('.item')) setStageTab(item, 'live');
showMatching();
restoreLocation();
window.addEventListener('hashchange', restoreLocation);
