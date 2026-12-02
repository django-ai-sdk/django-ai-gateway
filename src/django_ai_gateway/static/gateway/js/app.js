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

document.addEventListener('change', (event) => {
  const target = event.target;
  if (target.matches?.('select[name$="-auth_scheme"]')) target.dataset.touched = 'true';
  if (!target.matches?.('input[type=radio][name$="-schema"]')) return;
  const auth = target.closest('tr')?.querySelector('select[name$="-auth_scheme"]');
  if (auth && !auth.dataset.touched) auth.value = target.value === 'ANTHROPIC' ? 'X_API_KEY' : 'BEARER';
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
