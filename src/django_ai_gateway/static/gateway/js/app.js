const THEME_COOKIE_MAX_AGE = 60 * 60 * 24 * 365;

(() => {
  const chosen = document.cookie.match(/(?:^|; )theme=(dark|light)/);
  const dark = chosen
    ? chosen[1] === 'dark'
    : window.matchMedia('(prefers-color-scheme: dark)').matches;
  document.documentElement.classList.toggle('dark', dark);
})();

function toggle_theme() {
  const dark = document.documentElement.classList.toggle('dark');
  document.cookie = `theme=${dark ? 'dark' : 'light'}; path=/; max-age=${THEME_COOKIE_MAX_AGE}; SameSite=Lax`;
}

function close_menus(except) {
  for (const menu of document.querySelectorAll('details.filter-menu[open]')) {
    if (menu !== except) menu.removeAttribute('open');
  }
}

function add_formset_row(prefix) {
  const total = document.getElementById(`id_${prefix}-TOTAL_FORMS`);
  const template = document.getElementById(`${prefix}-template`);
  const rows = document.getElementById(`${prefix}-rows`);
  if (!total || !template || !rows) return;
  const index = Number(total.value);
  rows.insertAdjacentHTML('beforeend', template.innerHTML.replaceAll('__prefix__', index));
  total.value = index + 1;
  for (const textarea of rows.lastElementChild?.querySelectorAll('textarea[data-parameters]') ?? []) enhanceParameters(textarea);
  rows.lastElementChild?.querySelector('input, select')?.focus();
}

function slugify(text) {
  return text
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 50);
}

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') close_menus();
});

document.addEventListener('click', (event) => {
  const target = event.target;
  close_menus(target.closest('details.filter-menu'));

  if (target.closest('[data-sidebar-toggle]')) {
    const sidebar = document.getElementById('sidebar');
    sidebar?.toggle?.();
    const open = sidebar?.getAttribute('aria-hidden') === 'false';
    if (innerWidth >= 768) document.cookie = `sidebar=${open ? 'open' : 'closed'}; path=/; max-age=${THEME_COOKIE_MAX_AGE}; SameSite=Lax`;
    document.querySelector(open ? '#sidebar [data-sidebar-toggle]' : '.sidebar-peek [data-sidebar-toggle]')?.focus();
    return;
  }

  if (target.closest('[data-theme-toggle]')) {
    toggle_theme();
    return;
  }

  const add = target.closest('[data-formset-add]');
  if (add) {
    add_formset_row(add.dataset.formsetAdd);
    return;
  }

  target.closest('[data-formset-remove]')?.closest('tr')?.remove();
});

let submitting = false;

function showPending(button) {
  if (!button?.dataset.pending) return;
  button.dataset.label = button.innerHTML;
  button.textContent = button.dataset.pending;
  button.setAttribute('aria-disabled', 'true');
}

function askToConfirm(source, onAccept) {
  const dialog = document.getElementById('confirm-dialog');
  if (!dialog) return false;
  const accept = dialog.querySelector('[data-confirm-accept]');
  const cancel = dialog.querySelector('[data-confirm-cancel]');
  const warning = dialog.querySelector('.confirm-warning');
  const typeBox = dialog.querySelector('.confirm-type');
  const typeInput = dialog.querySelector('#confirm-dialog-type');
  const safe = 'confirmSafe' in source.dataset;
  dialog.dataset.tone = safe ? 'safe' : 'danger';
  dialog.querySelector('#confirm-dialog-title').textContent = source.dataset.confirmTitle || 'Are you sure?';
  dialog.querySelector('#confirm-dialog-description').textContent = source.dataset.confirm;
  warning.hidden = !source.dataset.confirmWarning;
  dialog.querySelector('#confirm-dialog-warning').textContent = source.dataset.confirmWarning || '';
  const typed = source.dataset.confirmType;
  typeBox.hidden = !typed;
  typeInput.value = '';
  dialog.querySelector('#confirm-dialog-type-name').textContent = typed || '';
  accept.textContent = source.dataset.confirmAction || 'Continue';
  if (safe) accept.removeAttribute('data-variant');
  else accept.dataset.variant = 'destructive';
  accept.disabled = Boolean(typed);
  cancel.disabled = false;
  typeInput.oninput = () => {
    accept.disabled = typeInput.value.trim() !== typed;
  };
  accept.onclick = () => {
    accept.textContent = source.dataset.confirmPending || accept.textContent;
    accept.disabled = true;
    cancel.disabled = true;
    submitting = true;
    onAccept();
  };
  cancel.onclick = () => dialog.close();
  dialog.oncancel = (event) => {
    if (cancel.disabled) event.preventDefault();
  };
  dialog.showModal();
  (typed ? typeInput : cancel).focus();
  return true;
}

