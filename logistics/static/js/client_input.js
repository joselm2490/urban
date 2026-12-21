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
              regBtn.addEventListener('click', () => {
                resultsBox.classList.add('hidden');
                openQuickClientModal(q, applyClient);
              });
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

  function openQuickClientModal(rawQuery, onClientReady) {
    let modal = document.getElementById('urban-quick-client-modal');
    if (!modal) {
      modal = document.createElement('div');
      modal.id = 'urban-quick-client-modal';
      modal.className = 'hidden fixed inset-0 items-center justify-center bg-slate-900/60 backdrop-blur-sm p-4';
      modal.style.zIndex = '9999';
      modal.innerHTML = `
        <div class="bg-white rounded-3xl w-full shadow-2xl border overflow-hidden mx-auto" style="max-width: 32rem; border-color:#E2E0D8;">
          <div class="px-5 py-4 border-b flex items-center justify-between" style="background:#FAF9F6; border-color:#EAE8E0;">
            <div class="flex items-center gap-2.5">
              <span class="material-symbols-outlined text-xl" style="color:var(--color-primary);">person_add</span>
              <h3 class="font-display font-bold text-base" style="color:var(--color-secondary);">Registrar Nuevo Cliente</h3>
            </div>
            <button type="button" id="uqc-close-btn" class="p-1.5 rounded-full hover:bg-slate-200/70 text-slate-500 cursor-pointer">
              <span class="material-symbols-outlined text-xl">close</span>
            </button>
          </div>
          <form id="uqc-form" class="p-5 space-y-3.5 text-xs sm:text-sm">
            <div>
              <label class="block text-[11px] font-bold uppercase text-slate-500 mb-1">Tipo de Cliente</label>
              <select id="uqc-type" class="w-full rounded-xl border px-3 py-2 bg-[#FAF9F6]" style="border-color:#D8D5CB;">
                <option value="natural">Persona Natural</option>
                <option value="juridico">Persona Jurídica</option>
                <option value="firma">Firma Personal</option>
              </select>
            </div>
            <div>
              <label class="block text-[11px] font-bold uppercase text-slate-500 mb-1">Cédula / RIF *</label>
              <div class="flex gap-2">
                <select id="uqc-prefix" class="w-20 rounded-xl border px-2.5 py-2 bg-[#FAF9F6] font-mono font-bold" style="border-color:#D8D5CB;">
                  <option value="V">V</option>
                  <option value="E">E</option>
                  <option value="J">J</option>
                  <option value="G">G</option>
                  <option value="P">P</option>
                </select>
                <input id="uqc-number" type="text" inputmode="numeric" maxlength="12" required placeholder="Ej: 20651005" class="flex-1 rounded-xl border px-3 py-2 bg-[#FAF9F6] font-mono" style="border-color:#D8D5CB;">
              </div>
              <div id="uqc-dup-box" class="hidden mt-2 p-2.5 rounded-xl border text-xs flex items-center justify-between gap-2" style="background:#FFF5F0; border-color:rgba(255,77,0,0.35); color:#9A3412;">
                <span id="uqc-dup-msg"></span>
                <button type="button" id="uqc-load-existing" class="font-extrabold underline shrink-0 cursor-pointer" style="color:var(--color-primary);">Cargar cliente</button>
              </div>
            </div>
            <div>
              <label class="block text-[11px] font-bold uppercase text-slate-500 mb-1">Nombre / Razón Social *</label>
              <input id="uqc-name" type="text" required placeholder="Nombre completo o empresa" class="w-full rounded-xl border px-3 py-2 bg-[#FAF9F6]" style="border-color:#D8D5CB;">
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label class="block text-[11px] font-bold uppercase text-slate-500 mb-1">Teléfono Móvil *</label>
                <div class="flex items-center gap-2">
                  <select id="uqc-phone-code" required class="rounded-xl border px-2 py-2 bg-[#FAF9F6] font-mono text-xs sm:text-sm" style="width:6rem; flex:0 0 6rem; border-color:#D8D5CB;">
                    <option value="">Cód.</option>
                    <option value="0412">0412</option>
                    <option value="0414">0414</option>
                    <option value="0416">0416</option>
                    <option value="0422">0422</option>
                    <option value="0424">0424</option>
                    <option value="0426">0426</option>
                  </select>
                  <input id="uqc-phone-num" type="text" inputmode="numeric" maxlength="7" minlength="7" required placeholder="1234567" class="rounded-xl border px-3 py-2 bg-[#FAF9F6] font-mono" style="flex:1 1 0%; min-width:0; border-color:#D8D5CB;">
                </div>
              </div>
              <div>
                <label class="block text-[11px] font-bold uppercase text-slate-500 mb-1">Correo Electrónico</label>
                <input id="uqc-email" type="email" placeholder="opcional@correo.com" class="w-full rounded-xl border px-3 py-2 bg-[#FAF9F6]" style="border-color:#D8D5CB;">
              </div>
            </div>
            <div>
              <label class="block text-[11px] font-bold uppercase text-slate-500 mb-1">Dirección</label>
              <input id="uqc-address" type="text" placeholder="Dirección fiscal o de domicilio (opcional)" class="w-full rounded-xl border px-3 py-2 bg-[#FAF9F6]" style="border-color:#D8D5CB;">
            </div>
            <div id="uqc-error" class="hidden text-xs font-bold text-rose-600"></div>
            <div class="pt-2 flex items-center justify-end gap-2">
              <button type="button" id="uqc-cancel-btn" class="px-4 py-2 rounded-xl border font-bold text-xs bg-white hover:bg-slate-50 cursor-pointer" style="border-color:#D8D5CB; color:var(--color-secondary);">Cancelar</button>
              <button type="submit" id="uqc-submit-btn" class="px-5 py-2 rounded-xl text-white font-bold text-xs shadow-xs hover:opacity-95 cursor-pointer" style="background:var(--color-primary);">Guardar Cliente</button>
            </div>
          </form>
        </div>
      `;
      document.body.appendChild(modal);
      modal.addEventListener('click', (ev) => {
        if (ev.target === modal) closeQuickModal();
      });
      modal.querySelector('#uqc-close-btn').addEventListener('click', closeQuickModal);
      modal.querySelector('#uqc-cancel-btn').addEventListener('click', closeQuickModal);
    }

    function closeQuickModal() {
      modal.classList.add('hidden');
      modal.classList.remove('flex');
    }

    const typeSel = modal.querySelector('#uqc-type');
    const prefixSel = modal.querySelector('#uqc-prefix');
    const numInput = modal.querySelector('#uqc-number');
    const nameInput = modal.querySelector('#uqc-name');
    const phoneCodeSel = modal.querySelector('#uqc-phone-code');
    const phoneNumInput = modal.querySelector('#uqc-phone-num');
    const emailInput = modal.querySelector('#uqc-email');
    const addrInput = modal.querySelector('#uqc-address');
    const dupBox = modal.querySelector('#uqc-dup-box');
    const dupMsg = modal.querySelector('#uqc-dup-msg');
    const loadExistingBtn = modal.querySelector('#uqc-load-existing');
    const errBox = modal.querySelector('#uqc-error');
    const submitBtn = modal.querySelector('#uqc-submit-btn');
    const form = modal.querySelector('#uqc-form');

    let dupClient = null;
    let checkTimer = null;

    const resetState = () => {
      errBox.classList.add('hidden');
      errBox.textContent = '';
      dupBox.classList.add('hidden');
      dupClient = null;
      submitBtn.disabled = false;
      submitBtn.classList.remove('opacity-50', 'cursor-not-allowed');
    };

    const verifyDuplicate = async () => {
      const cleanNum = (numInput.value || '').replace(/\D/g, '');
      numInput.value = cleanNum;
      if (cleanNum.length < 5) {
        dupBox.classList.add('hidden');
        dupClient = null;
        submitBtn.disabled = false;
        submitBtn.classList.remove('opacity-50', 'cursor-not-allowed');
        return false;
      }
      const doc = `${prefixSel.value}-${cleanNum}`;
      try {
        const res = await fetch(`/api/clients/check-document/?document=${encodeURIComponent(doc)}`);
        const data = await res.json();
        if (data && data.exists && data.client) {
          dupClient = data.client;
          dupMsg.innerHTML = `Ya está registrado: <strong>${dupClient.name}</strong> (${dupClient.document})`;
          dupBox.classList.remove('hidden');
          submitBtn.disabled = true;
          submitBtn.classList.add('opacity-50', 'cursor-not-allowed');
          return true;
        }
      } catch (_) {}
      dupBox.classList.add('hidden');
      dupClient = null;
      submitBtn.disabled = false;
      submitBtn.classList.remove('opacity-50', 'cursor-not-allowed');
      return false;
    };

    resetState();
    phoneCodeSel.value = '';
    phoneNumInput.value = '';
    emailInput.value = '';
    addrInput.value = '';
    phoneNumInput.oninput = () => {
      phoneNumInput.value = (phoneNumInput.value || '').replace(/\D/g, '').slice(0, 7);
    };

    const q = (rawQuery || '').trim();
    const m = q.toUpperCase().match(/^([VEJGPC])?[-\s]?(\d{4,12})$/);
    if (m) {
      const p = m[1] || 'V';
      prefixSel.value = ['V', 'E', 'J', 'G', 'P'].includes(p) ? p : 'V';
      typeSel.value = ['J', 'G'].includes(prefixSel.value) ? 'juridico' : 'natural';
      numInput.value = m[2];
      nameInput.value = '';
    } else {
      prefixSel.value = 'V';
      typeSel.value = 'natural';
      numInput.value = '';
      nameInput.value = q;
    }

    prefixSel.onchange = () => verifyDuplicate();
    numInput.oninput = () => {
      clearTimeout(checkTimer);
      checkTimer = setTimeout(verifyDuplicate, 220);
    };
    numInput.onblur = () => verifyDuplicate();

    loadExistingBtn.onclick = () => {
      if (dupClient && typeof onClientReady === 'function') {
        onClientReady(dupClient);
        closeQuickModal();
      }
    };

    form.onsubmit = async (ev) => {
      ev.preventDefault();
      errBox.classList.add('hidden');
      const isDup = await verifyDuplicate();
      if (isDup) return;

      const phoneCode = (phoneCodeSel.value || '').trim();
      const phoneNum = (phoneNumInput.value || '').replace(/\D/g, '');
      if (!phoneCode || phoneNum.length !== 7) {
        errBox.textContent = 'Seleccione un código (0412/0414/0416/0422/0424/0426) e ingrese 7 dígitos.';
        errBox.classList.remove('hidden');
        return;
      }

      submitBtn.disabled = true;
      submitBtn.textContent = 'Guardando...';
      try {
        const fd = new FormData();
        fd.append('client_type', typeSel.value);
        fd.append('doc_prefix', prefixSel.value);
        fd.append('doc_number', numInput.value.trim());
        fd.append('name', nameInput.value.trim());
        fd.append('phone', `${phoneCode}-${phoneNum}`);
        fd.append('email', emailInput.value.trim());
        fd.append('address', addrInput.value.trim());
        fd.append('is_active', '1');

        const res = await fetch('/api/clients/save/', {
          method: 'POST',
          headers: { 'X-CSRFToken': window.UrbanUI ? UrbanUI.getCsrfToken() : '' },
          body: fd,
        });
        const data = await res.json();
        if (data.success && data.client) {
          if (typeof onClientReady === 'function') onClientReady(data.client);
          closeQuickModal();
        } else {
          errBox.textContent = data.error || 'No se pudo registrar el cliente.';
          errBox.classList.remove('hidden');
        }
      } catch (_) {
        errBox.textContent = 'Error de conexión al registrar el cliente.';
        errBox.classList.remove('hidden');
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = 'Guardar Cliente';
      }
    };

    modal.classList.remove('hidden');
    modal.classList.add('flex');
    verifyDuplicate();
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
