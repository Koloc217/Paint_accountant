/* Statistics. */

import { t } from '../i18n.js';
import { api, countPaints, countPots, h } from './core.js';
import { onLeave } from './router.js';
import { pageHead } from './shared.js';
import { paintHeatmap, repeatedLocations, shadePlot, storageCharts } from './stats-charts.js';

export async function viewStats(mount) {
  document.body.classList.add('wide-stats');
  onLeave(() => document.body.classList.remove('wide-stats'));

  const d = await api('GET', '/stats');
  const tot = d.totals;

  const paintsHref = params => '#/?' + new URLSearchParams(params);
  const tile = (value, label, href = null) => h(href ? 'a' : 'div', { class: 'stat-tile', href },
    h('div', { class: 'stat-value' }, value),
    h('div', { class: 'muted small' }, label));

  /** Horizontal bars; an item with href is a link. */
  const bars = (items, { value, label, note, href = null, color = null, segments = null }) => {
    const max = Math.max(1, ...items.map(value));
    return h('div', { class: 'bars' }, items.map(it => h(href ? 'a' : 'div', { class: 'bar-row', href: href ? href(it) : null },
      h('span', { class: 'bar-label' }, label(it)),
      h('span', { class: 'bar-track' }, value(it) > 0 ? h('span', {
        class: segments ? 'bar-fill bar-fill-segmented' : 'bar-fill',
        style: `width:${100 * value(it) / max}%` + (color ? `;background:${color(it)}` : ''),
      }, segments ? segments(it) : null) : null),
      h('span', { class: 'bar-value' }, note ? note(it) : value(it)))));
  };
  const section = (title, ...body) => h('div', { class: 'stat-block' }, h('h2', null, title), h('div', { class: 'panel' }, ...body));
  const pct = n => (tot.pots ? Math.round(100 * n / tot.pots) : 0);

  // where the pots lie
  const places = d.storages.map(s => ({
    label: (s.at_hand ? '✋ ' : '📦 ') + s.name, pots: s.pots, href: `#/storage/${s.id}`,
    storageId: s.id, manufacturers: s.manufacturers, colors: s.colors,
  }));
  if (d.without_storage.pots) places.push({
    label: t('без хранилища'), pots: d.without_storage.pots, href: null,
    storageId: null, manufacturers: d.without_storage_manufacturers, colors: d.without_storage_colors,
  });
  const colorGroups = d.colors.matrix.groups.map(group => ({ ...group, name: t(group.name) }));
  const storageColors = [...colorGroups, { id: 'no_color', name: t('Без цвета') }]
    .filter(group => places.some(place => place.colors[group.id]));
  const colorStyle = group => `--stock-color:${group.color || 'var(--stock-color-missing)'}`;
  const storageTotals = places.length ? h('div', { class: 'stats-chart-layout storage-totals' },
    bars(places, {
      value: x => x.pots, label: x => x.label, href: x => x.href, note: x => `${x.pots} · ${pct(x.pots)}%`,
      segments: place => storageColors.filter(group => place.colors[group.id]).map(group => {
        const quantity = place.colors[group.id];
        const label = `${group.name} · ${countPots(quantity)}`;
        return h('span', {
          class: 'stock-chart-segment', style: `width:${100 * quantity / place.pots}%;${colorStyle(group)}`,
          role: 'img', 'aria-label': label, title: label,
        });
      }),
    }),
    storageColors.length ? h('div', { class: 'storage-mix-legend muted small' },
      storageColors.map(group => h('span', {
        class: 'stock-chart-count', style: colorStyle(group),
      }, group.name))) : null) : null;
  const where = section(t('Где лежат банки'),
    tot.pots ? storageCharts(places, d.manufacturers, storageTotals, paintsHref) : storageTotals,
    d.empty_storages ? h('p', { class: 'muted small', style: 'margin:10px 0 0' }, t('Пустых хранилищ: {0}', d.empty_storages)) : null);

  // one paint, several pots
  const rep = d.repeated;
  const topRepeats = rep.top.length ? bars(rep.top, {
    value: x => x.pots, label: x => `${x.name} · ${x.manufacturer}`, href: x => `#/paint/${x.id}`,
    note: x => `×${x.pots}`, color: x => x.hex || null,
  }) : null;
  const repeats = section(t('Несколько банок одной краски'),
    rep.paints
      ? h('p', { class: 'muted small', style: 'margin:0 0 10px' }, t('{0} с несколькими банками, лишних банок: {1}. В нескольких местах: {2}.', countPaints(rep.paints), rep.extra_pots, rep.spread))
      : h('p', { class: 'muted', style: 'margin:0' }, t('Повторов нет')),
    repeatedLocations(rep.spread_paints, d.storages, topRepeats));

  // probably the same paint entered twice
  const twins = section(t('Возможные дубликаты записей'),
    h('p', { class: 'muted small', style: 'margin:0 0 10px' }, t('Одинаковые производитель и название, но отдельные записи (код, штрихкод). Откройте краску и нажмите «Объединить».')),
    d.possible_duplicates.length
      ? h('div', { class: 'card-list' }, d.possible_duplicates.map(g => h('div', { class: 'twin' },
        h('div', { class: 'name' }, `${g.name} · ${g.manufacturer}`),
        h('div', { class: 'twin-items' }, g.paints.map(x => h('a', { class: 'chip plain', href: `#/paint/${x.id}` },
          `${x.code || t('без кода')} · ${countPots(x.pots)}${x.barcode ? ' · ' + x.barcode : ''}`))))))
      : h('p', { class: 'muted', style: 'margin:0' }, t('Не нашлось')),
    d.possible_duplicates_total > d.possible_duplicates.length
      ? h('p', { class: 'muted small', style: 'margin:10px 0 0' }, t('и ещё {0}', d.possible_duplicates_total - d.possible_duplicates.length)) : null);

  const stockSeries = [
    { key: 'in_stock', label: t('Есть в наличии'), inStock: true },
    { key: 'out_of_stock', label: t('Закончились'), inStock: false },
  ];
  const maxMakerPaints = Math.max(1, ...d.manufacturers.map(m => m.paints));
  const makerRows = [...d.manufacturers].sort((a, b) => b.out_of_stock - a.out_of_stock).map(m => {
    const segments = stockSeries.map(({ key, label, inStock }) => ({
      key, count: m[key],
      href: paintsHref({ manufacturer_id: m.id, in_stock: inStock }),
      title: `${m.name} · ${label} · ${countPaints(m[key])}`,
    }));
    return h('div', { class: 'stock-chart-row' },
      h('div', { class: 'stock-chart-header' },
        h('span', { class: 'bar-label' }, m.name),
        h('span', { class: 'stock-chart-counts' }, segments.map(s => h(s.count ? 'a' : 'span', {
          class: `stock-chart-count ${s.key}`, href: s.count ? s.href : null,
          'aria-label': s.title,
        }, s.count)))),
      h('div', { class: 'stock-chart-track' }, segments.filter(s => s.count).map(s => h('a', {
        class: `stock-chart-segment ${s.key}`, href: s.href,
        title: s.title, 'aria-label': s.title, tabindex: '-1',
        style: `width:${100 * s.count / maxMakerPaints}%`,
      }))));
  });
  const makers = makerRows.length ? section(t('Наличие по производителям'),
    h('div', { class: 'stock-chart-legend muted small' },
      stockSeries.map(s => h('span', { class: `stock-chart-count ${s.key}` }, s.label))),
    h('div', { class: 'stock-chart' }, makerRows)) : null;
  makers?.classList.add('stats-wide');

  const tags = d.tags.length ? section(t('По тегам'), bars(d.tags, {
    value: x => x.paints, label: x => x.name, color: x => x.color,
    href: x => paintsHref({ tag_id: x.id }),
  })) : null;

  // Color palette / spectrum / wheel (Base vs Metallics)
  const colorBlock = (col, title, palette) => {
    if (!col || (!col.total_with_color && !col.without_color)) return null;
    const totColor = col.total_with_color;
    const total = totColor + col.without_color;
    const coverage = h('p', { class: 'palette-coverage muted small' },
      t('HEX указан у {0} из {1} красок ({2}%)', totColor, total, Math.round(100 * totColor / total)));
    const uncolored = col.without_color
      ? h('a', { class: 'muted small stat-link', href: paintsHref({ palette, no_color: true }) },
        t('Без цвета: {0}', col.without_color))
      : null;
    if (!col.total_with_color) {
      return section(title, h('div', { class: 'palette-layout' }, coverage, uncolored));
    }

    // SVG donut wheel
    const r = 44;
    const c = 2 * Math.PI * r;
    let offset = 0;
    const slices = col.groups.map(g => {
      const len = (g.paints / totColor) * c;
      const el = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      el.setAttribute('cx', '60');
      el.setAttribute('cy', '60');
      el.setAttribute('r', String(r));
      el.setAttribute('fill', 'transparent');
      el.setAttribute('stroke', g.color);
      el.setAttribute('stroke-width', '18');
      el.setAttribute('stroke-dasharray', `${len.toFixed(2)} ${(c - len).toFixed(2)}`);
      el.setAttribute('stroke-dashoffset', `${(-offset).toFixed(2)}`);
      el.innerHTML = `<title>${t(g.name)}: ${countPaints(g.paints)} (${Math.round(100 * g.paints / totColor)}%)</title>`;
      offset += len;
      return el;
    });

    const svgWheel = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svgWheel.setAttribute('class', 'wheel-svg');
    svgWheel.setAttribute('viewBox', '0 0 120 120');
    const gRotate = document.createElementNS('http://www.w3.org/2000/svg', 'g');
    gRotate.setAttribute('transform', 'rotate(-90 60 60)');
    slices.forEach(s => gRotate.appendChild(s));
    svgWheel.appendChild(gRotate);

    const txtCount = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    txtCount.setAttribute('x', '60');
    txtCount.setAttribute('y', '56');
    txtCount.setAttribute('text-anchor', 'middle');
    txtCount.setAttribute('class', 'wheel-text-count');
    txtCount.textContent = String(totColor);
    svgWheel.appendChild(txtCount);

    const txtLbl = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    txtLbl.setAttribute('x', '60');
    txtLbl.setAttribute('y', '72');
    txtLbl.setAttribute('text-anchor', 'middle');
    txtLbl.setAttribute('class', 'wheel-text-lbl');
    txtLbl.textContent = t('с цветом');
    svgWheel.appendChild(txtLbl);

    // Spectrum strip
    const spectrumBar = h('div', { class: 'spectrum-bar' },
      col.groups.map(g => h('div', {
        class: 'spectrum-slice',
        style: `width:${(100 * g.paints / totColor).toFixed(2)}%;background:${g.color}`,
        title: `${t(g.name)}: ${countPaints(g.paints)} (${Math.round(100 * g.paints / totColor)}%)`,
      })));

    // Group rows with real paint swatches
    const groupRows = h('div', { class: 'palette-groups' },
      col.groups.map(g => {
        const name = t(g.name);
        const swatchId = `palette-${palette}-${g.id}`;
        const swatches = h('div', { class: 'color-swatches', id: swatchId },
          g.samples.map(p => {
            const label = `${p.name} · ${p.manufacturer}${p.code ? ' · ' + p.code : ''}`;
            return h('a', {
              class: 'swatch-dot', href: `#/paint/${p.id}`, style: `background:${p.hex}`,
              title: label, 'aria-label': label,
            });
          }));
        const toggle = h('button', {
          type: 'button', class: 'color-swatches-toggle', 'aria-expanded': 'false',
          'aria-controls': swatchId, 'aria-label': t('Образцы группы «{0}»', name),
          onclick: e => {
            const button = e.currentTarget;
            button.setAttribute('aria-expanded', String(button.getAttribute('aria-expanded') === 'false'));
          },
        }, h('span', { 'aria-hidden': 'true' }, '▾'));
        return h('div', { class: 'color-group-row' },
          h('a', { class: 'color-group-link', href: paintsHref({ palette, color_group: g.id }) },
            h('span', { class: 'color-dot', style: `background:${g.color}` }),
            h('span', { class: 'color-name' }, name),
            h('span', { class: 'color-count' }, `${g.paints} · ${Math.round(100 * g.paints / totColor)}%`)),
          toggle, swatches);
      }));

    return section(title,
      h('div', { class: 'palette-layout' },
        spectrumBar,
        coverage,
        h('div', { class: 'palette-body' },
          h('div', { class: 'wheel-wrap' }, svgWheel),
          groupRows),
        uncolored));
  };

  const baseCol = (d.colors && d.colors.base) || d.colors;
  const metCol = d.colors && d.colors.metallic;
  const baseBlock = colorBlock(baseCol, t('Базовые'), 'base');
  const metBlock = colorBlock(metCol, t('Металлики'), 'metallic');
  const colorPair = baseBlock || metBlock ? h('div', { class: 'palette-pair' }, baseBlock, metBlock) : null;
  const colorAnalysis = d.colors.shades.length ? h('div', { class: 'stats-wide' },
    section(t('Цвет × Тип краски'), paintHeatmap(d.colors.matrix, paintsHref)),
    section(t('Тон × Светлота'), shadePlot(d.colors.shades))) : null;

  const tidy = d.tidy || {};
  const tidyItems = [
    tidy.no_tag ? ['no_tags', t('Без тега: {0}', tidy.no_tag)] : null,
    tidy.no_color ? ['no_color', t('Без цвета: {0}', tidy.no_color)] : null,
    tidy.no_barcode ? ['no_barcode', t('Без штрихкода: {0}', tidy.no_barcode)] : null,
  ].filter(Boolean);

  const tidyTile = tidyItems.length
    ? h('div', { class: 'stat-tile stat-tile-tidy' + (tidyItems.length >= 3 ? ' many' : '') },
        tidyItems.map(([filter, label]) => h('a', {
          class: 'stat-tidy-line stat-link', href: paintsHref({ [filter]: true }),
        }, label)))
    : h('div', { class: 'stat-tile', title: t('всё в порядке') },
        h('div', { class: 'stat-value', style: 'color: var(--accent);' }, '✓'),
        h('div', { class: 'muted small' }, t('всё в порядке')));

  const assigned = d.series.filter(s => s.paint_count);
  const seriesBlock = assigned.length ? section(t('Краски по сериям'), bars(assigned, {
    value: s => s.paint_count, label: s => s.manufacturer + ' · ' + s.name,
    href: s => paintsHref({ series_id: s.id }),
  })) : null;
  const blocks = [where, tags, colorPair, colorAnalysis, repeats, twins, seriesBlock, makers].filter(Boolean);
  const sections = h('div', { class: 'stat-blocks' }, ...blocks);

  mount(h('div', { class: 'stats-view' }, pageHead(t('Статистика'), null),
    h('div', { class: 'stat-grid' },
      tile(tot.paints, t('красок')),
      tile(tot.pots, t('банок')),
      tile(tot.storages, t('хранилищ')),
      tile(tot.in_stock, t('Есть в наличии'), paintsHref({ in_stock: true })),
      tile(tot.out_of_stock, t('Закончились'), paintsHref({ in_stock: false })),
      tidyTile),
    sections));
}