document.addEventListener('submit', (event) => {
  const form = event.target;
  if (form.dataset?.confirm) {
    if (askToConfirm(form, () => form.submit())) event.preventDefault();
    return;
  }
  if (submitting && form.dataset.submitted) {
    event.preventDefault();
    return;
  }
  form.dataset.submitted = 'true';
  submitting = true;
  showPending(event.submitter);
});

document.addEventListener('click', (event) => {
  const link = event.target.closest?.('a[data-confirm]');
  if (!link) return;
  const confirmForm = document.getElementById('confirm-dialog-form');
  const opened = askToConfirm(link, () => {
    confirmForm.action = link.href;
    confirmForm.submit();
  });
  if (opened) event.preventDefault();
});

function updateSaveNote(form) {
  const note = form.querySelector('[data-save-note]');
  if (note) note.textContent = 'Unsaved changes';
}

const compactNumber = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 });
const fullNumber = new Intl.NumberFormat();

function showReadout(input) {
  const readout = input.closest('.field')?.querySelector('[data-readout]');
  if (!readout) return;
  const value = input.value === '' ? null : Number(input.value);
  if (value !== null && value >= 10000) readout.textContent = `${fullNumber.format(value)} (${compactNumber.format(value)})`;
  else readout.textContent = '';
}

document.addEventListener('input', (event) => {
  if (event.target.closest?.('.input-group')) showReadout(event.target);
  const form = event.target.closest?.('form[data-unsaved]');
  if (!form) return;
  form.dataset.dirty = 'true';
  updateSaveNote(form);
});

window.addEventListener('pageshow', (event) => {
  if (!event.persisted) return;
  submitting = false;
  for (const form of document.querySelectorAll('form[data-submitted]')) delete form.dataset.submitted;
  for (const button of document.querySelectorAll('[data-label]')) {
    button.innerHTML = button.dataset.label;
    button.removeAttribute('aria-disabled');
  }
});

document.addEventListener('click', async (event) => {
  const button = event.target.closest?.('[data-check]');
  if (!button || button.getAttribute('aria-disabled')) return;
  const result = button.closest('tr').querySelector('[data-check-result]');
  const token = button.closest('form')?.querySelector('[name=csrfmiddlewaretoken]')?.value ?? '';
  button.setAttribute('aria-disabled', 'true');
  result.textContent = 'Checking…';
  result.classList.remove('text-destructive');
  try {
    const reply = await fetch(button.dataset.check, { method: 'POST', headers: { 'X-CSRFToken': token } });
    const { ok, text } = await reply.json();
    result.textContent = text;
    result.classList.toggle('text-destructive', ok === false);
  } catch {
    result.textContent = 'The check failed. Try again.';
    result.classList.add('text-destructive');
  } finally {
    button.removeAttribute('aria-disabled');
  }
});

document.addEventListener('click', (event) => {
  const discard = event.target.closest?.('[data-discard]');
  if (discard) delete discard.closest('form')?.dataset.dirty;
});

window.addEventListener('beforeunload', (event) => {
  if (submitting) return;
  if (document.querySelector('form[data-dirty]')) event.preventDefault();
});

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('error-summary')?.focus();
  for (const input of document.querySelectorAll('.input-group > input')) showReadout(input);
  for (const prefix of ['id', 'new']) {
    const name = document.getElementById(`${prefix}_name`);
    const slug = document.getElementById(`${prefix}_slug`);
    if (!name || !slug || slug.value) continue;
    let edited = false;
    slug.addEventListener('input', () => {
      edited = true;
    });
    name.addEventListener('input', () => {
      if (!edited) slug.value = slugify(name.value);
    });
  }
});

