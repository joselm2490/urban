(function () {
  const cfg = window.ROUTE_OPT_CONFIG || {};
  const depot = JSON.parse(document.getElementById('route-depot-data')?.textContent || 'null');
  let stops = JSON.parse(document.getElementById('route-stops-data')?.textContent || '[]');
  let relayPoints = JSON.parse(document.getElementById('route-relays-data')?.textContent || '[]');
  let routeCoords = JSON.parse(document.getElementById('route-coords-data')?.textContent || '[]');

  const centerLngLat = depot
    ? [Number(depot.lng), Number(depot.lat)]
    : (stops.length ? [Number(stops[0].lng), Number(stops[0].lat)] : [-66.879, 10.488]);

  const map = UrbanMap.createMap('route-tsp-map', {
    defaultTheme: 'light',
    center: centerLngLat,
    zoom: 12.5,
    pitch: 0,
    bearing: 0,
  });

  let markers = [];

  function clearMarkers() {
    markers.forEach((m) => m.remove());
    markers = [];
  }

  function renderMap() {
    clearMarkers();
    const lngLatPairs = [];

    if (depot && depot.lat != null && depot.lng != null) {
      const originColor = (UrbanMap.COLORS && UrbanMap.COLORS.originMint) || '#141517';
      const m = new maplibregl.Marker({ element: UrbanMap.makeRideryPin('Origen', originColor, false) })
        .setLngLat([Number(depot.lng), Number(depot.lat)])
        .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(`<strong>Centro de Salida</strong><br>${depot.name}`))
        .addTo(map);
      markers.push(m);
      lngLatPairs.push([Number(depot.lng), Number(depot.lat)]);
    }

    if (routeCoords.length >= 2) {
      UrbanMap.drawRoute(map, 'tsp-route', routeCoords, {
        width: 5,
        fitBounds: false,
      });
      routeCoords.forEach((c) => lngLatPairs.push([Number(c[1]), Number(c[0])]));
    }

    stops.forEach((st) => {
      if (st.lat == null || st.lng == null) return;
      const isRelay = Boolean(st.is_relay);
      const color = st.completed ? UrbanMap.COLORS.originMint : (isRelay ? UrbanMap.COLORS.originMint : UrbanMap.COLORS.destMagenta);
      const pinLabel = isRelay ? `Relevo #${st.order}` : `Destino #${st.order}`;
      const popupHeader = isRelay
        ? `<span style="display:inline-block;padding:1px 6px;border-radius:999px;background:#FFF3ED;color:var(--color-primary, #FF4D00);font-size:10px;font-weight:700;margin-bottom:4px;">PUNTO DE RELEVO</span><br><strong>Relevo #${st.order} — ${st.tracking_code}</strong>`
        : `<strong>Parada #${st.order} — ${st.tracking_code}</strong>`;
      const m = new maplibregl.Marker({ element: UrbanMap.makeRideryPin(pinLabel, color, !st.completed && !isRelay) })
        .setLngLat([Number(st.lng), Number(st.lat)])
        .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(`${popupHeader}<br>${st.recipient}<br>${st.address}`))
        .addTo(map);
      markers.push(m);
      lngLatPairs.push([Number(st.lng), Number(st.lat)]);
    });

    // Always mark any additional planned relay hubs along the corridor that are not already a current stop
    relayPoints.forEach((rp) => {
      if (rp.is_current_stop || rp.lat == null || rp.lng == null) return;
      const pillLabel = `Relevo: ${rp.city || rp.name}`;
      const m = new maplibregl.Marker({ element: UrbanMap.makeRideryPin(pillLabel, UrbanMap.COLORS.originMint, false) })
        .setLngLat([Number(rp.lng), Number(rp.lat)])
        .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(
          `<span style="display:inline-block;padding:1px 6px;border-radius:999px;background:#FFF3ED;color:var(--color-primary, #FF4D00);font-size:10px;font-weight:700;margin-bottom:4px;">PUNTO DE RELEVO PLANIFICADO</span><br><strong>${rp.name} (${rp.code})</strong><br>${rp.address || rp.city || ''}<br><small>Guías: ${(rp.tracking_codes || []).join(', ')}</small>`
        ))
        .addTo(map);
      markers.push(m);
      lngLatPairs.push([Number(rp.lng), Number(rp.lat)]);
    });

    if (lngLatPairs.length) {
      UrbanMap.fitLngLatBounds(map, lngLatPairs, { padding: 55 });
    }
  }

  function renderStopsList() {
    const container = document.getElementById('stops-list-container');
    if (!container) return;
    container.innerHTML = stops.map((st) => {
      const isRelay = Boolean(st.is_relay);
      const circleClass = st.completed ? 'bg-emerald-600' : (isRelay ? 'bg-violet-600' : 'bg-slate-900');
      const pinText = isRelay ? `R${st.order}` : String(st.order);
      const relayBadge = isRelay
        ? '<span class="inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full text-[10px] font-bold bg-violet-100 text-violet-800 border border-violet-200"><span class="material-symbols-outlined text-[12px]">hub</span>Relevo</span>'
        : '';
      return `
      <div class="p-4 flex items-start gap-3">
        <div class="w-7 h-7 rounded-full flex items-center justify-center text-xs font-bold text-white flex-shrink-0 ${circleClass}">
          ${pinText}
        </div>
        <div class="flex-1 min-w-0">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5 min-w-0">
              <span class="font-bold text-sm text-slate-900">${st.tracking_code}</span>
              ${relayBadge}
            </div>
            <span class="text-xs text-slate-500 shrink-0">${st.leg_km.toFixed(2)} km • ${st.leg_min} min</span>
          </div>
          <div class="text-xs font-medium text-slate-700">${st.recipient}</div>
          <div class="text-xs text-slate-500">${st.address}</div>
        </div>
      </div>
    `;
    }).join('');
  }

  renderMap();

  const btnOpt = document.getElementById('btn-optimize-tsp');
  if (btnOpt) {
    btnOpt.addEventListener('click', async () => {
      btnOpt.disabled = true;
      btnOpt.textContent = 'Optimizando con OSRM TSP...';
      try {
        const res = await fetch(cfg.optimizeUrl, {
          method: 'POST',
          headers: { 'X-CSRFToken': UrbanUI.getCsrfToken() },
        });
        const data = await res.json();
        if (data.success) {
          stops = data.stops;
          relayPoints = data.relay_points || relayPoints;
          routeCoords = data.route_coords;
          document.getElementById('rt-distance').textContent = `${data.total_distance_km.toFixed(2)} km`;
          document.getElementById('rt-duration').textContent = `${data.estimated_duration_min} min`;
          const savedEl = document.getElementById('rt-saved');
          if (savedEl) savedEl.textContent = `${data.distance_saved_km.toFixed(2)} km`;
          document.getElementById('rt-provider-badge').textContent =
            data.provider === 'osrm' ? 'Optimizada con OSRM Trip (TSP)' : 'Optimizada TSP Local (2-opt)';
          renderMap();
          renderStopsList();
          showResultModal('Ruta Optimizada (TSP)', `Paradas reordenadas de forma óptima. Distancia total: ${data.total_distance_km.toFixed(2)} km (Ahorro estimado: ${data.distance_saved_km.toFixed(2)} km).`, true);
        } else {
          showResultModal('Error', data.error || 'No se pudo optimizar la ruta.', false);
        }
      } finally {
        btnOpt.disabled = false;
        btnOpt.innerHTML = '<span class="material-symbols-outlined text-lg">auto_fix_high</span> Optimizar Mejor Ruta (TSP)';
      }
    });
  }

  const btnStart = document.getElementById('btn-start-route');
  if (btnStart) {
    btnStart.addEventListener('click', async () => {
      const res = await fetch(cfg.startUrl, {
        method: 'POST',
        headers: { 'X-CSRFToken': UrbanUI.getCsrfToken() },
      });
      const data = await res.json();
      showResultModal(data.success ? 'Ruta Despachada' : 'Error', data.message || data.error, data.success, () => {
        if (data.success) window.location.reload();
      });
    });
  }

  const btnCancel = document.getElementById('btn-cancel-route');
  const cancelModal = document.getElementById('cancel-route-modal');
  const btnCancelDismiss = document.getElementById('btn-cancel-route-dismiss');
  const btnCancelConfirm = document.getElementById('btn-cancel-route-confirm');
  if (btnCancel && cancelModal) {
    btnCancel.addEventListener('click', () => {
      cancelModal.classList.remove('hidden');
      cancelModal.classList.add('flex');
    });
    if (btnCancelDismiss) {
      btnCancelDismiss.addEventListener('click', () => {
        cancelModal.classList.add('hidden');
        cancelModal.classList.remove('flex');
      });
    }
    if (btnCancelConfirm) {
      btnCancelConfirm.addEventListener('click', async () => {
        btnCancelConfirm.disabled = true;
        btnCancelConfirm.textContent = 'Cancelando...';
        try {
          const res = await fetch(cfg.cancelUrl, {
            method: 'POST',
            headers: {
              'X-CSRFToken': UrbanUI.getCsrfToken(),
              'X-Requested-With': 'XMLHttpRequest',
            },
          });
          const data = await res.json();
          cancelModal.classList.add('hidden');
          cancelModal.classList.remove('flex');
          showResultModal(data.success ? 'Ruta Cancelada' : 'Error', data.message || data.error, data.success, () => {
            if (data.success) window.location.reload();
          });
        } finally {
          btnCancelConfirm.disabled = false;
          btnCancelConfirm.textContent = 'Confirmar Cancelación';
        }
      });
    }
  }
})();
