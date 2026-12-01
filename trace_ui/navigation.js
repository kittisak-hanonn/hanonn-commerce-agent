// The URL selects the visible trace. Native fragment links preserve Back/Forward,
// open-in-new-tab and copy-link behavior, including in a downloaded HTML file.
(() => {
  const kind = document.body.dataset.trace;
  const groups = [...document.querySelectorAll('.m1-group')];
  const panels = [...document.querySelectorAll(
    kind === 'composer' ? 'main > section[id]' : kind === 'm1' ? '.m1-group article[id]' : 'main > article[id]'
  )];
  if (panels.length === 0) return;

  const defaultId = kind === 'composer' ? 'w2' : kind === 'm1' ? 'core-W2-1-C' : panels[0].id;
  const nav = [...document.querySelectorAll('[data-trace-choice]')];
  const all = document.getElementById('all-runs');
  const single = document.getElementById('single-run');
  let lastPanel = defaultId;

  function syncFromUrl() {
    let id = location.hash.slice(1);
    try { id = decodeURIComponent(id); } catch { return; }
    const target = document.getElementById(id);
    let selected = panels.find(panel => panel.contains(target));
    if (!selected && kind === 'm1' && target) {
      const group = target.closest('.m1-group');
      selected = group && (group.querySelector('article[id$="-C"]') || group.querySelector('article[id]'));
    }
    const showAll = id === 'all';
    if (selected) lastPanel = selected.id;
    else if (!showAll) lastPanel = defaultId;
    for (const panel of panels) panel.classList.toggle('wb-hidden', !showAll && panel.id !== lastPanel);
    for (const group of groups) group.classList.toggle('wb-hidden', !group.querySelector('article:not(.wb-hidden)'));
    for (const link of nav) {
      const current = link.dataset.traceChoice === (showAll ? 'all' : lastPanel);
      link.classList.toggle('is-active', current);
      if (current) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    }
    if (all) all.setAttribute('aria-pressed', String(showAll));
    if (single) single.setAttribute('aria-pressed', String(!showAll));
    if (target) target.scrollIntoView({block:'nearest'});
  }

  function goTo(id) {
    if (location.hash === '#' + id) syncFromUrl();
    else location.hash = id;
  }
  if (all) all.addEventListener('click', () => goTo('all'));
  if (single) single.addEventListener('click', () => goTo(lastPanel));
  const next = document.getElementById('dock-next-case');
  if (next) next.addEventListener('click', () => {
    const index = panels.findIndex(panel => panel.id === lastPanel);
    goTo(panels[(index + 1) % panels.length].id);
  });
  const events = document.getElementById('dock-events');
  if (events) events.addEventListener('click', () => goTo(lastPanel + '-events'));

  const launcher = document.getElementById('dock-runs');
  if (launcher) {
    const drawer = document.getElementById('wb-sidebar');
    const backdrop = document.getElementById('drawer-backdrop');
    const close = document.getElementById('drawer-close');
    function toggleDrawer(open) {
      if (open === drawer.classList.contains('is-drawer-open')) return;
      drawer.classList.toggle('is-drawer-open', open);
      backdrop.classList.toggle('is-drawer-open', open);
      launcher.setAttribute('aria-expanded', String(open));
      if (open) {
        drawer.setAttribute('role', 'dialog');
        drawer.setAttribute('aria-modal', 'true');
        (drawer.querySelector('[aria-current="location"]') || close).focus();
      } else {
        drawer.removeAttribute('role');
        drawer.removeAttribute('aria-modal');
        launcher.focus({preventScroll:true});
      }
    }
    launcher.addEventListener('click', () => toggleDrawer(!drawer.classList.contains('is-drawer-open')));
    close.addEventListener('click', () => toggleDrawer(false));
    backdrop.addEventListener('click', () => toggleDrawer(false));
    drawer.addEventListener('click', event => {
      if (event.target.closest('a[href], #all-runs, #single-run')) toggleDrawer(false);
    });
    document.addEventListener('keydown', event => {
      if (!drawer.classList.contains('is-drawer-open')) return;
      if (event.key === 'Escape') { toggleDrawer(false); return; }
      if (event.key !== 'Tab') return;
      const items = [...drawer.querySelectorAll('a[href], button')];
      const first = items[0], last = items[items.length - 1];
      const active = document.activeElement;
      if ((event.shiftKey && active === first) || (!event.shiftKey && active === last)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      }
    });
    window.matchMedia('(max-width: 920px)').addEventListener('change', () => toggleDrawer(false));
  }
  window.addEventListener('hashchange', syncFromUrl);
  syncFromUrl();
})();