document.addEventListener('click', async (event) => {
  const button = event.target.closest?.('[data-copy]');
  if (!button) return;
  const source = document.querySelector(button.dataset.copy);
  if (!source) return;
  try {
    await navigator.clipboard.writeText(source.textContent.trim());
  } catch {
    getSelection().selectAllChildren(source);
    return;
  }
  document.getElementById('toaster')?.toast?.({ category: 'success', title: 'Copied' });
  const label = button.innerHTML;
  button.textContent = 'Copied';
  setTimeout(() => {
    button.innerHTML = label;
  }, 1500);
});

function openDialog(trigger) {
  const dialog = document.getElementById(trigger.dataset.openDialog);
  if (!dialog) return;
  const form = dialog.querySelector('[data-dialog-form]');
  if (form && trigger.dataset.dialogAction) form.action = trigger.dataset.dialogAction;
  const title = dialog.querySelector('[data-dialog-title]');
  if (title && trigger.dataset.dialogTitle) title.textContent = trigger.dataset.dialogTitle;
  dialog.showModal();
  dialog.querySelector('input:not([type=hidden]), select')?.focus();
}

document.addEventListener('click', (event) => {
  const opener = event.target.closest?.('[data-open-dialog]');
  if (opener && document.getElementById(opener.dataset.openDialog)) {
    event.preventDefault();
    openDialog(opener);
    return;
  }
  if (event.target.closest?.('[data-close-dialog]')) {
    event.target.closest('dialog')?.close();
    return;
  }
  const closer = event.target.closest?.('[data-close-details]');
  if (closer) {
    const details = closer.closest('details');
    details?.querySelector('form')?.reset();
    details?.removeAttribute('open');
    details?.querySelector('summary')?.focus();
    return;
  }
  const tab = event.target.closest?.('[data-tab-url] [role=tab][data-tab]');
  if (tab) {
    const url = new URL(location.href);
    url.searchParams.set('tab', tab.dataset.tab);
    history.replaceState(null, '', url);
    for (const input of document.querySelectorAll('[data-current-tab]')) input.value = tab.dataset.tab;
  }
});

document.addEventListener('DOMContentLoaded', () => {
  for (const dialog of document.querySelectorAll('dialog[data-open-on-load]')) dialog.showModal();
});

document.addEventListener('click', (event) => {
  const toggle = event.target.closest?.('[data-toggle-row]');
  if (!toggle) return;
  const detail = document.getElementById(toggle.getAttribute('aria-controls'));
  const open = toggle.getAttribute('aria-expanded') !== 'true';
  toggle.setAttribute('aria-expanded', String(open));
  if (detail) detail.hidden = !open;
});

document.addEventListener('DOMContentLoaded', () => {
  const sidebar = document.getElementById('sidebar');
  if (!sidebar) return;
  const sync = () => {
    const open = String(sidebar.getAttribute('aria-hidden') === 'false');
    for (const button of document.querySelectorAll('[data-sidebar-toggle]')) button.setAttribute('aria-expanded', open);
  };
  sync();
  new MutationObserver(sync).observe(sidebar, { attributes: true, attributeFilter: ['aria-hidden'] });
});

const PARAMETER_TYPES = { text: 'Text', number: 'Number', boolean: 'true / false', null: 'Remove', json: 'JSON' };
const PARAMETER_SUGGESTIONS = {
  temperature: ['number', '0.2'],
  top_p: ['number', '0.9'],
  max_tokens: ['number', '1024'],
  seed: ['number', '42'],
  stop: ['json', '["\\n\\n"]'],
  reasoning_effort: ['text', 'low'],
  'reasoning.effort': ['text', 'low'],
  'reasoning.exclude': ['boolean', 'true'],
  'chat_template_kwargs.enable_thinking': ['boolean', 'false'],
  think: ['boolean', 'false'],
  'options.num_ctx': ['number', '8192'],
};

function describeParameter(value) {
  if (value === null) return ['null', ''];
  if (typeof value === 'boolean') return ['boolean', String(value)];
  if (typeof value === 'number') return ['number', String(value)];
  if (typeof value === 'string') return ['text', value];
  return ['json', JSON.stringify(value)];
}

