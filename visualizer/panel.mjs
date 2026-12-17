// The overlay never resizes the canvas or changes the simulation.
export function setupPanel(doc = document) {
  const panel = doc.getElementById('settings-panel');
  const toggle = doc.getElementById('panel-toggle');
  const canvas = doc.getElementById('scene');
  const tabs = [...panel.querySelectorAll('[data-panel-tab]')];
  let selected = 'settings';

  function select(name, focus = false) {
    selected = name;
    for (const tab of tabs) {
      const active = tab.dataset.panelTab === name;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
      doc.getElementById(tab.getAttribute('aria-controls')).hidden = !active;
      if (active && focus) tab.focus({preventScroll: true});
    }
  }

  function setOpen(open) {
    panel.hidden = !open;
    panel.inert = !open;
    toggle.setAttribute('aria-expanded', String(open));
    if (open) select(selected, true);
    else canvas.focus({preventScroll: true});
  }

  toggle.addEventListener('click', () => setOpen(panel.hidden));
  doc.getElementById('panel-close').addEventListener('click', () => setOpen(false));
  for (const tab of tabs) {
    tab.addEventListener('click', () => select(tab.dataset.panelTab, true));
    tab.addEventListener('keydown', event => {
      const index = tabs.indexOf(tab);
      const next = {ArrowRight: (index + 1) % tabs.length, ArrowLeft: (index + tabs.length - 1) % tabs.length,
        Home: 0, End: tabs.length - 1}[event.key];
      if (next == null) return;
      event.preventDefault(); select(tabs[next].dataset.panelTab, true);
    });
  }
  doc.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !panel.hidden) { event.preventDefault(); setOpen(false); }
  });
  select(selected);
  panel.hidden = true; panel.inert = true;
  toggle.setAttribute('aria-expanded', 'false');
  return {open(name = selected) { select(name); setOpen(true); }, close() { setOpen(false); }};
}
