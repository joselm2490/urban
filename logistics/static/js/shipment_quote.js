(function () {
  const cfg = window.QUOTE_CONFIG || {};
  const branches = JSON.parse(document.getElementById('quote-branches-data')?.textContent || '[]');

  const originLatEl = document.getElementById('origin_lat');
  const originLngEl = document.getElementById('origin_lng');
  const destLatEl = document.getElementById('dest_lat');
  const destLngEl = document.getElementById('dest_lng');
  const weightEl = document.getElementById('weight_kg_input');
  const piecesEl = document.getElementById('pieces_count_input');
  const addPieceBtn = document.getElementById('btn-add-piece');
  const piecesBox = document.getElementById('pieces-breakdown-box');
  const piecesListEl = document.getElementById('pieces-rows-list');
  const piecesTotalBadge = document.getElementById('pieces-total-badge');
  const weightSumHint = document.getElementById('weight-sum-hint');
  const paymentEl = document.getElementById('payment_modality_select');
  const pkgTypeEl = document.getElementById('package_type_select');
  const declaredEl = document.getElementById('declared_value_input');

  const descriptionEl = document.getElementById('description_input');
  let pieceItems = [{ type: 'merchandise', weight: parseFloat(weightEl?.value) || '', declared_value: '10.00', description: '' }];

  function syncTotalWeightFromPieces(triggerQuote = true) {
    const sumWeight = pieceItems.reduce((acc, it) => acc + (parseFloat(it.weight) || 0), 0);
    const totalWeight = Math.round(sumWeight * 100) / 100;
    const sumVal = pieceItems.reduce((acc, it) => acc + (parseFloat(it.declared_value) || 0), 0);
    const totalVal = Math.round(sumVal * 100) / 100;

    if (weightEl) {
      weightEl.value = totalWeight > 0 ? totalWeight.toFixed(2) : '';
    }
    if (declaredEl) {
      declaredEl.value = totalVal.toFixed(2);
    }
    if (descriptionEl) {
      const descParts = pieceItems
        .map((it, idx) => {
          const d = (it.description || '').trim();
          const label = it.type === 'document' ? `Sobre #${idx + 1}` : `Paquete #${idx + 1}`;
          return d ? `${label}: ${d}` : label;
        });
      descriptionEl.value = descParts.join(' | ');
    }
    if (piecesEl) piecesEl.value = String(pieceItems.length);
    if (pkgTypeEl) {
      const allDocs = pieceItems.length > 0 && pieceItems.every((it) => it.type === 'document');
      pkgTypeEl.value = allDocs ? 'document' : 'merchandise';
    }
    if (piecesTotalBadge) {
      const pkgCount = pieceItems.filter((it) => it.type !== 'document').length;
      const docCount = pieceItems.filter((it) => it.type === 'document').length;
      const parts = [];
      if (pkgCount > 0) parts.push(`${pkgCount} ${pkgCount === 1 ? 'paquete' : 'paquetes'}`);
      if (docCount > 0) parts.push(`${docCount} ${docCount === 1 ? 'sobre' : 'sobres'}`);
      piecesTotalBadge.textContent = `Total: ${totalWeight.toFixed(2)} kg • $${totalVal.toFixed(2)} • ${parts.join(', ')}`;
    }
    if (triggerQuote && totalWeight > 0) scheduleQuote();
  }

  function renderPieceRows() {
    if (!piecesListEl) return;
    piecesListEl.innerHTML = pieceItems.map((it, idx) => {
      const wVal = it.weight !== '' && it.weight !== null && !Number.isNaN(parseFloat(it.weight)) && parseFloat(it.weight) > 0
        ? String(it.weight)
        : '';
      const dvVal = it.declared_value !== '' && it.declared_value !== null && !Number.isNaN(parseFloat(it.declared_value))
        ? String(it.declared_value)
        : '';
      const isDoc = it.type === 'document';
      const labelTitle = isDoc ? `Sobre #${idx + 1}` : `Paquete #${idx + 1}`;
      const overLimit = isDoc && parseFloat(it.weight) > 0.25;
      const removeBtn = pieceItems.length > 1
        ? `<button type="button" data-remove-piece="${idx}" title="Quitar pieza"
            class="p-1.5 rounded-lg text-rose-500 hover:bg-rose-50 shrink-0 cursor-pointer">
            <span class="material-symbols-outlined text-base">close</span>
          </button>`
        : '';
      return `
      <div class="bg-white p-3 rounded-xl border ${overLimit ? 'border-rose-400 bg-rose-50/40' : 'border-slate-200'} space-y-2">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span class="px-2.5 py-1 rounded-lg ${isDoc ? 'bg-amber-50 text-amber-900' : 'bg-sky-50 text-sky-900'} font-extrabold text-[11px] shrink-0">${labelTitle}</span>
            <select name="piece_type[]" data-piece-type-idx="${idx}" class="!py-1 !px-2 !text-xs font-semibold w-28">
              <option value="merchandise" ${!isDoc ? 'selected' : ''}>Paquete</option>
              <option value="document" ${isDoc ? 'selected' : ''}>Sobre</option>
            </select>
          </div>
          ${removeBtn}
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-12 gap-2">
          <div class="sm:col-span-3">
            <label class="block text-[10px] font-bold text-slate-500 uppercase mb-0.5">Peso (kg) *</label>
            <input type="number" step="0.01" min="0.01" ${isDoc ? 'max="0.25"' : ''} name="piece_weight[]" data-piece-idx="${idx}"
              value="${wVal}" required
              class="!py-1.5 !px-2.5 !text-xs font-bold w-full" placeholder="${isDoc ? 'Máx 0.25' : '0.00'}" />
          </div>
          <div class="sm:col-span-3">
            <label class="block text-[10px] font-bold text-slate-500 uppercase mb-0.5">Valor Decl. ($) *</label>
            <input type="number" step="0.01" min="${isDoc ? '0' : '10'}" max="5000" name="piece_declared_value[]" data-piece-val-idx="${idx}"
              value="${dvVal}" required
              class="!py-1.5 !px-2.5 !text-xs font-bold w-full" placeholder="${isDoc ? '0.00' : '10.00'}" />
          </div>
          <div class="sm:col-span-6">
            <label class="block text-[10px] font-bold text-slate-500 uppercase mb-0.5">Contenido *</label>
            <input type="text" name="piece_description[]" data-piece-desc-idx="${idx}"
              value="${(it.description || '').replace(/"/g, '&quot;')}" required
              class="!py-1.5 !px-2.5 !text-xs w-full" placeholder="${isDoc ? 'Ej: Documentos legales' : 'Ej: Repuestos / Electrónica'}" />
          </div>
        </div>
        ${overLimit ? '<p class="text-[11px] text-rose-600 font-semibold">Un sobre no puede superar los 250 gramos (0.25 kg).</p>' : ''}
      </div>
    `;
    }).join('');

    piecesListEl.querySelectorAll('[data-piece-type-idx]').forEach((sel) => {
      sel.addEventListener('change', () => {
        const i = parseInt(sel.dataset.pieceTypeIdx, 10);
        if (!Number.isNaN(i) && pieceItems[i]) {
          const newType = sel.value === 'document' ? 'document' : 'merchandise';
          pieceItems[i].type = newType;
          if (newType === 'document' && (!pieceItems[i].declared_value || parseFloat(pieceItems[i].declared_value) === 10)) {
            pieceItems[i].declared_value = '0.00';
          } else if (newType === 'merchandise' && (!pieceItems[i].declared_value || parseFloat(pieceItems[i].declared_value) < 10)) {
            pieceItems[i].declared_value = '10.00';
          }
          renderPieceRows();
          syncTotalWeightFromPieces(true);
        }
      });
    });
    piecesListEl.querySelectorAll('[data-piece-idx]').forEach((inp) => {
      inp.addEventListener('input', () => {
        const i = parseInt(inp.dataset.pieceIdx, 10);
        if (!Number.isNaN(i) && pieceItems[i]) {
          pieceItems[i].weight = inp.value === '' ? '' : (parseFloat(inp.value) || 0);
          const card = inp.closest('.bg-white');
          const isDoc = pieceItems[i].type === 'document';
          const over = isDoc && parseFloat(pieceItems[i].weight) > 0.25;
          if (card) {
            card.classList.toggle('border-rose-400', over);
            card.classList.toggle('bg-rose-50/40', over);
            card.classList.toggle('border-slate-200', !over);
            let errP = card.querySelector('.text-rose-600');
            if (over && !errP) {
              errP = document.createElement('p');
              errP.className = 'text-[11px] text-rose-600 font-semibold';
              errP.textContent = 'Un sobre no puede superar los 250 gramos (0.25 kg).';
              card.appendChild(errP);
            } else if (!over && errP) {
              errP.remove();
            }
          }
          syncTotalWeightFromPieces(true);
        }
      });
    });
    piecesListEl.querySelectorAll('[data-piece-val-idx]').forEach((inp) => {
      inp.addEventListener('input', () => {
        const i = parseInt(inp.dataset.pieceValIdx, 10);
        if (!Number.isNaN(i) && pieceItems[i]) {
          pieceItems[i].declared_value = inp.value;
          syncTotalWeightFromPieces(true);
        }
      });
    });
    piecesListEl.querySelectorAll('[data-piece-desc-idx]').forEach((inp) => {
      inp.addEventListener('input', () => {
        const i = parseInt(inp.dataset.pieceDescIdx, 10);
        if (!Number.isNaN(i) && pieceItems[i]) {
          pieceItems[i].description = inp.value;
          syncTotalWeightFromPieces(false);
        }
      });
    });
    piecesListEl.querySelectorAll('[data-remove-piece]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const i = parseInt(btn.dataset.removePiece, 10);
        if (pieceItems.length > 1 && !Number.isNaN(i)) {
          pieceItems.splice(i, 1);
          renderPieceRows();
          syncTotalWeightFromPieces(true);
        }
      });
    });
  }

  function resizePieceItems(targetCount) {
    const n = Math.min(20, Math.max(1, parseInt(targetCount, 10) || 1));
    while (pieceItems.length < n) {
      pieceItems.push({ type: 'merchandise', weight: '', declared_value: '10.00', description: '' });
    }
    if (pieceItems.length > n) {
      pieceItems = pieceItems.slice(0, n);
    }
    renderPieceRows();
    syncTotalWeightFromPieces(true);
  }

  addPieceBtn?.addEventListener('click', () => resizePieceItems(pieceItems.length + 1));
  renderPieceRows();
  const branchSelect = document.getElementById('origin_branch_select');
  const destBranchSelect = document.getElementById('destination_branch_select');
  const originAddrEl = document.getElementById('origin_address');
  const destAddrEl = document.getElementById('destination_address');

  let activeMode = 'dest';
  let officeMarkers = [];
  let activeRelayIds = [];
  const modeOriginBtn = document.getElementById('mode-origin-btn');
  const modeDestBtn = document.getElementById('mode-dest-btn');

  function setMode(mode) {
    if (cfg.lockOrigin) {
      activeMode = 'dest';
      return;
    }
    activeMode = mode;
    if (mode === 'origin') {
      if (modeOriginBtn) {
        modeOriginBtn.className = 'px-3 py-1.5 rounded-lg text-white font-bold';
        modeOriginBtn.style.background = '#141517';
      }
      if (modeDestBtn) {
        modeDestBtn.className = 'px-3 py-1.5 rounded-lg bg-slate-100 text-slate-700';
        modeDestBtn.style.background = '';
      }
    } else {
      if (modeDestBtn) {
        modeDestBtn.className = 'px-3 py-1.5 rounded-lg text-white font-bold';
        modeDestBtn.style.background = '#FF4D00';
      }
      if (modeOriginBtn) {
        modeOriginBtn.className = 'px-3 py-1.5 rounded-lg bg-slate-100 text-slate-700';
        modeOriginBtn.style.background = '';
      }
    }
  }
  modeOriginBtn?.addEventListener('click', () => setMode('origin'));
  modeDestBtn?.addEventListener('click', () => setMode('dest'));

  const map = UrbanMap.createMap('quote-map', {
    center: [-66.5, 8.8],
    zoom: 5.5,
  });

  function getBranchById(id) {
    return branches.find((b) => String(b.id) === String(id)) || null;
  }

  function makeCompactDotEl(label, bgColor, sizePx) {
    const el = document.createElement('div');
    el.style.width = `${sizePx}px`;
    el.style.height = `${sizePx}px`;
    el.style.borderRadius = '9999px';
    el.style.background = bgColor;
    el.style.border = '2px solid #ffffff';
    el.style.boxShadow = '0 2px 6px rgba(15,23,42,0.28)';
    el.style.display = 'flex';
    el.style.alignItems = 'center';
    el.style.justifyContent = 'center';
    el.style.color = '#ffffff';
    el.style.fontWeight = '800';
    el.style.fontSize = sizePx >= 24 ? '11px' : '9px';
    el.style.fontFamily = 'Inter, system-ui, sans-serif';
    if (label) el.textContent = label;
    return el;
  }

  function renderOfficeMarkers() {
    officeMarkers.forEach((m) => m.remove());
    officeMarkers = [];
    const oId = String(branchSelect.value);
    const dId = String(destBranchSelect.value);

    branches.forEach((b) => {
      if (b.lat == null || b.lng == null) return;
      const isOrigin = String(b.id) === oId;
      const isDest = String(b.id) === dId;
      const relayIdx = activeRelayIds.indexOf(b.id);
      let el;
      if (isDest) {
        el = UrbanMap.makePinEl('Destino');
      } else if (isOrigin) {
        el = UrbanMap.makePinEl('Origen');
      } else if (relayIdx !== -1) {
        el = makeCompactDotEl(`R${relayIdx + 1}`, '#26282C', 28);
      } else if (b.branch_level === 'principal') {
        el = makeCompactDotEl('P', '#d97706', 26);
      } else if (b.branch_level === 'primary' || b.is_collection_center) {
        el = makeCompactDotEl('D', '#0d9488', 24);
      } else {
        el = makeCompactDotEl('', '#52525B', 12);
      }

      el.title = `${b.name} (${b.level_label || 'Sucursal'})`;
      el.style.cursor = 'pointer';
      el.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (activeMode === 'origin') {
          if (String(b.id) === String(destBranchSelect.value)) {
            UrbanMap.showMapToast(map.getContainer(), 'Elige una oficina distinta al destino');
            return;
          }
          branchSelect.value = String(b.id);
        } else {
          if (String(b.id) === String(branchSelect.value)) {
            UrbanMap.showMapToast(map.getContainer(), 'Elige una oficina distinta al origen');
            return;
          }
          destBranchSelect.value = String(b.id);
        }
        syncOfficeSelection();
      });

      const m = new maplibregl.Marker({ element: el })
        .setLngLat([Number(b.lng), Number(b.lat)])
        .addTo(map);
      officeMarkers.push(m);
    });
  }

  let debounceTimer = null;

  // ── Searchable Destination Combobox ──
  const comboBtn = document.getElementById('dest-combo-btn');
  const comboLabel = document.getElementById('dest-combo-label');
  const comboPanel = document.getElementById('dest-combo-panel');
  const comboSearch = document.getElementById('dest-combo-search');
  const comboList = document.getElementById('dest-combo-list');
  const comboError = document.getElementById('dest-combo-error');
  const createForm = document.getElementById('shipment-create-form');

  function showDestRequiredError() {
    if (comboBtn) {
      comboBtn.classList.remove('border-slate-300');
      comboBtn.classList.add('border-rose-500', 'ring-2', 'ring-rose-200');
    }
    comboError?.classList.remove('hidden');
  }

  function clearDestRequiredError() {
    if (comboBtn) {
      comboBtn.classList.remove('border-rose-500', 'ring-2', 'ring-rose-200');
      comboBtn.classList.add('border-slate-300');
    }
    comboError?.classList.add('hidden');
  }

  destBranchSelect?.addEventListener('invalid', () => {
    showDestRequiredError();
    comboBtn?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  });

  createForm?.addEventListener('submit', (ev) => {
    if (!destBranchSelect?.value) {
      ev.preventDefault();
      showDestRequiredError();
      comboBtn?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      renderComboList(comboSearch?.value || '');
      comboPanel?.classList.remove('hidden');
      setTimeout(() => comboSearch?.focus(), 60);
    }
  });

  function updateComboLabel() {
    if (!comboLabel || !destBranchSelect) return;
    const b = getBranchById(destBranchSelect.value);
    if (b) {
      comboLabel.textContent = `${b.city} — ${b.name} (${b.level_label || 'Sucursal'})`;
      comboLabel.classList.remove('text-slate-400');
      comboLabel.classList.add('text-slate-900');
    } else {
      comboLabel.textContent = 'Seleccione agencia destino...';
      comboLabel.classList.add('text-slate-400');
      comboLabel.classList.remove('text-slate-900');
    }
  }

  function renderComboList(filterText = '') {
    if (!comboList) return;
    const q = (filterText || '').trim().toLowerCase();
    const oId = String(branchSelect?.value || '');
    const dId = String(destBranchSelect?.value || '');

    const filtered = branches.filter((b) => {
      if (String(b.id) === oId) return false;
      if (!q) return true;
      const hay = `${b.city} ${b.state} ${b.name} ${b.code} ${b.level_label || ''}`.toLowerCase();
      return hay.includes(q);
    });

    if (!filtered.length) {
      comboList.innerHTML = '<div class="p-4 text-center text-xs text-slate-400">No se encontraron oficinas con ese criterio.</div>';
      return;
    }

    comboList.innerHTML = filtered.map((b) => {
      const active = String(b.id) === dId;
      const pillCls = b.branch_level === 'principal'
        ? 'bg-amber-100 text-amber-900'
        : (b.branch_level === 'primary' ? 'bg-teal-100 text-teal-800' : 'bg-sky-50 text-sky-800');
      return `
        <button type="button" data-dest-id="${b.id}" class="w-full px-3.5 py-2.5 text-left hover:bg-sky-50 transition flex items-center justify-between gap-2 ${active ? 'bg-sky-50/90' : ''}">
          <div class="min-w-0">
            <div class="text-xs font-bold text-slate-900 truncate">${b.city} — ${b.name}</div>
            <div class="text-[11px] text-slate-500 truncate">${b.state} • ${b.code}</div>
          </div>
          <span class="px-2 py-0.5 rounded-full text-[10px] font-bold shrink-0 ${pillCls}">${b.level_label || 'Sucursal'}</span>
        </button>
      `;
    }).join('');

    comboList.querySelectorAll('[data-dest-id]').forEach((item) => {
      item.addEventListener('click', () => {
        destBranchSelect.value = item.dataset.destId;
        comboPanel?.classList.add('hidden');
        if (comboSearch) comboSearch.value = '';
        syncOfficeSelection();
      });
    });
  }

  comboBtn?.addEventListener('click', (ev) => {
    ev.stopPropagation();
    const isHidden = comboPanel.classList.contains('hidden');
    if (isHidden) {
      renderComboList(comboSearch?.value || '');
      comboPanel.classList.remove('hidden');
      setTimeout(() => comboSearch?.focus(), 30);
    } else {
      comboPanel.classList.add('hidden');
    }
  });

  comboSearch?.addEventListener('input', () => renderComboList(comboSearch.value));
  comboPanel?.addEventListener('click', (ev) => ev.stopPropagation());
  document.addEventListener('click', () => comboPanel?.classList.add('hidden'));

  function resetEmptyDestinationUI() {
    activeRelayIds = [];
    const badge = document.getElementById('quote-provider-badge');
    if (badge) badge.textContent = 'Sin ruta';
    const tName = document.getElementById('q-tariff-name');
    if (tName) tName.textContent = 'Seleccione una agencia destino para cotizar';
    const nearEl = document.getElementById('q-nearest-branch');
    if (nearEl) nearEl.textContent = '';
    const wEl = document.getElementById('q-charge-weight');
    if (wEl) wEl.textContent = `${(parseFloat(weightEl?.value) || 0).toFixed(2)} kg`;
    const dEl = document.getElementById('q-distance');
    if (dEl) dEl.textContent = '— km';
    const totEl = document.getElementById('q-total');
    if (totEl) totEl.textContent = '$0.00';
    const bsEl = document.getElementById('q-total-bs');
    if (bsEl) bsEl.textContent = 'Bs. 0,00';
    const brkEl = document.getElementById('q-breakdown');
    if (brkEl) brkEl.innerHTML = '<span>Elige una agencia destino en el selector o en el mapa para calcular flete, impuestos y relevos.</span>';
    const sumEl = document.getElementById('q-route-summary');
    if (sumEl) sumEl.textContent = 'Seleccione una agencia destino para ver la ruta y relevos.';
    const legBadge = document.getElementById('q-route-legs-badge');
    if (legBadge) legBadge.textContent = 'Sin destino';
    const legList = document.getElementById('q-route-legs-list');
    if (legList) legList.innerHTML = '<p class="text-xs text-slate-400">Aún no has seleccionado una agencia de destino.</p>';
  }

  function syncOfficeSelection() {
    const oOpt = branchSelect.selectedOptions[0];
    const dOpt = destBranchSelect.selectedOptions[0];
    if (oOpt && oOpt.dataset.lat) {
      originLatEl.value = parseFloat(oOpt.dataset.lat).toFixed(6);
      originLngEl.value = parseFloat(oOpt.dataset.lng).toFixed(6);
      if (oOpt.dataset.address) originAddrEl.value = oOpt.dataset.address;
    }
    const hasDest = Boolean(destBranchSelect && destBranchSelect.value && dOpt && dOpt.dataset.lat);
    if (hasDest) {
      clearDestRequiredError();
      destLatEl.value = parseFloat(dOpt.dataset.lat).toFixed(6);
      destLngEl.value = parseFloat(dOpt.dataset.lng).toFixed(6);
      if (dOpt.dataset.address) destAddrEl.value = dOpt.dataset.address;
      updateComboLabel();
      renderOfficeMarkers();
      scheduleQuote();
    } else {
      destLatEl.value = '';
      destLngEl.value = '';
      if (destAddrEl) destAddrEl.value = '';
      updateComboLabel();
      resetEmptyDestinationUI();
      renderOfficeMarkers();
    }
  }

  let quoteAbortCtrl = null;
  let retryCount = 0;

  async function requestQuote() {
    if (!destLatEl?.value || !destLngEl?.value) return;
    const badge = document.getElementById('quote-provider-badge');
    if (quoteAbortCtrl) quoteAbortCtrl.abort();
    quoteAbortCtrl = new AbortController();
    const timeoutId = setTimeout(() => quoteAbortCtrl.abort(), 5000);
    badge.textContent = 'Calculando ruta...';
    try {
      const res = await fetch(cfg.quoteUrl, {
        method: 'POST',
        signal: quoteAbortCtrl.signal,
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': UrbanUI.getCsrfToken(),
        },
        body: JSON.stringify({
          origin_branch_id: branchSelect?.value ? parseInt(branchSelect.value, 10) : null,
          dest_branch_id: destBranchSelect?.value ? parseInt(destBranchSelect.value, 10) : null,
          origin_lat: parseFloat(originLatEl.value),
          origin_lng: parseFloat(originLngEl.value),
          dest_lat: parseFloat(destLatEl.value),
          dest_lng: parseFloat(destLngEl.value),
          pieces_count: pieceItems.length,
          pieces_weights: pieceItems.map((it) => parseFloat(it.weight) || 0.1),
          weight_kg: parseFloat(weightEl.value) || 1.0,
          service_level: 'standard',
          payment_modality: paymentEl?.value || 'prepaid',
          delivery_modality: 'pickup_office',
          package_type: pkgTypeEl?.value || 'merchandise',
          declared_value: parseFloat(declaredEl?.value || '0'),
        }),
      });
      clearTimeout(timeoutId);
      retryCount = 0;
      const payload = await res.json();
      if (!payload.success) {
        badge.textContent = payload.error || 'Error en cotización';
        return;
      }
      const q = payload.quote;
      window.LAST_QUOTE = q;
      const sym = q.currency_symbol || '$';
      document.getElementById('q-tariff-name').textContent = `${q.zone_label} • Franja: ${q.weight_bracket_label}`;
      document.getElementById('q-charge-weight').textContent = `${q.weight_kg.toFixed(2)} kg`;
      const daysLbl = q.estimated_days_label || (q.route_plan && q.route_plan.estimated_days_label) || '1 a 2 días hábiles';
      document.getElementById('q-distance').innerHTML = `${q.distance_km.toFixed(1)} km <span class="block text-xs font-bold text-amber-300">${daysLbl}</span>`;
      document.getElementById('q-total').textContent = `${sym}${q.total_price.toFixed(2)}`;
      const bsEl = document.getElementById('q-total-bs');
      if (bsEl) bsEl.textContent = UrbanUI.formatBs(q.total_price_bs);
      const fpoLabel = q.fpo_applicable ? 'Franqueo Postal (8% flete base)' : 'Franqueo Postal (Exento ≥30 kg)';
      document.getElementById('q-breakdown').innerHTML = `
        <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
          <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <span class="text-[10px] font-mono uppercase tracking-wider text-slate-400">1. Cargos:</span>
            <span>Flete: <strong class="text-white">${sym}${q.freight_total.toFixed(2)}</strong> <span class="text-slate-400">(${UrbanUI.formatBs(q.freight_total_bs)})</span></span>
            <span class="text-slate-500">+</span>
            <span>Protección (${q.insurance_rate_pct}%): <strong class="text-white">${sym}${q.insurance_fee.toFixed(2)}</strong></span>
          </div>
          <div class="px-2 py-0.5 rounded-md bg-white/10 border border-white/15 text-white">
            <span class="text-slate-300">Subtotal (Base Imponible):</span> <strong class="font-mono">${sym}${q.subtotal.toFixed(2)}</strong>
          </div>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 pt-1.5 border-t border-white/10">
          <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <span class="text-[10px] font-mono uppercase tracking-wider text-slate-400">2. Impuestos (+ al Subtotal):</span>
            <span>+ IVA (16%): <strong class="text-white">${sym}${q.iva_fee.toFixed(2)}</strong></span>
            <span class="text-slate-500">•</span>
            <span>+ ${fpoLabel}: <strong class="text-white">${sym}${q.postal_stamp_fee.toFixed(2)}</strong></span>
          </div>
          <span class="text-emerald-300">Tasa BCV: <strong>Bs. ${q.exchange_rate_display}/$</strong></span>
        </div>
      `;
      if (q.nearest_branch) {
        document.getElementById('q-nearest-branch').textContent = `Retiro en Oficina • Tarifa por Peso (kg)`;
      }
      renderRouteTraceability(q.route_plan);
      badge.textContent = q.provider === 'osrm' ? 'Ruta por carretera' : 'Ruta estimada';

      if (q.coords_latlng && q.coords_latlng.length >= 2) {
        UrbanMap.drawRoute(map, 'quote-route', q.coords_latlng, {
          width: 5,
          fitBounds: true,
          padding: 55,
        });
      }
    } catch (e) {
      clearTimeout(timeoutId);
      if (e && e.name === 'AbortError') return;
      if (retryCount < 1) {
        retryCount += 1;
        badge.textContent = 'Reintentando...';
        setTimeout(requestQuote, 1000);
      } else {
        retryCount = 0;
        badge.textContent = 'Ruta estimada';
      }
    }
  }

  window.validateShipmentPieces = function () {
    for (let i = 0; i < pieceItems.length; i += 1) {
      const it = pieceItems[i];
      const w = parseFloat(it.weight) || 0;
      if (w <= 0) {
        return `Debe ingresar un peso válido para la pieza #${i + 1}.`;
      }
      if (it.type === 'document' && w > 0.25) {
        return `El Sobre #${i + 1} no puede superar los 250 gramos (0.25 kg).`;
      }
    }
    return null;
  };

  window.requestShipmentQuoteNow = requestQuote;

  function renderRouteTraceability(plan) {
    const summaryEl = document.getElementById('q-route-summary');
    const badgeEl = document.getElementById('q-route-legs-badge');
    const listEl = document.getElementById('q-route-legs-list');
    if (!plan || !listEl) return;

    activeRelayIds = plan.relay_branch_ids || [];
    renderOfficeMarkers();

    if (summaryEl) summaryEl.textContent = plan.summary || 'Plan de relevos por Centros de Distribución';
    const legs = plan.legs || [];
    if (badgeEl) {
      const daysTxt = plan.estimated_days_label ? ` • ${plan.estimated_days_label}` : '';
      badgeEl.textContent = (legs.length === 1 ? '1 tramo directo' : `${legs.length} tramos • ${activeRelayIds.length} relevo(s)`) + daysTxt;
    }
    if (!legs.length) {
      listEl.innerHTML = '<p class="text-xs text-slate-400">Selecciona oficinas distintas de origen y destino para ver la ruta de relevos.</p>';
      return;
    }

    const levelPill = (lvl, lbl) => {
      if (lvl === 'principal') return `<span class="px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 text-[10px] font-bold">${lbl}</span>`;
      if (lvl === 'primary') return `<span class="px-1.5 py-0.5 rounded bg-teal-100 text-teal-800 text-[10px] font-bold">${lbl}</span>`;
      return `<span class="px-1.5 py-0.5 rounded bg-sky-100 text-sky-800 text-[10px] font-semibold">${lbl}</span>`;
    };

    listEl.innerHTML = legs.map((leg) => `
      <div class="flex items-start gap-3 p-3 rounded-xl bg-slate-50 border border-slate-200/80">
        <div class="w-7 h-7 rounded-full flex items-center justify-center text-white text-xs font-extrabold shrink-0" style="background:${leg.leg_number === 1 ? '#141517' : (leg.leg_number === legs.length ? '#FF4D00' : '#26282C')};">
          ${leg.leg_number}
        </div>
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-1.5 text-xs font-bold text-slate-900">
            <span>${leg.from_city}</span> ${levelPill(leg.from_level, leg.from_level_label)}
            <span class="text-slate-400">→</span>
            <span>${leg.to_city}</span> ${levelPill(leg.to_level, leg.to_level_label)}
          </div>
          <div class="text-[11px] text-slate-500 mt-0.5 flex flex-wrap items-center justify-between gap-2">
            <span>${leg.role_label}</span>
            <span class="font-mono font-bold text-slate-700">~${leg.distance_km.toFixed(0)} km</span>
          </div>
        </div>
      </div>
    `).join('');
  }

  function scheduleQuote() {
    if (!destBranchSelect || !destBranchSelect.value) return;
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(requestQuote, 180);
  }

  branchSelect.addEventListener('change', syncOfficeSelection);
  destBranchSelect?.addEventListener('change', syncOfficeSelection);

  [weightEl, piecesEl, paymentEl, pkgTypeEl, declaredEl].forEach((el) => {
    if (!el) return;
    el.addEventListener('input', scheduleQuote);
    el.addEventListener('change', scheduleQuote);
  });

  // Start with NO destination selected (blank map, no default route) and 1 blank package row
  renderPieceRows();
  syncTotalWeightFromPieces(false);
  if (destBranchSelect) destBranchSelect.value = '';
  setMode('dest');
  syncOfficeSelection();
})();
