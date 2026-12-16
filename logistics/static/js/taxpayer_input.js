(function () {
  const PREFIX_BY_TYPE = {
    natural: ['V', 'E'],
    juridico: ['J', 'G', 'C'],
    firma_personal: ['V', 'E'],
  };

  const DOC_LIMITS_BY_TYPE = {
    natural: { min: 6, max: 8 },
    juridico: { min: 7, max: 9 },
    firma_personal: { min: 7, max: 9 },
  };

  function parseDoc(raw) {
    const clean = (raw || '').trim().toUpperCase();
    const m = clean.match(/^([VEJGC])[- ]?(\d+)$/);
    if (m) return { prefix: m[1], number: m[2] };
    const digits = clean.replace(/\D/g, '');
    return { prefix: 'V', number: digits };
  }

  function parsePhone(raw) {
    const digits = (raw || '').replace(/\D/g, '');
    if (digits.length === 11 && digits.startsWith('0')) {
      return { prefix: digits.slice(0, 4), number: digits.slice(4) };
    }
    if (digits.length >= 7) {
      return { prefix: '', number: digits.slice(-7) };
    }
    return { prefix: '', number: digits };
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

    const phonePrefixSel = group.querySelector('[data-tp-phone-prefix]');
    const phoneDigitsInput = group.querySelector('[data-tp-phone-digits]');
    const phoneHidden = group.querySelector('[data-tp-phone-hidden]');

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

    function updateLabelsAndLimits(type) {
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

      const limits = DOC_LIMITS_BY_TYPE[type] || { min: 6, max: 8 };
      numInput.minLength = limits.min;
      numInput.maxLength = limits.max;
      numInput.placeholder = isJuridico || type === 'firma_personal' ? 'Ej. 123456789' : 'Ej. 12345678';
      if (numInput.value && numInput.value.length > limits.max) {
        numInput.value = numInput.value.slice(0, limits.max);
      }
    }

    function syncHidden() {
      const type = getSelectedType();
      const limits = DOC_LIMITS_BY_TYPE[type] || { min: 6, max: 8 };
      let digits = (numInput.value || '').replace(/\D/g, '');
      if (digits.length > limits.max) {
        digits = digits.slice(0, limits.max);
      }
      if (numInput.value !== digits) numInput.value = digits;
      hiddenDoc.value = digits ? `${prefixSel.value}-${digits}` : '';
    }

    function syncPhoneHidden() {
      if (!phoneDigitsInput || !phoneHidden) return;
      let digits = (phoneDigitsInput.value || '').replace(/\D/g, '');
      if (digits.length > 7) digits = digits.slice(0, 7);
      if (phoneDigitsInput.value !== digits) phoneDigitsInput.value = digits;
      const pfx = phonePrefixSel ? phonePrefixSel.value : '';
      phoneHidden.value = pfx && digits ? `${pfx}${digits}` : digits;
    }

    // Initialize from existing hiddenDoc value (useful for edit forms)
    const initial = parseDoc(hiddenDoc.value);
    const initialType = ['J', 'G', 'C'].includes(initial.prefix) ? 'juridico' : 'natural';
    radios.forEach((r) => {
      r.checked = r.value === initialType;
    });
    populatePrefixes(initialType, initial.prefix);
    updateLabelsAndLimits(initialType);
    if (initial.number) numInput.value = initial.number;
    syncHidden();

    // Initialize phone from existing value
    if (phoneHidden && phoneDigitsInput) {
      const initPhone = parsePhone(phoneHidden.value);
      if (phonePrefixSel && initPhone.prefix) {
        const hasOpt = Array.from(phonePrefixSel.options).some((o) => o.value === initPhone.prefix);
        if (!hasOpt) {
          const opt = document.createElement('option');
          opt.value = initPhone.prefix;
          opt.textContent = initPhone.prefix;
          phonePrefixSel.appendChild(opt);
        }
        phonePrefixSel.value = initPhone.prefix;
      }
      if (initPhone.number) phoneDigitsInput.value = initPhone.number;
      syncPhoneHidden();

      phonePrefixSel?.addEventListener('change', syncPhoneHidden);
      phoneDigitsInput.addEventListener('input', syncPhoneHidden);
      phoneDigitsInput.addEventListener('blur', syncPhoneHidden);
    }

    if (nameInput) {
      nameInput.addEventListener('blur', () => {
        nameInput.value = nameInput.value.trim();
      });
    }

    radios.forEach((r) => {
      r.addEventListener('change', () => {
        const t = getSelectedType();
        populatePrefixes(t);
        updateLabelsAndLimits(t);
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