function flattenParameters(value, prefix = '', rows = []) {
  for (const [key, item] of Object.entries(value)) {
    if (!key || key.includes('.')) throw new Error('A name the rows cannot show');
    const name = prefix + key;
    const nested = item && typeof item === 'object' && !Array.isArray(item) && Object.keys(item).length;
    if (nested) flattenParameters(item, `${name}.`, rows);
    else rows.push([name, ...describeParameter(item)]);
  }
  return rows;
}

function readParameters(text) {
  if (!text.trim()) return [];
  const value = JSON.parse(text);
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Not an object');
  return flattenParameters(value);
}

function writeParameters(rows) {
  const root = {};
  const raws = [];
  let clash = false;
  for (const [name, type, value] of rows) {
    if (!name) continue;
    const path = name.split('.');
    let node = root;
    for (const part of path.slice(0, -1)) {
      const child = node[part];
      if (!child || typeof child !== 'object') {
        if (part in node) clash = true;
        node[part] = {};
      }
      node = node[part];
    }
    const last = path.at(-1);
    if (last in node) clash = true;
    if (type === 'null') node[last] = null;
    else if (type === 'boolean') node[last] = value === 'true';
    else if (type === 'number' && value.trim() !== '' && Number.isFinite(Number(value))) node[last] = Number(value);
    else if (type === 'text') node[last] = value;
    else {
      // Invalid JSON goes to the server as typed, which then names the error.
      raws.push(value.trim() || 'null');
      node[last] = `\u0000${raws.length - 1}`;
    }
  }
  let text = Object.keys(root).length ? JSON.stringify(root) : '';
  raws.forEach((raw, index) => {
    text = text.replace(`"\\u0000${index}"`, raw);
  });
  return { text, clash };
}

function parameterValueControl(type, value) {
  if (type === 'null') return '<span class="text-muted-foreground px-1 text-xs">Removed from the call</span>';
  if (type === 'boolean') {
    const on = value === 'true';
    return `<select class="select font-mono" aria-label="Value"><option value="true"${on ? ' selected' : ''}>true</option><option value="false"${on ? '' : ' selected'}>false</option></select>`;
  }
  const mono = type === 'text' ? '' : ' font-mono';
  const mode = type === 'number' ? ' inputmode="decimal"' : '';
  return `<input class="input${mono}" aria-label="Value"${mode} spellcheck="false" autocomplete="off" data-1p-ignore="true" data-lpignore="true">`;
}

function setParameterType(row, type, value) {
  row.querySelector('[data-parameter-type]').value = type;
  const slot = row.querySelector('[data-parameter-value]');
  slot.innerHTML = parameterValueControl(type, value);
  const input = slot.querySelector('input');
  if (input) input.value = value;
}

function addParameterRow(editor, name = '', type = 'text', value = '') {
  const row = document.createElement('div');
  row.className = 'parameter-row';
  row.setAttribute('role', 'listitem');
  const options = Object.entries(PARAMETER_TYPES).map(([key, label]) => `<option value="${key}">${label}</option>`).join('');
  row.innerHTML = `<input class="input font-mono" data-parameter-name list="parameter-names" aria-label="Parameter name" placeholder="name" spellcheck="false" autocomplete="off" autocapitalize="off" data-1p-ignore="true" data-lpignore="true">
    <select class="select" data-parameter-type aria-label="Type">${options}</select>
    <span data-parameter-value></span>
    <button type="button" class="btn" data-variant="ghost" data-size="icon-sm" data-parameter-remove aria-label="Remove parameter" title="Remove parameter"><span class="icon-[lucide--x]" aria-hidden="true"></span></button>`;
  row.querySelector('[data-parameter-name]').value = name;
  setParameterType(row, type, value);
  editor.querySelector('[data-parameter-rows]').append(row);
  return row;
}

function readParameterRows(editor) {
  return [...editor.querySelectorAll('.parameter-row')].map((row) => [
    row.querySelector('[data-parameter-name]').value.trim(),
    row.querySelector('[data-parameter-type]').value,
    row.querySelector('[data-parameter-value] :is(input, select)')?.value ?? '',
  ]);
}

function syncParameters(editor) {
  const { text, clash } = writeParameters(readParameterRows(editor));
  editor.previousElementSibling.value = text;
  const note = editor.querySelector('[data-parameter-note]');
  note.textContent = clash ? 'Two rows set the same name. The lower one wins.' : '';
  note.hidden = !clash;
}

