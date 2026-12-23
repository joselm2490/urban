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
    const parts = [];
    [b.name, b.address, b.city, b.state].filter(Boolean).forEach((p) => {
      const clean = String(p).trim();
      if (!clean) return;
      const joined = parts.join(', ').toLowerCase();
      if (!joined.includes(clean.toLowerCase())) parts.push(clean);
    });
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

    // Render other offices first (zIndex 1), then Origen (zIndex 20) and Destino (zIndex 25) on top
    const ordered = [...currentTenantBranches].sort((a, b) => {
      const rank = (x) => (String(x.id) === destId ? 2 : String(x.id) === originId ? 1 : 0);
      return rank(a) - rank(b);
    });

    ordered.forEach((b) => {
      if (b.lat == null || b.lng == null) return;
      const isOrigin = String(b.id) === originId;
      const isDest = String(b.id) === destId;

      let el;
      if (isDest) {
        el = UrbanMap.makePinEl('Destino');
        el.style.zIndex = '25';
      } else if (isOrigin) {
        el = UrbanMap.makePinEl('Origen');
        el.style.zIndex = '20';
      } else {
        el = UrbanMap.makeBadgePin('', UrbanMap.COLORS.secondary, false, 12);
        el.style.zIndex = '1';
      }
      el.title = `${b.city} — ${b.name} (${b.code})`;
      el.style.cursor = 'pointer';

      el.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (!originBranchSel.value) {
          originBranchSel.value = String(b.id);
          UrbanMap.showMapToast(map.getContainer(), `Origen: ${b.city} — ${b.name}`);
          syncSelection({ fitBounds: false });
          return;
        }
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

  let routePreviewSeq = 0;

  function clearRoutePreview() {
    const src = map.getSource && map.getSource('urban-route-pub-calc-route');
    if (src) {
      src.setData({ type: 'FeatureCollection', features: [] });
    }
    const routeBadge = document.getElementById('pub-route-badge');
    if (routeBadge) routeBadge.textContent = 'Seleccione ruta';
  }

  async function previewRouteOnMap(o, d, fitBounds = true) {
    const routeBadge = document.getElementById('pub-route-badge');
    if (!o || !d || String(o.id) === String(d.id) || o.lat == null || o.lng == null || d.lat == null || d.lng == null) {
      clearRoutePreview();
      return;
    }

    const seq = ++routePreviewSeq;
    clearRoutePreview();
    if (routeBadge) routeBadge.textContent = 'Trazando ruta...';
    if (fitBounds && UrbanMap.fitLngLatBounds) {
      UrbanMap.fitLngLatBounds(
        map,
        [
          [Number(o.lng), Number(o.lat)],
          [Number(d.lng), Number(d.lat)],
        ],
        { padding: 55 }
      );
    }

    try {
      const url = `https://router.project-osrm.org/route/v1/driving/${Number(o.lng)},${Number(o.lat)};${Number(d.lng)},${Number(d.lat)}?overview=full&geometries=geojson`;
      const res = await fetch(url);
      if (seq !== routePreviewSeq) return;
      if (!res.ok) throw new Error('osrm');
      const data = await res.json();
      const geom = data && data.routes && data.routes[0] && data.routes[0].geometry && data.routes[0].geometry.coordinates;
      if (Array.isArray(geom) && geom.length >= 2) {
        const roadLatLng = geom.map((pt) => [Number(pt[1]), Number(pt[0])]);
        UrbanMap.drawRoute(map, 'pub-calc-route', roadLatLng, {
          width: 5,
          fitBounds,
          padding: 55,
        });
        if (routeBadge) routeBadge.textContent = 'Ruta por Carretera';
        return;
      }
      if (routeBadge) routeBadge.textContent = 'Ruta no disponible';
    } catch (_) {
      if (seq === routePreviewSeq && routeBadge) {
        routeBadge.textContent = 'Sin conexión';
      }
    }
  }

  /**
   * Sync selects <-> map office pins <-> Destination address display <-> route & tariff.
   */
  function syncSelection(opts = {}) {
    const originBranch = getBranchById(originBranchSel.value);
    const destBranch = getBranchById(destBranchSel.value);
    const originPill = document.getElementById('pub-origin-pill');
    const destPill = document.getElementById('pub-dest-pill');
    const errBox = document.getElementById('res-error-box');
    const routeBadge = document.getElementById('pub-route-badge');
    const isSameBranch = Boolean(originBranch && destBranch && String(originBranch.id) === String(destBranch.id));

    if (originPill) originPill.textContent = originBranch ? `Origen: ${originBranch.city}` : 'Origen';
    if (destPill) destPill.textContent = destBranch ? `Destino: ${destBranch.city}` : 'Destino';

    if (destAddressDisplay) {
      if (isSameBranch) {
        destAddressDisplay.textContent = 'La oficina de origen y la oficina de destino no pueden ser la misma. Selecciona un destino diferente.';
        destAddressDisplay.classList.add('text-rose-600', 'font-bold');
      } else {
        destAddressDisplay.textContent = destBranch ? formatBranchAddress(destBranch) : '—';
        destAddressDisplay.classList.remove('text-rose-600', 'font-bold');
      }
    }

    if (errBox) {
      if (isSameBranch) {
        errBox.textContent = 'La oficina de origen y la oficina de destino deben ser diferentes.';
        errBox.classList.remove('hidden');
      } else {
        errBox.classList.add('hidden');
      }
    }

    renderOfficeMarkers();
    previewRouteOnMap(originBranch, destBranch, opts.fitBounds !== false);
    if (isSameBranch && routeBadge) {
      routeBadge.textContent = 'Origen y destino iguales';
    }
    if (opts.autoQuote !== false && originBranch && destBranch && !isSameBranch) {
      calculateQuote({ fitBounds: opts.fitBounds !== false, explicit: false });
    }
  }

  function populateBranches() {
    const tid = parseInt(tenantSel.value, 10);
    currentTenantBranches = allBranches.filter((b) => b.tenant_id === tid);
    const branchOptions = currentTenantBranches
      .map((b) => `<option value="${b.id}">${b.city} — ${b.name}</option>`)
      .join('');
    originBranchSel.innerHTML = `<option value="">Seleccione oficina de origen...</option>${branchOptions}`;
    destBranchSel.innerHTML = `<option value="">Seleccione oficina de destino...</option>${branchOptions}`;

    if (cfg.preselectedOriginBranch && currentTenantBranches.some((b) => String(b.id) === String(cfg.preselectedOriginBranch))) {
      originBranchSel.value = cfg.preselectedOriginBranch;
    }
    syncSelection({ fitBounds: false, autoQuote: false });
  }

  // Weight-only preview (strictly real kg)
  function updateLocalWeightPreview() {
    const chargeEl = document.getElementById('res-charge-weight');
    const rawW = parseFloat(weightEl.value || '');
    if (chargeEl) {
      chargeEl.textContent = (!isNaN(rawW) && rawW > 0) ? `${rawW.toFixed(2)} kg` : '—';
    }
  }

  let debounce = null;
  function scheduleQuote(opts = {}) {
    updateLocalWeightPreview();
    clearTimeout(debounce);
    debounce = setTimeout(() => calculateQuote({ ...opts, explicit: false }), 180);
  }

  async function calculateQuote(opts = {}) {
    updateLocalWeightPreview();
    const errBox = document.getElementById('res-error-box');
    const routeBadge = document.getElementById('pub-route-badge');
    errBox.classList.add('hidden');

    const o = getBranchById(originBranchSel.value);
    const d = getBranchById(destBranchSel.value);
    if (!o || !d) {
      if (opts.explicit) {
        errBox.textContent = 'Selecciona la oficina de origen y la oficina de destino.';
        errBox.classList.remove('hidden');
      }
      return;
    }
    if (String(o.id) === String(d.id)) {
      errBox.textContent = 'La oficina de origen y la oficina de destino deben ser diferentes.';
      errBox.classList.remove('hidden');
      return;
    }

    const weightVal = parseFloat(weightEl.value || '');
    if (isNaN(weightVal) || weightVal <= 0) {
      if (opts.explicit || weightEl.value.trim() !== '') {
        errBox.textContent = 'Ingresa el peso del envío en kilogramos (mayor a 0).';
        errBox.classList.remove('hidden');
      }
      return;
    }

    const declaredRaw = declaredInput.value.trim();
    const declaredVal = parseFloat(declaredRaw || '0');
    if (packageTypeSel.value === 'merchandise') {
      if (declaredRaw !== '' && (isNaN(declaredVal) || declaredVal < 10 || declaredVal > 5000)) {
        errBox.textContent = declaredVal > 5000
          ? 'El valor declarado máximo permitido es $5.000.'
          : 'El valor declarado mínimo para mercancía es $10.';
        errBox.classList.remove('hidden');
        declaredInput.classList.add('!border-rose-500');
        return;
      }
      declaredInput.classList.remove('!border-rose-500');
      if (declaredRaw === '' || isNaN(declaredVal) || declaredVal < 10) {
        if (opts.explicit) {
          errBox.textContent = 'Ingresa el valor declarado de la mercancía (mínimo $10).';
          errBox.classList.remove('hidden');
        }
        return;
      }
    } else {
      declaredInput.classList.remove('!border-rose-500');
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
          origin_branch_id: o.id,
          dest_branch_id: d.id,
          origin_lat: o.lat,
          origin_lng: o.lng,
          dest_lat: d.lat,
          dest_lng: d.lng,
          pieces_count: parseInt(piecesEl.value || '1', 10),
          weight_kg: parseFloat(weightEl.value || '1'),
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
      const zoneEl = document.getElementById('res-zone-badge');
      if (zoneEl) zoneEl.textContent = q.zone_label || `Zona ${q.zone}`;
      const bracketEl = document.getElementById('res-weight-bracket');
      if (bracketEl && q.weight_bracket_label) bracketEl.textContent = q.weight_bracket_label;
      const chargeEl = document.getElementById('res-charge-weight');
      if (chargeEl) chargeEl.textContent = `${q.weight_kg.toFixed(2)} kg`;

      document.getElementById('res-tariff-label').textContent = `URBAN • ${q.zone_label} • ${q.weight_bracket_label}`;
      const destLink = document.getElementById('res-dest-office-link');
      if (destLink) destLink.textContent = `${d.name} (${d.city})`;
      document.getElementById('res-total-price').textContent = `${sym}${q.total_price.toFixed(2)}`;
      document.getElementById('res-total-price-bs').textContent = UrbanUI.formatBs(q.total_price_bs);
      document.getElementById('res-rate-info').textContent = `Tasa BCV (${q.exchange_rate_date}): Bs. ${q.exchange_rate_display} / USD$`;
      document.getElementById('res-dist-eta').textContent = `${q.distance_km.toFixed(1)} km • ${q.duration_min} min`;

      const codTag = document.getElementById('res-cod-tag');
      if (codTag) codTag.textContent = q.cod_fee > 0 ? `(Tarifa COD • +${sym}${q.cod_fee.toFixed(2)})` : '(Contado)';
      document.getElementById('res-freight-bs').textContent = UrbanUI.formatBs(q.freight_total_bs);
      document.getElementById('res-freight-usd').textContent = `(${sym}${q.freight_total.toFixed(2)})`;

      const insPct = document.getElementById('res-ins-pct');
      if (insPct) insPct.textContent = q.insurance_fee > 0 ? `(${q.insurance_rate_pct}%)` : '';
      document.getElementById('res-insurance-bs').textContent = UrbanUI.formatBs(q.insurance_fee_bs);
      document.getElementById('res-insurance-usd').textContent = `(${sym}${q.insurance_fee.toFixed(2)})`;

      document.getElementById('res-subtotal-bs').textContent = UrbanUI.formatBs(q.subtotal_bs);
      document.getElementById('res-subtotal-usd').textContent = `(${sym}${q.subtotal.toFixed(2)})`;

      document.getElementById('res-iva-bs').textContent = UrbanUI.formatBs(q.iva_fee_bs);
      document.getElementById('res-iva-usd').textContent = `(${sym}${q.iva_fee.toFixed(2)})`;

      const fpoNote = document.getElementById('res-fpo-note');
      if (fpoNote) fpoNote.textContent = q.fpo_applicable ? '(8% < 30 kg)' : '(Exento ≥ 30 kg)';
      document.getElementById('res-postal-bs').textContent = UrbanUI.formatBs(q.postal_stamp_fee_bs);
      document.getElementById('res-postal-usd').textContent = `(${sym}${q.postal_stamp_fee.toFixed(2)})`;

      if (routeBadge) routeBadge.textContent = q.provider === 'osrm' ? 'Ruta por Carretera' : 'Ruta Estimada';
      document.getElementById('res-nearest-office').textContent = `${o.city} → ${d.city}`;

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
  [paymentSel, declaredInput, piecesEl, weightEl].forEach((el) => {
    el.addEventListener('input', () => scheduleQuote({ fitBounds: false }));
    el.addEventListener('change', () => scheduleQuote({ fitBounds: false }));
  });
  document.getElementById('btn-calc-quote').addEventListener('click', () => calculateQuote({ fitBounds: true, explicit: true }));

  populateBranches();
})();
