/* RoboHome project page (light, in the posters' style, 2026-11-26): lazy loops, the scroll-driven method stage, the
   envelope / mesh slider, the gallery with its lightbox (also used by the paper figures), BibTeX copy, and the section
   in view marked in the navigation. Gallery media come from media/manifest.js (window.MEDIA). */
(function () {
  'use strict';
  const MEDIA = window.MEDIA || {};
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };

  // ---- videos: attach the source when needed, play while visible, pause when not
  const attach = (v) => { if (v.dataset.src && !v.getAttribute('src')) { v.muted = true; v.src = v.dataset.src; } };
  const play = (v) => { if (!reduce) { attach(v); v.play().catch(() => {}); } };
  const vis = new IntersectionObserver((entries) => {
    entries.forEach((e) => { if (e.isIntersecting) play(e.target); else e.target.pause(); });
  }, { rootMargin: '150px 0px' });
  $$('video[data-src]').forEach((v) => { if (!v.closest('.stage')) vis.observe(v); });

  // ---- method: the step nearest the middle of the screen picks the loop on the sticky stage
  const stage = $('#stage');
  if (stage) {
    const vids = $$('video', stage);
    const steps = $$('.step');
    const caption = $('#stage-caption');
    let current = null;
    const show = (n) => {
      if (n === current) return;
      current = n;
      vids.forEach((v) => {
        const on = v.dataset.step === n;
        v.classList.toggle('on', on);
        if (on) play(v); else v.pause();
      });
      steps.forEach((s) => s.classList.toggle('active', s.dataset.step === n));
      const step = steps.find((s) => s.dataset.step === n);
      caption.textContent = '';
      caption.append(el('b', '', `${n} / ${steps.length}`), ` · ${$('h3', step).textContent}`);
    };
    const band = new IntersectionObserver((entries) => {
      entries.forEach((e) => { if (e.isIntersecting) show(e.target.dataset.step); });
    }, { rootMargin: '-45% 0px -45% 0px' });
    steps.forEach((s) => band.observe(s));
    show('1');
    new IntersectionObserver(([e]) => {
      const v = vids.find((x) => x.classList.contains('on'));
      if (v) { if (e.isIntersecting) play(v); else v.pause(); }
    }).observe(stage);
  }

  // ---- envelopes / meshes slider
  const cmp = $('#compare-slider');
  if (cmp) {
    const range = $('input[type=range]', cmp);
    const set = () => cmp.style.setProperty('--pos', `${range.value}%`);
    range.addEventListener('input', set);
    set();
  }

  // ---- lightbox: gallery cards and the paper figures open at full size with their caption
  const lb = $('#lightbox');
  const openLb = (src, text) => {
    const img = $('img', lb);
    img.src = src;
    img.alt = text;
    $('.lb-caption', lb).textContent = text;
    lb.showModal();
  };
  const clickable = (node, open) => {
    node.tabIndex = 0;
    node.setAttribute('role', 'button');
    node.addEventListener('click', open);
    node.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
  };
  if (lb) {
    $('.lb-close', lb).addEventListener('click', () => lb.close());
    lb.addEventListener('click', (e) => { if (e.target === lb) lb.close(); });
    $$('.paper-fig img').forEach((img) => {
      const cap = img.closest('figure').querySelector('figcaption');
      const text = (cap ? cap.textContent : img.alt).replace(/\s+/g, ' ').trim();
      clickable(img, () => openLb(img.currentSrc || img.src, text));
    });
  }

  // ---- gallery: homes, rooms (filterable by room type), assets
  const grid = $('#gallery-grid');
  const roomBox = $('#room-filters');
  const SHOW_VIEWS = ['Cutaway', 'From the back', 'From the side', 'Top view'];
  const ROOM_ORDER = ['All', 'Living', 'Bedroom', 'Kitchen', 'Dining', 'Bathroom', 'Balcony', 'Hallway'];
  let tab = 'homes';
  let room = 'All';
  // Keep gallery rows aligned with the two- and four-column layouts in site.css.
  const wide = window.matchMedia('(min-width: 1000px)');
  const columns = () => (wide.matches ? 4 : 2);
  const fullRows = (list) => (list.length <= columns() ? list : list.slice(0, list.length - (list.length % columns())));
  const noLoneCard = (list) => (list.length > columns() && list.length % columns() === 1 ? list.slice(0, -1) : list);
  const card = (item, cls, label, meta) => {
    const f = el('figure', `gcard ${cls}`);
    const img = el('img');
    img.loading = 'lazy';
    img.src = item.thumb;
    img.alt = meta ? `${label}, ${meta}` : label;
    const cap = el('figcaption');
    cap.append(el('span', '', label));
    if (meta) cap.append(el('span', 'dim', meta));
    f.append(img, cap);
    clickable(f, () => openLb(item.src, meta ? `${label} · ${meta}` : label));
    return f;
  };
  const groupHead = (title, text) => {
    const h = el('div', 'ghead');
    h.append(el('h3', '', title), el('p', '', text));
    return h;
  };
  const renderGallery = () => {
    if (!grid) return;
    grid.textContent = '';
    roomBox.hidden = tab !== 'rooms';
    if (tab === 'homes') {
      const views = [];
      (MEDIA.homes || []).forEach((h) => h.views.forEach((v, i) => {
        views.push([v, h.label, h.id === 'show' ? SHOW_VIEWS[i] : (h.views.length > 1 ? `View ${i + 1}` : '')]);
      }));
      fullRows(views).forEach(([v, label, meta]) => grid.append(card(v, 'contain', label, meta)));
    } else if (tab === 'rooms') {
      fullRows((MEDIA.rooms || []).filter((r) => room === 'All' || r.room === room))
        .forEach((r) => grid.append(card(r, '', r.room, r.home)));
    } else {
      const size = (a) => (a.size_m ? `${a.size_m.map((x) => x.toFixed(2)).join(' × ')} m` : '');
      const latest = MEDIA.latest_assets || {};
      if ((latest.items || []).length) {
        grid.append(groupHead('Refrigerators',
          'Each checked from four views for its functional front, at native size. Click a card for all four views.'));
        noLoneCard(latest.items).forEach((a) => grid.append(card(a, 'latest', a.label, size(a))));
        grid.append(groupHead('Show-home assets', 'The furniture of the show home, at native scale.'));
      }
      noLoneCard(MEDIA.assets || []).forEach((a) => grid.append(card(a, 'asset', a.label, size(a))));
    }
  };
  wide.addEventListener('change', () => renderGallery());
  if (roomBox) {
    // a room type with a single picture gets no chip of its own (it would show one lone card); it stays under All
    const count = {};
    (MEDIA.rooms || []).forEach((r) => { count[r.room] = (count[r.room] || 0) + 1; });
    ROOM_ORDER.filter((r) => r === 'All' || (count[r] || 0) >= 2).forEach((r) => {
      const b = el('button', '', r);
      b.type = 'button';
      b.setAttribute('aria-pressed', String(r === room));
      b.addEventListener('click', () => {
        room = r;
        $$('button', roomBox).forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
        renderGallery();
      });
      roomBox.append(b);
    });
  }
  $$('#gallery .tabs button').forEach((b) => b.addEventListener('click', () => {
    $$('#gallery .tabs button').forEach((x) => x.setAttribute('aria-selected', String(x === b)));
    tab = b.dataset.tab;
    renderGallery();
  }));
  renderGallery();

  // ---- BibTeX copy (clipboard API, with a selection fallback for file:// previews)
  $$('[data-copy]').forEach((btn) => btn.addEventListener('click', async () => {
    const node = $(`#${btn.dataset.copy}`);
    try {
      await navigator.clipboard.writeText(node.textContent);
    } catch (err) {
      const range = document.createRange();
      range.selectNodeContents(node);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      document.execCommand('copy');
      sel.removeAllRanges();
    }
    btn.textContent = 'Copied';
    btn.classList.add('done');
    setTimeout(() => { btn.textContent = 'Copy'; btn.classList.remove('done'); }, 1600);
  }));

  // ---- navigation: mark the section in view
  const links = $$('.nav-sections a');
  const navObs = new IntersectionObserver((entries) => {
    entries.forEach((e) => {
      if (e.isIntersecting) links.forEach((a) => a.classList.toggle('active', a.getAttribute('href') === `#${e.target.id}`));
    });
  }, { rootMargin: '-40% 0px -55% 0px' });
  links.forEach((a) => { const s = $(a.getAttribute('href')); if (s) navObs.observe(s); });
})();
