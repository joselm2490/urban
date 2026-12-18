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

    // Client Search Lookup (for Remitente & Destinatario)
    const searchInput = group.querySelector('[data-tp-client-search]');
    const resultsBox = group.querySelector('[data-tp-client-results]');
    const statusBadge = group.querySelector('[data-tp-client-status]');
    const summaryBox = group.querySelector('[data-tp-summary]');
    const manualFields = group.querySelector('[data-tp-manual-fields]');
    const sumType = group.querySelector('[data-tp-sum-type]');
    const sumDoc = group.querySelector('[data-tp-sum-doc]');
    const sumPhone = group.querySelector('[data-tp-sum-phone]');
    const sumName = group.querySelector('[data-tp-sum-name]');
    if (searchInput && resultsBox) {
      let debounceTimer = null;

      function setStatus(text, isSuccess, showUnlock) {
        if (!statusBadge) return;
        if (!text) {
          statusBadge.classList.add('hidden');
          statusBadge.innerHTML = '';
          return;
        }
        statusBadge.innerHTML = showUnlock
          ? `<span>${text}</span> <button type="button" data-tp-unlock class="ml-1.5 underline font-extrabold cursor-pointer">Cambiar</button>`
          : text;
        statusBadge.classList.remove('hidden');
        if (isSuccess) {
          statusBadge.style.background = 'color-mix(in srgb, var(--color-success) 12%, white)';
          statusBadge.style.color = 'var(--color-success)';
          statusBadge.style.borderColor = 'color-mix(in srgb, var(--color-success) 35%, white)';
        } else {
          statusBadge.style.background = 'color-mix(in srgb, var(--color-primary) 10%, white)';
          statusBadge.style.color = 'var(--color-primary)';
          statusBadge.style.borderColor = 'color-mix(in srgb, var(--color-primary) 28%, white)';
        }
        if (showUnlock) {
          const unlockBtn = statusBadge.querySelector('[data-tp-unlock]');
          if (unlockBtn) {
            unlockBtn.addEventListener('click', () => {
              if (summaryBox) summaryBox.classList.add('hidden');
              if (manualFields) manualFields.classList.add('hidden');
              searchInput.value = '';
              numInput.value = '';
              if (nameInput) nameInput.value = '';
              if (phoneDigitsInput) phoneDigitsInput.value = '';
              if (phonePrefixSel) phonePrefixSel.value = '';
              syncHidden();
              syncPhoneHidden();
              setStatus('', false, false);
              searchInput.focus();
            });
          }
        }
      }

      function applyClient(c) {
        const t = c.client_type || 'natural';
        radios.forEach((r) => { r.checked = r.value === t; });
        populatePrefixes(t, c.doc_prefix);
        updateLabelsAndLimits(t);
        if (c.doc_number) numInput.value = c.doc_number;
        syncHidden();

        if (nameInput) nameInput.value = c.name || '';
        if (phoneHidden && phoneDigitsInput) {
          const ph = parsePhone(c.phone || '');
          if (phonePrefixSel && ph.prefix) {
            if (!Array.from(phonePrefixSel.options).some((o) => o.value === ph.prefix)) {
              const opt = document.createElement('option');
              opt.value = ph.prefix;
              opt.textContent = ph.prefix;
              phonePrefixSel.appendChild(opt);
            }
            phonePrefixSel.value = ph.prefix;
          }
          phoneDigitsInput.value = ph.number || '';
          syncPhoneHidden();
        }
        if ((group.dataset.tpLabelBase || '').toLowerCase() === 'destinatario') {
          const emailInput = group.closest('form')?.querySelector('[name="recipient_email"]');
          if (emailInput && c.email) emailInput.value = c.email;
        }

        if (sumType) sumType.textContent = c.client_type_label || 'Natural';
        if (sumDoc) sumDoc.textContent = c.document || '—';
        if (sumPhone) sumPhone.textContent = c.phone || '—';
        if (sumName) sumName.textContent = c.name || '—';
        if (manualFields) manualFields.classList.add('hidden');
        if (summaryBox) summaryBox.classList.remove('hidden');

        searchInput.value = `${c.name} (${c.document})`;
        resultsBox.classList.add('hidden');
        setStatus('Cliente cargado', true, true);
      }

      function registerNewFromQuery(rawQuery) {
        if (summaryBox) summaryBox.classList.add('hidden');
        if (manualFields) manualFields.classList.remove('hidden');
        const q = (rawQuery || '').trim();
        const parsed = parseDoc(q);
        if (parsed.number && parsed.number.length >= 4) {
          const t = ['J', 'G', 'C'].includes(parsed.prefix) ? 'juridico' : 'natural';
          radios.forEach((r) => { r.checked = r.value === t; });
          populatePrefixes(t, parsed.prefix);
          updateLabelsAndLimits(t);
          numInput.value = parsed.number;
          syncHidden();
          if (nameInput) nameInput.focus();
        } else if (nameInput && q) {
          nameInput.value = q;
          numInput.focus();
        }
        resultsBox.classList.add('hidden');
        setStatus('Nuevo cliente (se registrará al guardar)', false, true);
      }

      searchInput.addEventListener('input', () => {
        clearTimeout(debounceTimer);
        const q = searchInput.value.trim();
        if (q.length < 2) {
          resultsBox.classList.add('hidden');
          resultsBox.innerHTML = '';
          return;
        }
        debounceTimer = setTimeout(async () => {
          try {
            const res = await fetch(`/api/clients/search/?q=${encodeURIComponent(q)}`);
            const data = await res.json();
            const list = (data && data.results) || [];
            if (list.length > 0) {
              resultsBox.innerHTML = '';
              list.forEach((c) => {
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'w-full text-left px-4 py-3 hover:bg-[#FAF9F6] flex items-center justify-between gap-3 text-xs transition cursor-pointer';
                const solvencyBadge = c.is_solvent
                  ? `<span class="text-[10px] font-bold px-2.5 py-0.5 rounded-full border uppercase" style="background:color-mix(in srgb, var(--color-success) 12%, white); color:var(--color-success); border-color:color-mix(in srgb, var(--color-success) 35%, white);">SOLVENTE</span>`
                  : `<span class="text-[10px] font-bold px-2.5 py-0.5 rounded-full border bg-amber-50 text-amber-800 border-amber-200 uppercase">PENDIENTE (${c.pending_count})</span>`;
                btn.innerHTML = `
                  <div class="min-w-0">
                    <div class="font-extrabold text-slate-900 uppercase truncate">${c.name}</div>
                    <div class="text-xs font-mono text-slate-500 mt-0.5">${c.document}${c.phone ? ' • ' + c.phone : ''}</div>
                  </div>
                  <div class="flex flex-col items-end gap-1 shrink-0">
                    <span class="text-[10px] font-bold px-2.5 py-0.5 rounded-full border bg-white text-slate-700" style="border-color:#D8D5CB;">${c.client_type_label}</span>
                    ${solvencyBadge}
                  </div>
                `;
                btn.addEventListener('click', () => applyClient(c));
                resultsBox.appendChild(btn);
              });
              resultsBox.classList.remove('hidden');
            } else {
              resultsBox.innerHTML = '';
              const emptyDiv = document.createElement('div');
              emptyDiv.className = 'p-5 text-center space-y-3';
              emptyDiv.innerHTML = `
                <div class="text-xs sm:text-sm text-slate-600">No se encontraron resultados. ¿Desea registrar un nuevo cliente?</div>
              `;
              const regBtn = document.createElement('button');
              regBtn.type = 'button';
              regBtn.className = 'inline-flex items-center justify-center gap-2 py-2.5 px-5 rounded-full text-white text-xs sm:text-sm font-bold shadow-sm hover:opacity-95 transition cursor-pointer';
              regBtn.style.background = 'var(--color-primary)';
              regBtn.innerHTML = '<span class="material-symbols-outlined text-base">person_add</span><span>Registrar Cliente</span>';
              regBtn.addEventListener('click', () => registerNewFromQuery(q));
              emptyDiv.appendChild(regBtn);
              resultsBox.appendChild(emptyDiv);
              resultsBox.classList.remove('hidden');
            }
          } catch (_) {
            resultsBox.classList.add('hidden');
          }
        }, 250);
      });

      const docExistsMsg = group.querySelector('[data-tp-doc-exists-msg]');
      let docCheckTimer = null;

      function clearDocWarning() {
        numInput.setCustomValidity('');
        if (docExistsMsg) {
          docExistsMsg.classList.add('hidden');
          docExistsMsg.innerHTML = '';
        }
      }

      async function checkDuplicateDocument() {
        if (!manualFields || manualFields.classList.contains('hidden')) {
          clearDocWarning();
          return;
        }
        const fullDoc = (hiddenDoc.value || '').trim();
        if (!fullDoc || (numInput.value || '').length < 6) {
          clearDocWarning();
          return;
        }
        try {
          const res = await fetch(`/api/clients/check-document/?document=${encodeURIComponent(fullDoc)}`);
          const data = await res.json();
          if (data && data.exists && data.client) {
            const c = data.client;
            numInput.setCustomValidity(`El documento ${c.document} ya está registrado.`);
            if (docExistsMsg) {
              docExistsMsg.innerHTML = `<span>Ya existe <strong>${c.name}</strong> (${c.document}).</span>`;
              const useBtn = document.createElement('button');
              useBtn.type = 'button';
              useBtn.className = 'underline font-extrabold cursor-pointer shrink-0';
              useBtn.style.color = 'var(--color-primary)';
              useBtn.textContent = 'Cargar cliente';
              useBtn.addEventListener('click', () => {
                clearDocWarning();
                applyClient(c);
              });
              docExistsMsg.appendChild(useBtn);
              docExistsMsg.classList.remove('hidden');
            }
          } else {
            clearDocWarning();
          }
        } catch (_) {
          clearDocWarning();
        }
      }

      function scheduleDocCheck() {
        clearTimeout(docCheckTimer);
        docCheckTimer = setTimeout(checkDuplicateDocument, 250);
      }

      prefixSel.addEventListener('change', scheduleDocCheck);
      numInput.addEventListener('input', scheduleDocCheck);
      numInput.addEventListener('blur', checkDuplicateDocument);
      radios.forEach((r) => r.addEventListener('change', scheduleDocCheck));

      document.addEventListener('click', (e) => {
        if (!group.contains(e.target)) {
          resultsBox.classList.add('hidden');
        }
      });
    }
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
