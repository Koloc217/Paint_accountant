import { LANG, paintTypeName, t } from '../i18n.js';
import { countPaints, countPots, h } from './core.js';
import { segButtons } from './shared.js';

const MAKER_COLORS = ['#487bc6', '#bc5b38', '#518443', '#a15ca2', '#b28830', '#277c7d'];
const share = new Intl.NumberFormat(LANG, { style: 'percent', maximumFractionDigits: 1 });

export function storageCharts(places, makers, totals, paintsHref) {
  const stockedMakers = makers.filter(m => m.pots);
  const leaders = stockedMakers.slice(0, MAKER_COLORS.length);
  const colors = new Map(leaders.map((m, i) => [m.id, MAKER_COLORS[i]]));
  const legend = h('div', { class: 'storage-mix-legend muted small' },
    leaders.map(m => h('a', {
      class: 'stock-chart-count', style: `--stock-color:${colors.get(m.id)}`,
      href: paintsHref({ manufacturer_id: m.id }),
    }, m.name)),
    stockedMakers.length > leaders.length ? h('span', {
      class: 'stock-chart-count', style: '--stock-color:var(--muted)',
    }, t('Остальные производители')) : null);
  const mix = h('div', { class: 'storage-mix', hidden: true }, legend, places.filter(p => p.pots).map(p => {
    const segments = p.manufacturers.filter(m => colors.has(m.id));
    const other = p.pots - segments.reduce((sum, m) => sum + m.pots, 0);
    if (other) segments.push({ name: t('Остальные производители'), pots: other });
    const makerLabel = m => `${m.name} · ${countPots(m.pots)} · ${share.format(m.pots / p.pots)}`;
    const storageFilter = p.storageId === null ? { no_storage: true } : { storage_id: p.storageId };

    return h('div', null,
      h('div', { class: 'stock-chart-header' },
        h(p.href ? 'a' : 'span', { class: 'bar-label', href: p.href }, p.label),
        h('span', { class: 'bar-value' }, countPots(p.pots))),
      h('div', { class: 'stock-chart-track', 'aria-hidden': 'true' },
        segments.map(m => h('span', {
          class: 'stock-chart-segment',
          style: `width:${100 * m.pots / p.pots}%;--stock-color:${colors.get(m.id) || 'var(--muted)'}`,
          title: makerLabel(m),
        }))),
      h('details', { class: 'storage-mix-detail small' },
        h('summary', null, t('Состав по производителям')),
        h('ul', null, p.manufacturers.map(m => h('li', {
          class: 'stock-chart-count', style: `--stock-color:${colors.get(m.id) || 'var(--muted)'}`,
        }, h('a', { href: paintsHref({ manufacturer_id: m.id, ...storageFilter }) }, makerLabel(m)))))));
  }));
  const options = [['total', t('Всего банок')], ['mix', t('Состав по производителям')]];
  const mode = segButtons(t('Режим статистики хранилищ'), options, 'total', value => {
    const byMaker = value === 'mix';
    totals.hidden = byMaker;
    mix.hidden = !byMaker;
    mode.querySelectorAll('button').forEach((button, i) => {
      button.setAttribute('aria-pressed', String(options[i][0] === value));
    });
  });
  return h('div', { class: 'stats-chart-layout' }, mode, totals, mix);
}

export function repeatedLocations(paints, storages, top) {
  if (!paints.length) return top;
  const storageById = new Map(storages.map(s => [s.id, s]));
  const spread = h('div', { class: 'spread-paints', hidden: true },
    paints.map(p => h('div', { class: 'spread-paint' },
      h('a', { href: `#/paint/${p.id}` },
        [p.name, p.manufacturer, p.code].filter(Boolean).join(' · ')),
      h('div', { class: 'spread-locations muted small' }, p.locations.map(l => {
        const storage = storageById.get(l.storage_id);
        const href = storage ? `#/storage/${storage.id}` : null;
        const name = storage ? (storage.at_hand ? '✋ ' : '') + storage.name : t('Без хранилища');
        return h(href ? 'a' : 'span', { class: 'spread-location', href }, `${name} · ×${l.pots}`);
      })))));
  return h('div', { class: 'stats-chart-layout' },
    h('label', { class: 'stats-chart-toggle' },
      h('input', { type: 'checkbox', onchange: e => {
        top.hidden = e.target.checked;
        spread.hidden = !e.target.checked;
      } }), t('В нескольких местах')),
    top, spread);
}

