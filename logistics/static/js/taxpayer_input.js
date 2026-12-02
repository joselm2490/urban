(function () {
  const PREFIX_BY_TYPE = {
    natural: ['V', 'E'],
    juridico: ['J', 'G', 'C'],
    firma_personal: ['V', 'E'],
  };

  function parseDoc(raw) {
    const clean = (raw || '').trim().toUpperCase();
    const m = clean.match(/^([VEJGC])[- ]?(\d+)$/);
    if (m) return { prefix: m[1], number: m[2] };
    const digits = clean.replace(/\D/g, '');
    return { prefix: 'V', number: digits };
  }

  function initGroup(group) {
    if (group.dataset.tpReady === '1') return;
    group.dataset.tpReady = '1';

    const radios = group.querySelectorAll('input[type="radio"][data-tp-type]');
    const prefixSel = group.querySelector('[data-tp-prefix]');
    const numInput = group.querySelector('[data-tp-number]');
    const hiddenDoc = group.querySelector('[data-tp-hidden-doc]');
    const nameLabel = group.querySelector('[data-tp-name-label]');
    const nameInput = group.querySelector('[data-tp-name-input]');

    if (!prefixSel || !numInput || !hiddenDoc) return;

    function getSelectedType() {
      const checked = Array.from(radios).find((r) => r.checked);
      return checked ? checked.value : 'natural';
    }

    function populatePrefixes(type, preferredPrefix) {
      const allowed = PREFIX_BY_TYPE[type] || ['V', 'E'];
      prefixSel.innerHTML = allowed
        .map((p) => `<option value="${p}">${p}</option>`)
        .join('');
      if (preferredPrefix && allowed.includes(preferredPrefix)) {
        prefixSel.value = preferredPrefix;
      } else {
        prefixSel.value = allowed[0];
      }
    }

    function updateLabels(type) {
      const isJuridico = type === 'juridico';
      const customBase = group.dataset.tpLabelBase || '';
      if (nameLabel) {
        if (isJuridico) {
          nameLabel.textContent = customBase ? `RAZÓN SOCIAL (${customBase}) *` : 'RAZÓN SOCIAL *';
        } else {
          nameLabel.textContent = customBase ? `NOMBRE Y APELLIDO (${customBase}) *` : 'NOMBRE Y APELLIDO *';
        }
      }
      if (nameInput) {
        nameInput.placeholder = isJuridico ? 'Ej. Inversiones Tax S.A.' : 'Ej. Juan Pérez';
      }
      numInput.placeholder = isJuridico || type === 'firma_personal' ? 'Ej. 123456789' : 'Ej. 12345678';
    }

    function syncHidden() {
      const digits = (numInput.value || '').replace(/\D/g, '');
      if (numInput.value !== digits) numInput.value = digits;
      hiddenDoc.value = digits ? `${prefixSel.value}-${digits}` : '';
    }

    // Initialize from existing hiddenDoc value (useful for edit forms)
    const initial = parseDoc(hiddenDoc.value);
    const initialType = ['J', 'G', 'C'].includes(initial.prefix) ? 'juridico' : 'natural';
    radios.forEach((r) => {
      r.checked = r.value === initialType;
    });
    populatePrefixes(initialType, initial.prefix);
    updateLabels(initialType);
    if (initial.number) numInput.value = initial.number;
    syncHidden();

    radios.forEach((r) => {
      r.addEventListener('change', () => {
        const t = getSelectedType();
        populatePrefixes(t);
        updateLabels(t);
        syncHidden();
      });
    });

    prefixSel.addEventListener('change', syncHidden);
    numInput.addEventListener('input', syncHidden);
    numInput.addEventListener('blur', syncHidden);
  }

  function initAll() {
    document.querySelectorAll('[data-taxpayer-group]').forEach(initGroup);
  }

  window.UrbanTaxpayer = { initAll, initGroup };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAll);
  } else {
    initAll();
  }
})();
