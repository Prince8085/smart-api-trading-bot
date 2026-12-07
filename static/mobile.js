/* Phone behaviour on top of the dashboard script: More sheet, card tables,
   scanner list picker, collapsible settings. Harmless on desktop. */
(() => {
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const sheet = $('#sheet'), more = $('#b-more'), top = $('.top');

  /* sticky helpers need the real header height */
  const setTop = () => document.documentElement.style.setProperty('--top-h', top.offsetHeight + 'px');
  new ResizeObserver(setTop).observe(top); setTop();

  /* More sheet */
  const closeSheet = () => { sheet.classList.remove('open'); more.setAttribute('aria-expanded', 'false'); };
  more.onclick = () => { const open = sheet.classList.toggle('open'); more.setAttribute('aria-expanded', String(open)); };
  sheet.onclick = e => {
    const b = e.target.closest('button[data-go]');
    if (b) $(`nav.tabs button[data-v="${b.dataset.go}"]`).click();
    closeSheet();
  };
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeSheet(); });
  $$('nav.tabs button[data-v]').forEach(b => b.addEventListener('click', () => {
    closeSheet();
    const inSheet = b.classList.contains('more-item');
    more.classList.toggle('on', inSheet);
    $$('#sheet button[data-go]').forEach(x => x.classList.toggle('on', x.dataset.go === b.dataset.v));
    window.scrollTo(0, 0);
  }));

  /* day P&L in the header */
  const src = $('#pnl'), chip = $('#m-pnl');
  const syncPnl = () => {
    chip.textContent = src.textContent;
    chip.classList.toggle('pos', src.classList.contains('pos'));
    chip.classList.toggle('neg', src.classList.contains('neg'));
  };
  new MutationObserver(syncPnl).observe(src, { childList: true, attributes: true, subtree: true });

  /* tables with 5+ columns become labelled cards on phones (option chain keeps its grid) */
  const labelTables = () => {
    $$('main table:not([data-m])').forEach(t => {
      t.dataset.m = '1';
      if (t.closest('#oc-table')) return;
      const heads = [...t.querySelectorAll('thead th')].map(th => th.textContent.trim());
      if (heads.length < 5) return;
      t.classList.add('stack');
      t.querySelectorAll('tbody tr').forEach(tr => [...tr.children].forEach((td, i) => {
        if (heads[i]) td.dataset.label = heads[i];
        if (td.colSpan > 1 || td.querySelector('.row-act') || /^(Job|Now|Reason)$/.test(heads[i])) td.classList.add('full');
      }));
    });
  };

  /* scanner: pick one list at a time */
  let chosen = 'Stocks in play';
  const pickList = () => {
    const grid = $('#sc-grid');
    const panels = [...grid.children].filter(p => p.querySelector('h2'));
    if (!panels.length) return;
    let bar = $('#list-pick');
    if (!bar) { bar = document.createElement('div'); bar.id = 'list-pick'; bar.className = 'list-pick m-only'; grid.before(bar); }
    const names = panels.map(p => p.querySelector('h2').textContent);
    if (!names.includes(chosen)) chosen = names[0];
    if (bar.dataset.names !== names.join('|')) {
      bar.dataset.names = names.join('|');
      bar.replaceChildren(...names.map(n => {
        const b = document.createElement('button');
        b.type = 'button'; b.textContent = n;
        b.onclick = () => { chosen = n; pickList(); };
        return b;
      }));
    }
    [...bar.children].forEach(b => b.classList.toggle('sel', b.textContent === chosen));
    grid.classList.add('one');
    panels.forEach((p, i) => p.classList.toggle('show', names[i] === chosen));
  };

  /* settings groups fold away; the open ones stay open across re-renders */
  const openGroups = new Set(['Capital & Risk']);
  const foldSettings = () => {
    $$('#set-groups > .panel').forEach(p => {
      const head = p.querySelector('.panel-h'), name = head.textContent.trim();
      p.classList.toggle('open', openGroups.has(name));
      head.setAttribute('role', 'button'); head.tabIndex = 0;
      head.onclick = () => { openGroups.has(name) ? openGroups.delete(name) : openGroups.add(name); p.classList.toggle('open'); };
      head.onkeydown = e => { if (e.key === 'Enter') head.onclick(); };
    });
  };

  new MutationObserver(labelTables).observe($('main'), { childList: true, subtree: true });
  new MutationObserver(pickList).observe($('#sc-grid'), { childList: true });
  new MutationObserver(foldSettings).observe($('#set-groups'), { childList: true });
  labelTables();

  /* coming back to the app: refresh at once instead of showing stale prices */
  document.addEventListener('visibilitychange', () => { if (!document.hidden && window.refresh) window.refresh(); });
})();