export function paintHeatmap(matrix, paintsHref) {
  const types = matrix.types;
  const grid = h('div', { class: 'heatmap-scroll' });
  function draw(stockOnly) {
    const field = stockOnly ? 'in_stock' : 'paints';
    const max = Math.max(1, ...matrix.groups.flatMap(g => Object.values(g.cells).map(c => c[field])));
    grid.replaceChildren(h('table', { class: 'paint-heatmap', 'aria-label': t('Цвет × Тип краски') },
      h('thead', null, h('tr', null,
        h('th', { scope: 'col' }, t('Цвет')),
        types.map(type => h('th', { scope: 'col' }, paintTypeName(type))))),
      h('tbody', null, matrix.groups.map(g => h('tr', null,
        h('th', { scope: 'row' },
          h('span', { class: 'color-dot', style: `background:${g.color}` }), t(g.name)),
        types.map(type => {
          const count = g.cells[type]?.[field] || 0;
          if (!count) return h('td', { class: 'heatmap-zero' }, '0');
          const filters = { color_group: g.id, paint_type: type };
          if (stockOnly) filters.in_stock = true;
          return h('td', null, h('a', {
            href: paintsHref(filters),
            style: `--heat:${Math.round(12 + 46 * Math.sqrt(count / max))}%`,
            'aria-label': `${t(g.name)} · ${paintTypeName(type)} · ${countPaints(count)}`,
          }, count));
        }))))));
  }
  const options = h('select', {
    class: 'input', 'aria-label': t('Наличие для тепловой карты'),
    onchange: e => draw(e.target.value === 'stock'),
  }, h('option', { value: 'all' }, t('Все с HEX')),
  h('option', { value: 'stock' }, t('В наличии с HEX')));
  draw(false);
  return h('div', { class: 'stats-chart-layout' }, options,
    h('div', { class: 'muted small' }, t('Каждая краска учитывается в одном типе по её тегам.')), grid);
}

export function shadePlot(shades) {
  const points = new Map();
  for (const paint of shades) {
    const key = `${paint.hue}/${paint.lightness}`;
    if (!points.has(key)) points.set(key, []);
    points.get(key).push(paint);
  }
  const details = h('div', { class: 'shade-paints small', 'aria-live': 'polite' });
  const paintName = p => `${p.name} · ${p.manufacturer} · ${p.hex}`;
  const chromatic = [];
  const neutral = [];
  for (const group of points.values()) {
    const p = group[0];
    const overlapping = group.length > 1;
    const label = overlapping ? countPaints(group.length) : paintName(p);
    const dot = h(overlapping ? 'button' : 'a', {
      type: overlapping ? 'button' : null,
      class: 'shade-point' + (overlapping ? ' shade-multiple' : ''),
      href: overlapping ? null : `#/paint/${p.id}`,
      title: label, 'aria-label': label,
      style: `--x:${p.hue === null ? 50 : p.hue / 3.6}%;--y:${100 - p.lightness}%;--shade:${p.hex}`,
      onclick: overlapping ? () => {
        details.replaceChildren(
          h('strong', null, t('Краски в точке')),
          ...group.map(item => h('a', { href: `#/paint/${item.id}` }, paintName(item))));
        details.querySelector('a').focus();
      } : null,
    }, overlapping ? group.length : null);
    (p.hue === null ? neutral : chromatic).push(dot);
  }
  return h('div', { class: 'shade-chart' },
    h('span', { class: 'shade-axis-name muted small' }, t('Светлота')),
    h('div', { class: 'shade-ticks muted small', 'aria-hidden': 'true' },
      ['100%', '75%', '50%', '25%', '0%'].map(text => h('span', null, text))),
    h('div', { class: 'shade-area' }, chromatic),
    h('div', { class: 'shade-area shade-neutrals', role: 'group', 'aria-label': t('Нейтральные') }, neutral),
    h('div', { class: 'shade-hue-axis muted small' },
      h('div', { class: 'shade-hue-key', 'aria-hidden': 'true' }),
      h('div', { class: 'shade-hue-ticks', 'aria-hidden': 'true' },
        ['0°', '60°', '120°', '180°', '240°', '300°', '360°'].map(text => h('span', null, text))),
      t('Тон')),
    h('span', { class: 'shade-neutral-label muted small' }, t('Нейтральные')),
    details);
}
