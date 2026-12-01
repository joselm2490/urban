(function () {
  const cfg = window.PUB_CALC_CFG || {};
  const allBranches = JSON.parse(document.getElementById('pub-branches-data')?.textContent || '[]');

  const tenantSel = document.getElementById('pub-tenant-select');
  const originBranchSel = document.getElementById('pub-origin-branch');
  const destBranchSel = document.getElementById('pub-dest-branch');
  const destAddressDisplay = document.getElementById('pub-dest-address-display');
  const paymentSel = document.getElementById('pub-payment-modality');
  const packageTypeSel = document.getElementById('pub-package-type');
  const declaredInput = document.getElementById('pub-declared-value');
  const declaredReq = document.getElementById('pub-declared-req');

  const piecesEl = document.getElementById('pub-pieces');
  const weightEl = document.getElementById('pub-weight');
  const lengthEl = document.getElementById('pub-length');
  const widthEl = document.getElementById('pub-width');
  const heightEl = document.getElementById('pub-height');

  const currentScope = 'national';
  let currentTenantBranches = [];
  let officeMarkers = [];

  // Clean 2D Light Map with +/- zoom and GPS Locate button
  const map = UrbanMap.createMap('pub-calc-map', {
    center: [-66.879, 10.488],
    zoom: 7,
  });

  function getBranchById(id) {
    return currentTenantBranches.find((b) => String(b.id) === String(id)) || null;
  }

  function formatBranchAddress(b) {
    if (!b) return '';
    const parts = [b.name, b.address, b.city, b.state].filter(Boolean);
    return parts.join(', ');
  }

  function clearOfficeMarkers() {
    officeMarkers.forEach((m) => m.remove());
    officeMarkers = [];
  }

  /**
   * Render ALL active offices of the selected company on the map.
   * Only these offices can be selected (Origin = mint pin, Destino = magenta pin, others = clickable blue pins).
   */
  function renderOfficeMarkers() {
    clearOfficeMarkers();
    const originId = String(originBranchSel.value);
    const destId = String(destBranchSel.value);

    currentTenantBranches.forEach((b) => {
      if (b.lat == null || b.lng == null) return;
      const isOrigin = String(b.id) === originId;
      const isDest = String(b.id) === destId;

      let el;
      if (isDest) {
        el = UrbanMap.makePinEl('Destino');
      } else if (isOrigin) {
        el = UrbanMap.makePinEl('Origen');
      } else {
        el = UrbanMap.makePinEl('A', '#006BB1');
      }
      el.title = `${b.city} — ${b.name} (${b.code})`;
      el.style.cursor = 'pointer';

      el.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (String(b.id) === String(originBranchSel.value)) {
          UrbanMap.showMapToast(map.getContainer(), 'Elige una oficina de destino distinta al origen');
          return;
        }
        destBranchSel.value = String(b.id);
        UrbanMap.showMapToast(map.getContainer(), `Destino: ${b.city} — ${b.name}`);
        syncSelection({ fitBounds: true });
      });

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([Number(b.lng), Number(b.lat)])
        .addTo(map);
      officeMarkers.push(marker);
    });
  }

  /**
   * Sync selects <-> map office pins <-> Destination address display <-> route & tariff.
   */
  function syncSelection(opts = {}) {
    const destBranch = getBranchById(destBranchSel.value);
    if (destAddressDisplay && destBranch) {
      destAddressDisplay.textContent = formatBranchAddress(destBranch);
    }
    renderOfficeMarkers();
    calculateQuote({ fitBounds: opts.fitBounds !== false });
  }

  function populateBranches() {
    const tid = parseInt(tenantSel.value, 10);
    currentTenantBranches = allBranches.filter((b) => b.tenant_id === tid);
    originBranchSel.innerHTML = currentTenantBranches
      .map((b) => `<option value="${b.id}">${b.city} — ${b.name}</option>`)
      .join('');
    destBranchSel.innerHTML = currentTenantBranches
      .map((b) => `<option value="${b.id}">${b.city} — ${b.name}</option>`)
      .join('');

    if (cfg.preselectedOriginBranch && currentTenantBranches.some((b) => String(b.id) === String(cfg.preselectedOriginBranch))) {
      originBranchSel.value = cfg.preselectedOriginBranch;
    }
    if (currentTenantBranches.length >= 2) {
      const otherIdx = currentTenantBranches.findIndex((b) => String(b.id) !== String(originBranchSel.value));
      if (otherIdx >= 0) destBranchSel.selectedIndex = otherIdx;
    }
    syncSelection({ fitBounds: true });
  }

  // Exact live weight preview (L*W*H/5000 + ft3 ceil*2/2)
  function updateLocalWeightPreview() {
    const pieces = Math.max(1, parseInt(piecesEl.value || '1', 10));
    const realW = Math.max(0.1, parseFloat(weightEl.value || '0.1'));
    const l = Math.max(0, parseFloat(lengthEl.value || '0'));
    const w = Math.max(0, parseFloat(widthEl.value || '0'));
    const h = Math.max(0, parseFloat(heightEl.value || '0'));

    let volW = 0;
    let billCuft = 0;
    if (l > 0 && w > 0 && h > 0) {
      volW = ((l * w * h) / 5000) * pieces;
      const ft3 = (((l * 0.39370) * (w * 0.39370) * (h * 0.39370)) / 1728) * pieces;
      billCuft = Math.ceil(ft3 * 2) / 2;
    }
    const chargeable = Math.max(realW, volW);
    document.getElementById('res-vol-weight').textContent = `${volW.toFixed(2)} kg`;
    document.getElementById('res-charge-weight').textContent = `${chargeable.toFixed(2)} kg`;
    document.getElementById('res-weight-basis').textContent = volW > realW ? 'Aplica Peso Volumétrico' : 'Aplica Peso Real';
    document.getElementById('res-cuft').textContent = `${billCuft.toFixed(2)} ft³`;
  }

  let debounce = null;
  function scheduleQuote(opts = {}) {
    updateLocalWeightPreview();
    clearTimeout(debounce);
    debounce = setTimeout(() => calculateQuote(opts), 180);
  }

  async function calculateQuote(opts = {}) {
    updateLocalWeightPreview();
    const errBox = document.getElementById('res-error-box');
    const routeBadge = document.getElementById('pub-route-badge');
    errBox.classList.add('hidden');

    const o = getBranchById(originBranchSel.value);
    const d = getBranchById(destBranchSel.value);
    if (!o || !d) return;
    if (String(o.id) === String(d.id)) {
      errBox.textContent = 'La oficina de origen y la oficina de destino deben ser diferentes.';
      errBox.classList.remove('hidden');
      return;
    }

    if (routeBadge) routeBadge.textContent = 'Calculando ruta...';
    try {
      const res = await fetch(cfg.quoteUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': UrbanUI.getCsrfToken(),
        },
        body: JSON.stringify({
          tenant_id: parseInt(tenantSel.value, 10),
          shipping_scope: currentScope,
          origin_lat: o.lat,
          origin_lng: o.lng,
          dest_lat: d.lat,
          dest_lng: d.lng,
          pieces_count: parseInt(piecesEl.value || '1', 10),
          weight_kg: parseFloat(weightEl.value || '1'),
          length_cm: parseFloat(lengthEl.value || '0'),
          width_cm: parseFloat(widthEl.value || '0'),
          height_cm: parseFloat(heightEl.value || '0'),
          package_type: packageTypeSel.value,
          declared_value: parseFloat(declaredInput.value || '0'),
          payment_modality: paymentSel.value,
          delivery_modality: 'pickup_office',
          service_level: 'standard',
        }),
      });
      const payload = await res.json();
      if (!payload.success) {
        errBox.textContent = payload.error || 'No se pudo cotizar el envío.';
        errBox.classList.remove('hidden');
        if (routeBadge) routeBadge.textContent = 'Error';
        return;
      }
      const q = payload.quote;
      const sym = q.currency_symbol || '$';
      document.getElementById('res-tariff-label').textContent = `URBAN • ${q.tariff_name}`;
      document.getElementById('res-total-price').textContent = `${sym}${q.total_price.toFixed(2)}`;
      document.getElementById('res-total-price-bs').textContent = UrbanUI.formatBs(q.total_price_bs);
      document.getElementById('res-rate-info').textContent = `Tasa BCV (${q.exchange_rate_date}): Bs. ${q.exchange_rate_display} / $`;
      document.getElementById('res-dist-eta').textContent = `${q.distance_km.toFixed(1)} km • ${q.duration_min} min`;
      document.getElementById('res-freight').innerHTML = `${sym}${q.freight_subtotal.toFixed(2)}<span class="block text-[10px] text-sky-200">${UrbanUI.formatBs(q.freight_subtotal_bs)}</span>`;
      document.getElementById('res-insurance').innerHTML = `${sym}${q.insurance_fee.toFixed(2)} (${q.insurance_rate_pct}%)<span class="block text-[10px] text-emerald-200">${UrbanUI.formatBs(q.insurance_fee_bs)}</span>`;
      document.getElementById('res-extras').innerHTML = `${sym}${q.cod_fee.toFixed(2)}<span class="block text-[10px] text-amber-200">${UrbanUI.formatBs(q.cod_fee_bs)}</span>`;
      if (routeBadge) routeBadge.textContent = q.provider === 'osrm' ? 'Ruta por Carretera' : 'Ruta Estimada';
      if (q.nearest_branch) {
        document.getElementById('res-nearest-office').textContent =
          `Oficina de origen: ${o.city} — ${o.name} → Destino: ${d.city} — ${d.name}`;
      }

      if (q.coords_latlng && q.coords_latlng.length >= 2) {
        UrbanMap.drawRoute(map, 'pub-calc-route', q.coords_latlng, {
          width: 5,
          fitBounds: opts.fitBounds !== false,
          padding: 55,
        });
      }
    } catch (e) {
      errBox.textContent = 'Error de comunicación al calcular tarifa.';
      errBox.classList.remove('hidden');
      if (routeBadge) routeBadge.textContent = 'Sin conexión';
    }
  }

  tenantSel.addEventListener('change', populateBranches);
  originBranchSel.addEventListener('change', () => syncSelection({ fitBounds: true }));
  destBranchSel.addEventListener('change', () => syncSelection({ fitBounds: true }));
  packageTypeSel.addEventListener('change', () => {
    declaredReq.classList.toggle('hidden', packageTypeSel.value !== 'merchandise');
    scheduleQuote({ fitBounds: false });
  });
  [paymentSel, declaredInput, piecesEl, weightEl, lengthEl, widthEl, heightEl].forEach((el) => {
    el.addEventListener('input', () => scheduleQuote({ fitBounds: false }));
    el.addEventListener('change', () => scheduleQuote({ fitBounds: false }));
  });
  document.getElementById('btn-calc-quote').addEventListener('click', () => calculateQuote({ fitBounds: true }));

  populateBranches();
})();
