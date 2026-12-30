/* A paint's page: adding a new one and editing. */

import { LANG, t } from '../i18n.js';
import { api, ApiError, copyText, countPots, explain, h, normHex, toast } from './core.js';
import {
  addPots, askAboutDuplicate, confirmDialog, deleteButton, isDuplicate, isPaintExists, locationsEditor,
  mergeDialog, pageHead, placementBody, placementSelect, setSwatch, showNotice, swatch, toggleChip,
} from './shared.js';
import { goBack } from './router.js';
import { lastManufacturer, photoRecognizer, rememberManufacturer } from './photo.js';

export async function viewPaintForm(mount, id, prefillStorage = null) {
  const [tags, storages, makers, paint, photo, info, series] = await Promise.all([
    api('GET', '/tags'),
    api('GET', '/storages'),
    api('GET', '/manufacturers'),
    id ? api('GET', `/paints/${id}`) : Promise.resolve(null),
    id ? Promise.resolve(null) : api('GET', '/recognize').catch(() => null),
    api('GET', '/info').catch(() => ({})),
    api('GET', '/series'),
  ]);
  const lookupOn = !!(info.lookup && info.lookup.upcitemdb);
  const isNew = !paint;
  const p = paint || {
    name: '', manufacturer_id: lastManufacturer(makers), code: '', hex: null, tags: [],
  };
  const selectedTags = new Set(p.tags.map(tg => tg.id));

  const name = h('input', { class: 'input', id: 'f-name', required: true, maxlength: 200, value: p.name, autocomplete: 'off' });
  // manufacturer: pick from the list, or add a new one right here
  const NEW = '__new';
  const maker = h('select', { class: 'input', id: 'f-maker' },
    h('option', { value: '' }, t('— выберите —')),
    makers.map(m => h('option', { value: String(m.id), selected: m.id === p.manufacturer_id }, m.name)),
    h('option', { value: NEW }, t('＋ Новый производитель…')));
  let prevMaker = maker.value;
  const newMakerInput = h('input', { class: 'input grow', id: 'f-new-maker', maxlength: 100, placeholder: t('Название производителя'), autocomplete: 'off' });
  const newMakerBox = h('div', { class: 'row', hidden: true, style: 'margin-top:8px' },
    newMakerInput,
    h('button', { type: 'button', class: 'btn', onclick: () => addMaker() }, t('Добавить')),
    h('button', { type: 'button', class: 'btn ghost', onclick: () => { maker.value = prevMaker; newMakerBox.hidden = true; } }, t('Отмена')));
  maker.addEventListener('change', () => {
    if (maker.value === NEW) {
      newMakerBox.hidden = false;
      newMakerInput.value = '';
      newMakerInput.focus();
    } else {
      prevMaker = maker.value;
      newMakerBox.hidden = true;
    }
  });
  newMakerInput.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); addMaker(); } });

  function selectMaker(id) {
    const changed = maker.value !== String(id);
    maker.value = String(id);
    if (changed) drawSeries();
    prevMaker = maker.value;
    newMakerBox.hidden = true;
  }

  async function addMaker() {
    const value = newMakerInput.value.trim();
    if (!value) { newMakerInput.focus(); return; }
    try {
      const created = await api('POST', '/manufacturers', { name: value });
      // keep the list alphabetical; the "new" option stays last
      const options = [...maker.options].filter(o => o.value && o.value !== NEW);
      const before = options.find(o => o.textContent.localeCompare(created.name, 'ru', { sensitivity: 'base' }) > 0);
      maker.insertBefore(h('option', { value: String(created.id) }, created.name), before || maker.querySelector(`option[value="${NEW}"]`));
      selectMaker(created.id);
      toast(t('Производитель «{0}» добавлен', created.name), 'ok');
    } catch (err) {
      const existing = [...maker.options].find(o => o.value !== NEW && o.textContent.toLowerCase() === value.toLowerCase());
      if (err.status === 409 && existing) {
        selectMaker(existing.value);
        toast(t('Такой производитель уже есть — выбрали его'), '');
      } else {
        toast(explain(err), 'err');
      }
    }
  }
  const seriesSelect = h('select', { class: 'input', id: 'f-series' });
  const seriesName = h('input', { class: 'input grow', maxlength: 100,
    placeholder: t('Название серии'), 'aria-label': t('Название серии') });
  const addSeriesBtn = h('button', { type: 'button', class: 'btn', onclick: addSeries }, t('Добавить'));
  const seriesBox = h('div', { class: 'row', hidden: true, style: 'margin-top:8px' },
    seriesName, addSeriesBtn,
    h('button', { type: 'button', class: 'btn ghost', onclick: () => drawSeries(previousSeries) }, t('Отмена')));
  let previousSeries = '';
  function drawSeries(value = '') {
    seriesBox.hidden = true;
    seriesSelect.disabled = !Number(maker.value);
    const options = series.filter(s => s.manufacturer_id === Number(maker.value));
    seriesSelect.replaceChildren(
      h('option', { value: '' }, seriesSelect.disabled ? t('Выберите производителя') : t('Без серии')),
      ...options.map(s => h('option', { value: String(s.id) }, s.name)),
      h('option', { value: NEW }, t('＋ Новая серия…')));
    previousSeries = options.some(s => s.id === Number(value)) ? String(value) : '';
    seriesSelect.value = previousSeries;
  }
  async function addSeries() {
    const value = seriesName.value.trim();
    if (!value || addSeriesBtn.disabled) return seriesName.focus();
    const manufacturer_id = Number(maker.value);
    addSeriesBtn.disabled = true;
    try {
      const item = await api('POST', '/series', { manufacturer_id, name: value });
      series.push(item);
      if (Number(maker.value) === manufacturer_id && seriesSelect.value === NEW) drawSeries(item.id);
      toast(t('Серия добавлена'), 'ok');
    } catch (err) {
      toast(explain(err, t('Такое название уже есть')), 'err');
    } finally { addSeriesBtn.disabled = false; }
  }
  seriesSelect.onchange = () => {
    seriesBox.hidden = seriesSelect.value !== NEW;
    if (seriesBox.hidden) previousSeries = seriesSelect.value;
    else { seriesName.value = ''; seriesName.focus(); }
  };
  seriesName.onkeydown = e => {
    if (e.key === 'Enter') { e.preventDefault(); addSeries(); }
  };
  maker.addEventListener('change', () => { if (maker.value !== NEW) drawSeries(); });
  drawSeries(p.series_id);

  const code = h('input', { class: 'input', id: 'f-code', maxlength: 50, value: p.code || '', autocomplete: 'off' });
  const barcode = h('input', { class: 'input', id: 'f-barcode', maxlength: 100, value: p.barcode || '', inputmode: 'numeric', autocomplete: 'off' });

  // color: text field + native picker + preview, kept in sync
  const preview = swatch(p.hex);
  const hexText = h('input', {
    class: 'input', id: 'f-hex', value: p.hex || '', maxlength: 7, placeholder: '#rrggbb',
    autocomplete: 'off', autocapitalize: 'off', spellcheck: false,
  });
  const picker = h('input', { type: 'color', class: 'color-picker', value: p.hex || '#808080', 'aria-label': t('Выбрать цвет') });
  hexText.addEventListener('input', () => {
    const n = normHex(hexText.value);
    hexText.classList.toggle('invalid', n === null);
    if (n) { picker.value = n; setSwatch(preview, n); } else if (n === '') setSwatch(preview, null);
  });
  picker.addEventListener('input', () => {
    hexText.value = picker.value;
    hexText.classList.remove('invalid');
    setSwatch(preview, picker.value);
  });
  const clearColor = h('button', { type: 'button', class: 'icon-btn', title: t('Без цвета'), 'aria-label': t('Без цвета'), onclick: () => { hexText.value = ''; hexText.classList.remove('invalid'); setSwatch(preview, null); } }, '✕');

  const qty = h('input', { class: 'input', id: 'f-qty', type: 'number', min: 0, step: 1, inputmode: 'numeric', value: '1' });
  const step = d => { qty.value = String(Math.max(0, (parseInt(qty.value, 10) || 0) + d)); };
  const placement = placementSelect(storages, prefillStorage, { id: 'f-storage' });

  const tagChips = new Map();
  const tagPicker = h('div', { class: 'tag-picker' }, tags.map(tg => {
    const chip = toggleChip(tg.name, {
      color: tg.color,
      pressed: selectedTags.has(tg.id),
      onToggle: v => { v ? selectedTags.add(tg.id) : selectedTags.delete(tg.id); },
    });
    tagChips.set(tg.id, chip);
    return chip;
  }));
  function setTag(tagId, on) {
    const chip = tagChips.get(tagId);
    if (!chip) return;
    on ? selectedTags.add(tagId) : selectedTags.delete(tagId);
    chip.setAttribute('aria-pressed', String(on));
  }

  // ---- online lookup of the barcode (UPCitemdb; a setting, the request is made by the server)
  const lookupBtn = h('button', { type: 'button', class: 'icon-btn lookup-btn', title: t('Найти штрихкод в UPCitemdb'), 'aria-label': t('Найти штрихкод в UPCitemdb') }, '🔎');
  const lookupBox = h('div', { class: 'panel lookup-box', hidden: true });
  let lookupTags = [];
  function proposeMaker(text) {
    maker.value = NEW;
    newMakerBox.hidden = false;
    newMakerInput.value = text;
    newMakerInput.focus();
  }
  function lookupProblem(err) {
    const c = err instanceof ApiError && err.detail ? err.detail.code : null;
    if (c === 'lookup_limit') return t('Бесплатные запросы UPCitemdb на сегодня закончились (100 в день)');
    if (c === 'lookup_too_fast') return t('Слишком часто — UPCitemdb просит подождать минуту');
    if (c === 'lookup_disabled') return t('Поиск в UPCitemdb выключен в настройках');
    if (c === 'lookup_bad_barcode') return t('Штрихкод для поиска — 8, 12, 13 или 14 цифр');
    if (c === 'lookup_unreachable') return t('Запрос не ушёл: {0}', err.message);
    if (c === 'lookup_config') return t('Настройка прокси неверна: {0}', err.message);
    return explain(err);
  }
  /** Ask UPCitemdb about the barcode (the one given, or the one in the field) and fill empty fields. */
  async function lookupOnline(scanned) {
    if (scanned && !barcode.value.trim()) barcode.value = scanned;
    const value = (scanned || barcode.value).trim();
    if (!value) { barcode.focus(); toast(t('Сначала введите или отсканируйте штрихкод'), 'warn'); return; }
    lookupBtn.disabled = true;
    lookupBox.hidden = false;
    lookupBox.replaceChildren(h('span', { class: 'muted' }, t('Ищу {0} в UPCitemdb…', value)));
    lookupBox.scrollIntoView({ block: 'nearest' });
    try {
      const data = await api('GET', `/lookup/upcitemdb?barcode=${encodeURIComponent(value)}`);
      const left = data.remaining == null ? null
        : h('div', { class: 'muted small' }, t('Осталось запросов на сегодня: {0}', data.remaining));
      if (!data.found) {
        // replaceChildren() would print a missing part as the word "null"
        lookupBox.replaceChildren(...[h('b', null, t('UPCitemdb не знает штрихкод {0}', data.barcode)),
          h('div', { class: 'muted small' }, t('Заполните поля вручную или по фото этикетки.')), left].filter(Boolean));
        return;
      }
      const s = data.suggestion;
      const filled = [];
      lookupTags.forEach(tg => setTag(tg, false));
      lookupTags = [];
      let otherName = null;
      if (s.name && !name.value.trim()) { name.value = s.name; filled.push(t('название')); }
      else if (s.name && s.name !== name.value.trim()) otherName = s.name;
      if (s.manufacturer && (isNew || !maker.value)) {
        if (!maker.querySelector(`option[value="${s.manufacturer.id}"]`)) {
          maker.insertBefore(h('option', { value: String(s.manufacturer.id) }, s.manufacturer.name), maker.querySelector(`option[value="${NEW}"]`));
        }
        selectMaker(s.manufacturer.id);
        filled.push(t('производитель'));
      } else if (s.new_manufacturer && isNew) {
        proposeMaker(s.new_manufacturer);
      }
      if (s.code && !code.value.trim()) { code.value = s.code; filled.push(t('код')); }
      lookupTags = s.tag_ids.filter(tg => tagChips.has(tg) && !selectedTags.has(tg));
      lookupTags.forEach(tg => setTag(tg, true));
      if (lookupTags.length) filled.push(lookupTags.length === 1 ? t('тег') : t('теги'));
      const item = data.item;
      lookupBox.replaceChildren(...[
        h('b', null, filled.length ? t('Заполнено: ') + filled.join(', ') : t('Нашлось, но новых полей не заполнено')),
        h('div', { class: 'small' }, 'UPCitemdb: ', item.title || '—', item.brand ? ` · ${item.brand}` : ''),
        s.range_only ? h('div', { class: 'muted small' }, photo && photo.available
          ? t('Это объявление на всю линейку — названия и тегов в нём нет. Снимите этикетку или впишите сами.')
          : t('Это объявление на всю линейку — названия и тегов в нём нет, впишите сами.')) : null,
        s.new_manufacturer && isNew
          ? h('div', { class: 'muted small' }, t('Производителя «{0}» ещё нет в списке — добавьте его или выберите другого.', s.new_manufacturer)) : null,
        otherName ? h('button', { type: 'button', class: 'btn small-btn', style: 'margin-top:6px',
          onclick: e => { name.value = otherName; e.target.remove(); } }, t('Подставить название «{0}»', otherName)) : null,
        h('div', { class: 'muted small' }, t('Проверьте поля: название из магазина бывает неточным.')),
        rawAnswer(data.barcode), left].filter(Boolean));
    } catch (err) {
      lookupBox.replaceChildren(h('b', null, t('Не получилось найти')), h('div', { class: 'muted small' }, lookupProblem(err)));
    } finally {
      lookupBtn.disabled = false;
    }
  }
  /** The answer as it came, for when a pot comes out wrong: costs no request. */
  function rawAnswer(barcode) {
    const box = h('pre', { class: 'raw-answer' });
    const copy = h('button', { type: 'button', class: 'btn small-btn', hidden: true,
      onclick: async () => toast(await copyText(box.textContent) ? t('Скопировано') : t('Не получилось скопировать'),
        'ok') }, t('Скопировать'));
    const details = h('details', { class: 'raw-details' }, h('summary', null, t('Ответ UPCitemdb')), box, copy);
    details.addEventListener('toggle', async () => {
      if (!details.open || box.textContent) return;
      box.textContent = t('Загружаю…');
      try {
        const url = `/lookup/upcitemdb/raw?barcode=${encodeURIComponent(barcode)}`;
        box.textContent = JSON.stringify(await api('GET', url), null, 1);
        copy.hidden = false;
      } catch (err) { box.textContent = explain(err); }
    }, { once: false });
    return details;
  }

  lookupBtn.addEventListener('click', () => lookupOnline());

  // ---- similar paints in storages (for existing paint)
  let similarInStock = true;
  let similarSameType = true;
  const similarBtn = isNew ? null : h('button', {
    type: 'button',
    class: 'btn small-btn similar-btn',
    title: t('Найти похожие краски в хранилищах'),
    'aria-label': t('Найти похожие краски в хранилищах'),
    onclick: () => toggleSimilar(),
  }, t('🔍 Похожие'));
  const similarBox = isNew ? null : h('div', { class: 'panel similar-box', hidden: true });

  async function loadSimilar() {
    if (!id || !similarBox) return;
    similarBox.hidden = false;
    similarBox.replaceChildren(h('div', { class: 'muted small' }, t('Ищу похожие краски…')));

    try {
      const data = await api('GET', `/paints/${id}/similar?in_stock=${similarInStock}&same_type=${similarSameType}&limit=6&lang=${LANG}`);
      if (data.status === 'no_hex') {
        similarBox.replaceChildren(
          h('b', null, t('Похожие краски в хранилищах')),
          h('div', { class: 'muted small', style: 'margin-top:6px' }, t('У краски не задан цвет (HEX). Задайте цвет, чтобы найти похожие.'))
        );
        return;
      }
      if (data.status === 'technical') {
        similarBox.replaceChildren(
          h('b', null, t('Похожие краски в хранилищах')),
          h('div', { class: 'muted small', style: 'margin-top:6px' }, t('Для лаков и технических средств поиск цвета неприменим.'))
        );
        return;
      }

      function formatLocations(m) {
        if (!m.locations || !m.locations.length || m.quantity <= 0) {
          return t('нет в наличии');
        }
        return m.locations.map(loc => {
          const st = loc.storage;
          const icon = (st && st.at_hand) ? '✋ ' : '📦 ';
          const stName = st ? st.name : t('без хранилища');
          return `${icon}${stName} (${countPots(loc.quantity)})`;
        }).join(', ');
      }

      const inStockCheck = h('input', {
        type: 'checkbox',
        checked: similarInStock,
        onchange: e => { similarInStock = e.target.checked; loadSimilar(); },
      });
      const sameTypeCheck = h('input', {
        type: 'checkbox',
        checked: similarSameType,
        onchange: e => { similarSameType = e.target.checked; loadSimilar(); },
      });

      const catLabel = data.target.category_label || (LANG === 'en' ? 'Base' : t('Базовая'));
      const targetTags = (data.target.tags && data.target.tags.length) ? h('div', { class: 'paint-tags', style: 'margin-top:4px;' },
        data.target.tags.map(tg => h('span', { class: 'chip-mini', style: `--tc:${tg.color}` }, tg.name))
      ) : null;
      const header = h('div', { class: 'similar-header' },
        h('div', { class: 'row', style: 'justify-content:space-between; width:100%; align-items:center;' },
          h('b', null, t('Похожие краски в хранилищах')),
          h('span', { class: 'chip small-chip' }, catLabel)
        ),
        targetTags,
        h('div', { class: 'row similar-filters', style: 'margin-top:6px; gap:16px;' },
          h('label', { class: 'check small-check' }, inStockCheck, h('span', { class: 'small' }, t('Только в наличии'))),
          h('label', { class: 'check small-check' }, sameTypeCheck, h('span', { class: 'small' }, t('Только того же типа')))
        )
      );

      const matches = data.matches || [];
      if (!matches.length) {
        similarBox.replaceChildren(
          header,
          h('div', { class: 'muted small', style: 'margin-top:10px' }, t('Похожих красок не найдено в хранилищах.'))
        );
        return;
      }

      const list = h('div', { class: 'similar-list', style: 'margin-top:10px; display:flex; flex-direction:column; gap:8px;' },
        matches.map(m => {
          const splitCircle = h('span', {
            class: 'split-swatch',
            style: `background: linear-gradient(135deg, ${data.target.hex} 50%, ${m.hex} 50%);`,
            title: `${data.target.name} (${data.target.hex}) ↔ ${m.name} (${m.hex})`,
          });
          const badgeClass = m.delta_e < 2.5 ? 'similar-badge good' : (m.delta_e < 5.0 ? 'similar-badge ok' : 'similar-badge');
          const percLabel = (LANG === 'en' && m.perception.label_en) ? m.perception.label_en : m.perception.label;
          const badge = h('span', { class: badgeClass }, `${percLabel} (ΔE ${m.delta_e})`);

          const title = h('div', { class: 'similar-item-title' },
            h('b', null, `${m.manufacturer} ${m.name}`),
            m.code ? h('span', { class: 'muted small', style: 'margin-left:4px' }, m.code) : null
          );

          const tagChips = (m.tags && m.tags.length) ? h('div', { class: 'paint-tags', style: 'margin-top:2px;' },
            m.tags.map(tg => h('span', { class: 'chip-mini', style: `--tc:${tg.color}` }, tg.name))
          ) : null;

          const locLine = h('div', { class: 'similar-item-loc small', style: 'margin-top:2px;' },
            h('span', { class: 'muted' }, t('Вон там лежит: ')),
            h('span', { style: 'font-weight:500' }, formatLocations(m))
          );

          const openBtn = h('a', {
            href: `#/paint/${m.id}`,
            class: 'btn small-btn ghost',
            style: 'padding:4px 8px; min-height:30px; font-size:13px;',
          }, t('Открыть'));

          return h('div', { class: 'similar-item', style: 'display:flex; align-items:center; gap:10px; padding:8px 0; border-bottom:1px solid var(--line);' },
            splitCircle,
            h('div', { style: 'flex:1; min-width:0;' },
              h('div', { class: 'row', style: 'align-items:center; gap:6px;' }, badge, title),
              tagChips,
              locLine
            ),
            openBtn
          );
        })
      );

      similarBox.replaceChildren(header, list);
    } catch (err) {
      similarBox.replaceChildren(
        h('b', null, t('Не получилось найти')),
        h('div', { class: 'muted small' }, explain(err))
      );
    }
  }

  function toggleSimilar() {
    if (!similarBox) return;
    if (!similarBox.hidden) {
      similarBox.hidden = true;
    } else {
      loadSimilar();
      similarBox.scrollIntoView({ block: 'nearest' });
    }
  }

  // ---- add by photo (new paints only; optional part of the app)
  const photoBlock = isNew ? photoRecognizer({
    status: photo,
    fill: {
      get name() { return name.value; }, set name(v) { name.value = v; },
      get code() { return code.value; }, set code(v) { code.value = v; },
      get barcode() { return barcode.value; }, set barcode(v) { barcode.value = v; },
      makerOptions: () => [...maker.options].filter(o => o.value && o.value !== NEW),
      selectMaker(id, label) {
        if (!maker.querySelector(`option[value="${id}"]`)) {
          maker.insertBefore(h('option', { value: String(id) }, label), maker.querySelector(`option[value="${NEW}"]`));
        }
        selectMaker(id);
      },
      proposeMaker,
      lookup: lookupOn ? lookupOnline : null,
      setTag,
      placement: () => placementBody(placement.value),
      clearForNext() {
        name.value = ''; code.value = ''; barcode.value = ''; hexText.value = ''; setSwatch(preview, null); qty.value = '1';
        lookupTags = []; lookupBox.hidden = true;
      },
    },
  }) : null;

  function collect() {
    const hex = normHex(hexText.value);
    if (hex === null) { hexText.focus(); throw new Error(t('Цвет должен быть в виде #rrggbb')); }
    if (!maker.value || maker.value === NEW) { maker.focus(); throw new Error(t('Выберите производителя')); }
    if (seriesSelect.value === NEW) { seriesName.focus(); throw new Error(t('Добавьте серию или отмените ввод')); }
    const body = {
      series_id: Number(seriesSelect.value) || null,
      name: name.value.trim(),
      manufacturer_id: Number(maker.value),
      code: code.value.trim() || null,
      barcode: barcode.value.trim() || null,
      hex: hex || null,
      tag_ids: [...selectedTags],
    };
    if (isNew) {
      const quantity = parseInt(qty.value, 10);
      if (!(quantity >= 0)) { qty.focus(); throw new Error(t('Количество — целое число от 0')); }
      Object.assign(body, { quantity }, placementBody(placement.value));
    }
    return body;
  }

  const conflict = t('Такая краска уже есть в каталоге — найдите её и поменяйте количество');
  let andAnother = false;

  async function createPaint(body) {
    try {
      return await api('POST', '/paints', body);
    } catch (err) {
      if (isPaintExists(err) && body.quantity > 0) {
        // the paint is already in the catalog (maybe in another storage): offer to add pots to it
        const where = placement.selectedOptions[0].textContent.replace(' ✋', '').trim();
        const ok = await confirmDialog({
          title: t('Такая краска уже есть в каталоге'),
          text: t('Добавить {0} → {1}?', countPots(body.quantity), where),
          confirmLabel: t('Добавить'), kind: 'primary',
        });
        if (!ok) return null; // cancelled — stay on the form
        const r = await addPots({ id: err.detail.paint_id, name: body.name },
          { count: body.quantity, storage_id: body.storage_id });
        if (!r) return null; // cancelled in the "at hand" question
        return { ...r.paint, notice: r.notice };
      }
      if (isDuplicate(err)) {
        const extra = await askAboutDuplicate(body.name, err.detail, body.quantity);
        if (!extra) return null; // cancelled — stay on the form
        return await api('POST', '/paints', { ...body, ...extra });
      }
      throw err;
    }
  }

  const form = h('form', { class: 'form', novalidate: false });
  form.addEventListener('submit', async e => {
    e.preventDefault();
    let body;
    try { body = collect(); } catch (err) { toast(err.message, 'err'); return; }
    const buttons = form.querySelectorAll('button[type=submit]');
    buttons.forEach(b => { b.disabled = true; });
    try {
      if (isNew) {
        const created = await createPaint(body);
        if (!created) return;
        rememberManufacturer(created.manufacturer_id);
        if (created.notice) showNotice(created, created.notice);
        else toast(t('«{0}» добавлена (0 банок)', created.name), 'ok');
        if (andAnother) {
          // keep manufacturer, storage and tags — usually the next pot is from the same batch
          name.value = ''; code.value = ''; barcode.value = ''; hexText.value = ''; setSwatch(preview, null); qty.value = '1';
          if (photoBlock) photoBlock.reset();
          lookupTags = []; lookupBox.hidden = true;
          // the next pot goes straight to the camera; otherwise (computer) to the name field
          if (!(photoBlock && photoBlock.startCamera())) name.focus();
          return;
        }
      } else {
        await api('PATCH', `/paints/${id}`, body);
        rememberManufacturer(body.manufacturer_id);
        toast(t('Сохранено'), 'ok');
      }
      goBack();
    } catch (err) {
      const text = err.status === 409 && /barcode/.test(err.message)
        ? t('Этот штрихкод уже привязан к другой краске') : explain(err, conflict);
      toast(text, 'err');
    } finally {
      buttons.forEach(b => { b.disabled = false; });
      andAnother = false;
    }
  });

  form.append(
    photoBlock ? photoBlock.el : '', // append() would print null as text
    h('div', { class: 'field' }, h('label', { for: 'f-name' }, t('Название')), name),
    h('div', { class: 'field' }, h('label', { for: 'f-maker' }, t('Производитель')), maker, newMakerBox),
    h('div', { class: 'field' }, h('label', { for: 'f-series' }, t('Серия')), seriesSelect, seriesBox),
    h('div', { class: 'two' },
      h('div', { class: 'field' }, h('label', { for: 'f-code' }, t('Код / артикул')), code),
      h('div', { class: 'field' }, h('label', { for: 'f-barcode' }, t('Штрихкод')),
        lookupOn ? h('div', { class: 'lookup-row' }, barcode, lookupBtn) : barcode)),
    lookupBox,
    h('div', { class: 'field' }, h('label', { for: 'f-hex' }, t('Цвет')),
      h('div', { class: 'color-row' }, preview, hexText, picker, clearColor, similarBtn || '')),
    similarBox || '',
    isNew
      ? h('div', { class: 'qty-row' },
        h('div', { class: 'field' }, h('label', { for: 'f-qty', title: t('0 — закончилась, но остаётся в каталоге') }, t('Банок')),
          h('div', { class: 'stepper' },
            h('button', { type: 'button', 'aria-label': t('Меньше'), onclick: () => step(-1) }, '−'),
            qty,
            h('button', { type: 'button', 'aria-label': t('Больше'), onclick: () => step(+1) }, '+'))),
        h('div', { class: 'field' }, h('label', { for: 'f-storage' }, t('Куда положить')), placement))
      : h('div', { class: 'field' }, h('span', { class: 'label' }, t('Где лежит')), locationsEditor(paint, storages)),
    h('div', { class: 'field' }, h('span', { class: 'label' }, t('Теги')),
      tags.length ? tagPicker : h('div', { class: 'muted small' }, t('Тегов нет — их можно завести в «Справочниках»'))),
    // stays at the bottom of the screen, also above the on-screen keyboard
    h('div', { class: 'action-bar' },
      photoBlock ? photoBlock.buttons : '',
      h('span', { class: 'spacer' }),
      isNew ? h('button', { type: 'submit', class: 'btn', title: t('Добавить и сразу заполнить следующую'), onclick: () => { andAnother = true; } }, t('+ ещё')) : null,
      h('button', { type: 'submit', class: 'btn primary' }, isNew ? t('Добавить') : t('Сохранить')),
      isNew ? null : h('button', { type: 'button', class: 'btn', title: t('Слить дубликат в эту краску'), onclick: async () => {
        try {
          const merged = await mergeDialog(p);
          if (!merged) return;
          toast(t('Краски объединены'), 'ok');
          goBack();
        } catch (err) { toast(explain(err), 'err'); }
      } }, t('Объединить')),
      isNew ? null : deleteButton(t('Удалить'), () => ({ title: t('Удалить «{0}»?', name.value.trim() || p.name), text: t('Краска исчезнет из каталога.') }), async () => {
        try {
          await api('DELETE', `/paints/${id}`);
          toast(t('Краска удалена'), 'ok');
          goBack();
        } catch (err) { toast(explain(err), 'err'); }
      })));

  mount(h('div', null, pageHead(isNew ? t('Новая краска') : p.name, '#/'), form));
  window.scrollTo(0, 0);
  if (isNew && !(photo && photo.available)) name.focus({ preventScroll: true });
}
