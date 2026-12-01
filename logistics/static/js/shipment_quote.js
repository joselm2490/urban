(function () {
  const cfg = window.QUOTE_CONFIG || {};
  const branches = JSON.parse(document.getElementById('quote-branches-data')?.textContent || '[]');

  const originLatEl = document.getElementById('origin_lat');
  const originLngEl = document.getElementById('origin_lng');
  const destLatEl = document.getElementById('dest_lat');
  const destLngEl = document.getElementById('dest_lng');
  const weightEl = document.getElementById('weight_kg_input');
  const lengthEl = document.getElementById('length_cm_input');
  const widthEl = document.getElementById('width_cm_input');
  const heightEl = document.getElementById('height_cm_input');
  const piecesEl = document.getElementById('pieces_count_input');
  const paymentEl = document.getElementById('payment_modality_select');
  const pkgTypeEl = document.getElementById('package_type_select');
  const declaredEl = document.getElementById('declared_value_input');
  const branchSelect = document.getElementById('origin_branch_select');
  const destBranchSelect = document.getElementById('destination_branch_select');
  const originAddrEl = document.getElementById('origin_address');
  const destAddrEl = document.getElementById('destination_address');

  let activeMode = 'dest';
  let officeMarkers = [];
  const modeOriginBtn = document.getElementById('mode-origin-btn');
  const modeDestBtn = document.getElementById('mode-dest-btn');

  function setMode(mode) {
    activeMode = mode;
    if (mode === 'origin') {
      modeOriginBtn.className = 'px-3 py-1.5 rounded-lg text-white font-bold';
      modeOriginBtn.style.background = '#2ec99b';
      modeDestBtn.className = 'px-3 py-1.5 rounded-lg bg-slate-100 text-slate-700';
      modeDestBtn.style.background = '';
    } else {
      modeDestBtn.className = 'px-3 py-1.5 rounded-lg text-white font-bold';
      modeDestBtn.style.background = '#df1c67';
      modeOriginBtn.className = 'px-3 py-1.5 rounded-lg bg-slate-100 text-slate-700';
      modeOriginBtn.style.background = '';
    }
  }
  modeOriginBtn?.addEventListener('click', () => setMode('origin'));
  modeDestBtn?.addEventListener('click', () => setMode('dest'));

  const map = UrbanMap.createMap('quote-map', {
    center: [-66.882, 10.486],
    zoom: 11,
  });

  function getBranchById(id) {
    return branches.find((b) => String(b.id) === String(id)) || null;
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
      let el;
      if (isDest) el = UrbanMap.makePinEl('Destino');
      else if (isOrigin) el = UrbanMap.makePinEl('Origen');
      else el = UrbanMap.makePinEl('A', '#006BB1');

      el.title = `${b.name}`;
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

  function syncOfficeSelection() {
    const oOpt = branchSelect.selectedOptions[0];
    const dOpt = destBranchSelect.selectedOptions[0];
    if (oOpt && oOpt.dataset.lat) {
      originLatEl.value = parseFloat(oOpt.dataset.lat).toFixed(6);
      originLngEl.value = parseFloat(oOpt.dataset.lng).toFixed(6);
      if (oOpt.dataset.address) originAddrEl.value = oOpt.dataset.address;
    }
    if (dOpt && dOpt.dataset.lat) {
      destLatEl.value = parseFloat(dOpt.dataset.lat).toFixed(6);
      destLngEl.value = parseFloat(dOpt.dataset.lng).toFixed(6);
      if (dOpt.dataset.address) destAddrEl.value = dOpt.dataset.address;
    }
    renderOfficeMarkers();
    scheduleQuote();
  }

  async function requestQuote() {
    const badge = document.getElementById('quote-provider-badge');
    badge.textContent = 'Calculando ruta...';
    try {
      const res = await fetch(cfg.quoteUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': UrbanUI.getCsrfToken(),
        },
        body: JSON.stringify({
          origin_lat: parseFloat(originLatEl.value),
          origin_lng: parseFloat(originLngEl.value),
          dest_lat: parseFloat(destLatEl.value),
          dest_lng: parseFloat(destLngEl.value),
          pieces_count: parseInt(piecesEl?.value || '1', 10),
          weight_kg: parseFloat(weightEl.value) || 1.0,
          length_cm: parseFloat(lengthEl?.value || '0'),
          width_cm: parseFloat(widthEl?.value || '0'),
          height_cm: parseFloat(heightEl?.value || '0'),
          service_level: 'standard',
          payment_modality: paymentEl?.value || 'prepaid',
          delivery_modality: 'pickup_office',
          package_type: pkgTypeEl?.value || 'merchandise',
          declared_value: parseFloat(declaredEl?.value || '0'),
        }),
      });
      const payload = await res.json();
      if (!payload.success) {
        badge.textContent = 'Error en cotización';
        return;
      }
      const q = payload.quote;
      const sym = q.currency_symbol || '$';
      const basisTxt = q.billing_basis === 'volumetric' ? 'Volumétrico' : 'Real';
      document.getElementById('q-tariff-name').textContent = `${q.tariff_name} • Real: ${q.weight_kg.toFixed(2)} kg | Vol: ${q.volumetric_weight_kg.toFixed(2)} kg`;
      document.getElementById('q-charge-weight').textContent = `${q.chargeable_weight_kg.toFixed(2)} kg (${basisTxt})`;
      document.getElementById('q-distance').textContent = `${q.distance_km.toFixed(1)} km / ${q.duration_min}m`;
      document.getElementById('q-total').textContent = `${sym}${q.total_price.toFixed(2)}`;
      const bsEl = document.getElementById('q-total-bs');
      if (bsEl) bsEl.textContent = UrbanUI.formatBs(q.total_price_bs);
      document.getElementById('q-breakdown').innerHTML = `
        <span>Flete: <strong>${sym}${q.freight_subtotal.toFixed(2)}</strong> (${UrbanUI.formatBs(q.freight_subtotal_bs)})</span>
        <span>Seguro (${q.insurance_rate_pct}%): <strong>${sym}${q.insurance_fee.toFixed(2)}</strong></span>
        <span>COD: <strong>${sym}${q.cod_fee.toFixed(2)}</strong></span>
        <span class="text-emerald-300">Tasa BCV: <strong>Bs. ${q.exchange_rate_display}/$</strong></span>
      `;
      if (q.nearest_branch) {
        document.getElementById('q-nearest-branch').textContent = `Retiro en Oficina • Tarifa Estándar`;
      }
      badge.textContent = q.provider === 'osrm' ? 'Ruta por carretera' : 'Ruta estimada';

      if (q.coords_latlng && q.coords_latlng.length >= 2) {
        UrbanMap.drawRoute(map, 'quote-route', q.coords_latlng, {
          width: 5,
          fitBounds: true,
          padding: 55,
        });
      }
    } catch (e) {
      badge.textContent = 'Error de conexión';
    }
  }

  function scheduleQuote() {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(requestQuote, 180);
  }

  branchSelect.addEventListener('change', syncOfficeSelection);
  destBranchSelect?.addEventListener('change', syncOfficeSelection);

  [weightEl, lengthEl, widthEl, heightEl, piecesEl, paymentEl, pkgTypeEl, declaredEl].forEach((el) => {
    if (!el) return;
    el.addEventListener('input', scheduleQuote);
    el.addEventListener('change', scheduleQuote);
  });

  // Preselect distinct origin and destination offices on load
  if (destBranchSelect && destBranchSelect.options.length >= 2 && destBranchSelect.value === branchSelect.value) {
    destBranchSelect.selectedIndex = destBranchSelect.options.length - 1;
  }
  setMode('dest');
  syncOfficeSelection();
})();