function showParameterRows(editor, rows) {
  editor.querySelector('[data-parameter-rows]').replaceChildren();
  for (const [name, type, value] of rows) addParameterRow(editor, name, type, value);
}

function setParameterMode(editor, json) {
  const textarea = editor.previousElementSibling;
  textarea.hidden = !json;
  editor.querySelector('[data-parameter-rows]').hidden = json;
  editor.querySelector('[data-parameter-add]').hidden = json;
  const toggle = editor.querySelector('[data-parameter-json]');
  toggle.setAttribute('aria-pressed', String(json));
  const label = json ? 'Edit as rows' : 'Edit as JSON';
  toggle.innerHTML = `<span class="${json ? 'icon-[lucide--list]' : 'icon-[lucide--braces]'}" aria-hidden="true"></span>`;
  toggle.setAttribute('aria-label', label);
  toggle.title = label;
}

function enhanceParameters(textarea) {
  if (textarea.dataset.enhanced) return;
  textarea.dataset.enhanced = 'true';
  if (!document.getElementById('parameter-names')) {
    const list = document.createElement('datalist');
    list.id = 'parameter-names';
    for (const name of Object.keys(PARAMETER_SUGGESTIONS)) list.append(new Option(name));
    document.body.append(list);
  }
  const editor = document.createElement('div');
  editor.className = 'parameters-editor';
  editor.innerHTML = `<div data-parameter-rows role="list" aria-label="Parameters" class="flex flex-col empty:hidden"></div>
    <p data-parameter-note class="text-destructive text-xs" role="status" hidden></p>
    <div class="flex flex-wrap gap-1">
      <button type="button" class="btn" data-variant="ghost" data-size="sm" data-parameter-add><span class="icon-[lucide--plus]" aria-hidden="true"></span>Add parameter</button>
      <button type="button" class="btn text-muted-foreground" data-variant="ghost" data-size="icon-sm" data-parameter-json aria-pressed="false"></button>
    </div>`;
  textarea.after(editor);
  try {
    showParameterRows(editor, readParameters(textarea.value));
    setParameterMode(editor, false);
  } catch {
    setParameterMode(editor, true);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  for (const textarea of document.querySelectorAll('textarea[data-parameters]')) enhanceParameters(textarea);
});

document.addEventListener('input', (event) => {
  const editor = event.target.closest?.('.parameters-editor');
  if (!editor) return;
  if (event.target.matches('[data-parameter-name]')) {
    const row = event.target.closest('.parameter-row');
    const suggestion = PARAMETER_SUGGESTIONS[event.target.value.trim()];
    const value = row.querySelector('[data-parameter-value] input');
    if (suggestion && value && !value.value) setParameterType(row, ...suggestion);
  }
  syncParameters(editor);
});

document.addEventListener('change', (event) => {
  if (!event.target.matches?.('.parameters-editor [data-parameter-type]')) return;
  const row = event.target.closest('.parameter-row');
  const value = row.querySelector('[data-parameter-value] :is(input, select)')?.value ?? '';
  setParameterType(row, event.target.value, value);
  syncParameters(row.closest('.parameters-editor'));
});

document.addEventListener('click', (event) => {
  const button = event.target.closest?.('.parameters-editor button');
  if (!button) return;
  const editor = button.closest('.parameters-editor');
  const note = editor.querySelector('[data-parameter-note]');
  if (button.matches('[data-parameter-add]')) {
    addParameterRow(editor).querySelector('input').focus();
  } else if (button.matches('[data-parameter-remove]')) {
    const row = button.closest('.parameter-row');
    (row.nextElementSibling ?? row.previousElementSibling)?.querySelector('input')?.focus() ?? editor.querySelector('[data-parameter-add]').focus();
    row.remove();
    syncParameters(editor);
    editor.closest('form[data-unsaved]')?.setAttribute('data-dirty', 'true');
  } else if (button.matches('[data-parameter-json]')) {
    const textarea = editor.previousElementSibling;
    if (textarea.hidden) {
      setParameterMode(editor, true);
      textarea.focus();
      return;
    }
    try {
      showParameterRows(editor, readParameters(textarea.value));
      note.hidden = true;
      setParameterMode(editor, false);
    } catch {
      note.textContent = 'Fix the JSON first. Names with a dot only work in JSON.';
      note.hidden = false;
    }
  }
});
