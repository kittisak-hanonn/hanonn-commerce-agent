const filters = document.querySelector('#filters');
const cases = [...document.querySelectorAll('[data-case-card]')];
const caseRows = [...document.querySelectorAll('[data-case-row]')];
const indices = [...document.querySelectorAll('[data-index-case]')];
const triageEmpty = [...document.querySelectorAll('[data-empty-triage]')];
const metrics = {
  claims: ['overclaims', 'claims'],
  required: ['missing', 'required'],
  unresolved: ['unresolved', null]
};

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
}

function focusAnchor() {
  const id = window.location.hash.slice(1);
  if (!id) return;
  const target = document.getElementById(id);
  if (!target || target.closest('[hidden]')) return;
  const details = target.closest('details');
  if (details && !details.open) details.open = true;
  target.scrollIntoView({ block: 'nearest', behavior: 'auto' });
  if (target.hasAttribute('tabindex')) target.focus({ preventScroll: true });
}

filters.addEventListener('change', showMatching);
filters.addEventListener('reset', () => requestAnimationFrame(showMatching));
window.addEventListener('hashchange', focusAnchor);
showMatching();
focusAnchor();
