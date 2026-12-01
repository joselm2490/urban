(function () {
  const cfg = window.ROUTE_OPT_CONFIG || {};
  const depot = JSON.parse(document.getElementById('route-depot-data')?.textContent || 'null');
  let stops = JSON.parse(document.getElementById('route-stops-data')?.textContent || '[]');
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
      const m = new maplibregl.Marker({ element: UrbanMap.makePinEl('H', '#0f172a') })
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
      const color = st.completed ? '#2ec99b' : '#df1c67';
      const m = new maplibregl.Marker({ element: UrbanMap.makePinEl(String(st.order), color) })
        .setLngLat([Number(st.lng), Number(st.lat)])
        .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(`<strong>Parada #${st.order} — ${st.tracking_code}</strong><br>${st.recipient}<br>${st.address}`))
        .addTo(map);
      markers.push(m);
      lngLatPairs.push([Number(st.lng), Number(st.lat)]);
    });

    if (lngLatPairs.length) {
      UrbanMap.fitLngLatBounds(map, lngLatPairs, { padding: 55 });
    }
  }

  function renderStopsList() {
    const container = document.getElementById('stops-list-container');
    if (!container) return;
    container.innerHTML = stops.map((st) => `
      <div class="p-4 flex items-start gap-3">
        <div class="w-7 h-7 rounded-full flex items-center justify-center text-xs font-bold text-white flex-shrink-0 ${st.completed ? 'bg-emerald-600' : 'bg-violet-700'}">
          ${st.order}
        </div>
        <div class="flex-1 min-w-0">
          <div class="flex items-center justify-between gap-2">
            <span class="font-bold text-sm text-slate-900">${st.tracking_code}</span>
            <span class="text-xs text-slate-500">${st.leg_km.toFixed(2)} km • ${st.leg_min} min</span>
          </div>
          <div class="text-xs font-medium text-slate-700">${st.recipient}</div>
          <div class="text-xs text-slate-500 truncate">${st.address}</div>
        </div>
      </div>
    `).join('');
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
          routeCoords = data.route_coords;
          document.getElementById('rt-distance').textContent = `${data.total_distance_km.toFixed(2)} km`;
          document.getElementById('rt-duration').textContent = `${data.estimated_duration_min} min`;
          document.getElementById('rt-saved').textContent = `${data.distance_saved_km.toFixed(2)} km`;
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
})();
