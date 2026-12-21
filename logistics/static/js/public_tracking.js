(function () {
  const initialData = JSON.parse(document.getElementById('initial-tracking-payload').textContent);
  const urls = window.TRACKING_URLS || {};

  const startLng = Number(initialData.current.lng || -66.879);
  const startLat = Number(initialData.current.lat || 10.488);

  const mapEl = document.getElementById('public-tracking-map');
  const map = (mapEl && window.UrbanMap && window.maplibregl)
    ? UrbanMap.createMap('public-tracking-map', {
        center: [startLng, startLat],
        zoom: 14,
        pitch: 0,
        bearing: 0,
      })
    : null;

  const routeCoords = initialData.route_coords || [];

  function drawTrackingRoute(fit = false) {
    if (!map || routeCoords.length < 2) return;
    UrbanMap.drawRoute(map, 'tracking-route', routeCoords, {
      width: 6,
      fitBounds: fit,
      padding: 65,
    });
  }

  if (map && routeCoords.length >= 2) {
    const originEl = UrbanMap.makePinEl('Origen');
    new maplibregl.Marker({ element: originEl })
      .setLngLat([Number(routeCoords[0][1]), Number(routeCoords[0][0])])
      .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(`<strong>Origen</strong><br>${initialData.origin.address}`))
      .addTo(map);

    const lastPt = routeCoords[routeCoords.length - 1];
    const destEl = UrbanMap.makePinEl('Destino');
    new maplibregl.Marker({ element: destEl })
      .setLngLat([Number(lastPt[1]), Number(lastPt[0])])
      .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(`<strong>Destino</strong><br>${initialData.destination.address}`))
      .addTo(map);

    const relayPoints = initialData.relay_points || [];
    relayPoints.forEach((rp) => {
      if (rp.lat == null || rp.lng == null) return;
      const pillLabel = `Relevo${relayPoints.length > 1 ? ` #${rp.index}` : ''}: ${rp.city || rp.name}`;
      const relayEl = UrbanMap.makeRideryPin(pillLabel, UrbanMap.COLORS.originMint, false);
      new maplibregl.Marker({ element: relayEl })
        .setLngLat([Number(rp.lng), Number(rp.lat)])
        .setPopup(
          new maplibregl.Popup({ offset: 18 }).setHTML(
            `<span style="display:inline-block;padding:1px 6px;border-radius:999px;background:#FFF3ED;color:var(--color-primary, #FF4D00);font-size:10px;font-weight:700;margin-bottom:4px;">PUNTO DE RELEVO #${rp.index || 1}</span><br><strong>${rp.name} (${rp.code})</strong><br>${rp.address || rp.city || ''}`
          )
        )
        .addTo(map);
    });

    drawTrackingRoute(true);
  }

  const vehicleEl = (map && window.UrbanMap) ? UrbanMap.makeVehicleEl(UrbanMap.COLORS.destMagenta) : null;
  let truckMarker = null;

  function ensureTruckMarker(lng, lat) {
    if (!map || !window.maplibregl || !vehicleEl) return;
    if (!truckMarker) {
      truckMarker = new maplibregl.Marker({ element: vehicleEl })
        .setLngLat([lng, lat])
        .setPopup(new maplibregl.Popup({ offset: 22 }).setHTML(`<strong>${initialData.tracking_code}</strong><br>Unidad en ruta`))
        .addTo(map);
    } else {
      truckMarker.setLngLat([lng, lat]);
    }
  }

  // Precompute cumulative distances along routeCoords ([[lat, lng], ...]) for smooth 60fps interpolation
  const cumDist = [0];
  let totalRouteLen = 0;
  for (let i = 1; i < routeCoords.length; i++) {
    const dLat = Number(routeCoords[i][0]) - Number(routeCoords[i - 1][0]);
    const dLng = Number(routeCoords[i][1]) - Number(routeCoords[i - 1][1]);
    totalRouteLen += Math.hypot(dLat, dLng);
    cumDist.push(totalRouteLen);
  }

  function sampleRouteAt(progress) {
    if (routeCoords.length < 2 || totalRouteLen === 0) {
      return { lng: startLng, lat: startLat, bearing: 0 };
    }
    const clamped = Math.max(0, Math.min(1, progress));
    const targetDist = clamped * totalRouteLen;
    let idx = 0;
    while (idx < cumDist.length - 2 && cumDist[idx + 1] < targetDist) {
      idx++;
    }
    const segLen = cumDist[idx + 1] - cumDist[idx] || 1e-9;
    const t = Math.max(0, Math.min(1, (targetDist - cumDist[idx]) / segLen));
    const lat1 = Number(routeCoords[idx][0]);
    const lng1 = Number(routeCoords[idx][1]);
    const lat2 = Number(routeCoords[idx + 1][0]);
    const lng2 = Number(routeCoords[idx + 1][1]);
    const lat = lat1 + (lat2 - lat1) * t;
    const lng = lng1 + (lng2 - lng1) * t;
    const bearing = UrbanMap.computeBearing(lng1, lat1, lng2, lat2);
    return { lng, lat, bearing };
  }

  let isSimulating = false;

  function applyTrackingData(d, skipMarkerMove = false) {
    document.getElementById('trk-status-badge').textContent = d.status_display;
    if (!skipMarkerMove) {
      const progLbl = document.getElementById('trk-progress-label');
      if (progLbl) progLbl.textContent = `${d.progress}%`;
      const progBar = document.getElementById('trk-progress-bar');
      if (progBar) progBar.style.width = `${d.progress}%`;
    }
    const remKmEl = document.getElementById('trk-rem-km');
    if (remKmEl) remKmEl.textContent = `${Number(d.remaining_distance_km || 0).toFixed(2)} km`;
    const remEtaEl = document.getElementById('trk-rem-eta');
    if (remEtaEl) remEtaEl.textContent = d.status === 'delivered' ? 'Entregado' : (d.estimated_days_label || '1 a 2 días hábiles');
    const drvEl = document.getElementById('trk-driver');
    if (drvEl) drvEl.textContent = d.driver_name || 'Por asignar';

    if (!skipMarkerMove && truckMarker && d.current && d.current.lat != null && d.current.lng != null) {
      truckMarker.setLngLat([Number(d.current.lng), Number(d.current.lat)]);
    }

    const eventsEl = document.getElementById('trk-events-list');
    if (eventsEl && Array.isArray(d.events)) {
      const pickIcon = (title) => {
        const t = (title || '').toLowerCase();
        if (t.includes('entreg')) return 'check_circle';
        if (t.includes('tránsito') || t.includes('viaje') || t.includes('camino') || t.includes('ruta')) return 'local_shipping';
        if (t.includes('depósito') || t.includes('llegad') || t.includes('oficina') || t.includes('agencia')) return 'storefront';
        return 'inventory_2';
      };

      eventsEl.innerHTML = d.events.map((ev, idx) => {
        const isLast = idx === d.events.length - 1;
        const nodeBg = isLast ? 'var(--color-primary)' : 'var(--color-secondary)';
        const iconName = pickIcon(ev.title);
        return `
          <div class="grid grid-cols-[125px_28px_1fr] sm:grid-cols-[165px_28px_1fr] gap-3 items-stretch">
            <div class="flex items-center justify-end gap-2 py-2.5 text-right">
              <span class="font-mono text-[11px] text-slate-500 leading-tight">${ev.timestamp || ''}</span>
              <span class="material-symbols-outlined text-[18px] text-slate-500 shrink-0">${iconName}</span>
            </div>
            <div class="relative flex flex-col items-center justify-center">
              ${idx > 0 ? '<div class="w-0.5 flex-1" style="background:var(--color-secondary); opacity:0.25;"></div>' : '<div class="flex-1"></div>'}
              <span class="w-6 h-6 rounded-full flex items-center justify-center text-white shrink-0 shadow-xs z-10" style="background:${nodeBg};">
                <span class="material-symbols-outlined text-[14px] font-bold">check</span>
              </span>
              ${!isLast ? '<div class="w-0.5 flex-1" style="background:var(--color-secondary); opacity:0.25;"></div>' : '<div class="flex-1"></div>'}
            </div>
            <div class="py-2.5 flex flex-col justify-center min-w-0">
              <div class="text-xs font-extrabold uppercase tracking-tight leading-snug" style="color:${isLast ? 'var(--color-primary)' : 'var(--color-secondary)'};">${ev.title}</div>
              ${ev.location_label ? `<div class="text-[11px] text-slate-500 truncate mt-0.5">${ev.location_label}</div>` : ''}
            </div>
          </div>
        `;
      }).join('');
    }
  }

  applyTrackingData(initialData);

  // Native Server-Sent Events (SSE) live stream
  let evtSource = null;
  function connectSSE() {
    if (!urls.sse || typeof EventSource === 'undefined') return;
    evtSource = new EventSource(urls.sse);
    evtSource.addEventListener('shipment_update', (e) => {
      try {
        const data = JSON.parse(e.data);
        applyTrackingData(data, isSimulating);
      } catch (_) {}
    });
    evtSource.onerror = () => {
      evtSource.close();
      setTimeout(connectSSE, 3000);
    };
  }
  connectSSE();

  // 60fps requestAnimationFrame Vehicle Movement Simulator along real OSRM polyline
  let rafId = null;
  let simProgress = 0.0;
  let lastFrameTs = null;
  let lastBackendSyncTs = 0;
  let lastCamEaseTs = 0;
  const SIM_DURATION_MS = 14000;

  const btnSim = document.getElementById('btn-simulate-truck');
  const btnReset = document.getElementById('btn-reset-sim');

  async function pushSimStep(payload, skipMarkerMove = false) {
    try {
      const res = await fetch(urls.simStep, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': UrbanUI.getCsrfToken(),
        },
        body: JSON.stringify(payload),
      });
      const json = await res.json();
      if (json.success && json.data) {
        applyTrackingData(json.data, skipMarkerMove);
      }
    } catch (_) {}
  }

  function stopSim() {
    isSimulating = false;
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    lastFrameTs = null;
    if (btnSim) {
      btnSim.innerHTML = '<span class="material-symbols-outlined text-base">play_arrow</span> Simular recorrido del camión';
    }
  }

  function animateStep(ts) {
    if (!isSimulating) return;
    if (lastFrameTs === null) lastFrameTs = ts;
    const dt = ts - lastFrameTs;
    lastFrameTs = ts;

    simProgress = Math.min(1.0, simProgress + dt / SIM_DURATION_MS);
    const { lng, lat, bearing } = sampleRouteAt(simProgress);

    ensureTruckMarker(lng, lat);
    UrbanMap.setVehicleRotation(vehicleEl, bearing);

    const pct = Math.round(simProgress * 100);
    document.getElementById('trk-progress-label').textContent = `${pct}%`;
    document.getElementById('trk-progress-bar').style.width = `${pct}%`;

    // Smooth camera follow like Ridery/Yummy navigation
    if (ts - lastCamEaseTs > 350) {
      lastCamEaseTs = ts;
      map.easeTo({ center: [lng, lat], duration: 350, essential: true });
    }

    // Sync PostGIS checkpoint & SSE stream every ~1.2s
    if (ts - lastBackendSyncTs >= 1200 || simProgress >= 1.0) {
      lastBackendSyncTs = ts;
      pushSimStep({ action: 'step', progress: simProgress }, simProgress < 1.0);
    }

    if (simProgress >= 1.0) {
      stopSim();
      return;
    }
    rafId = requestAnimationFrame(animateStep);
  }

  btnSim?.addEventListener('click', () => {
    if (isSimulating) {
      stopSim();
      return;
    }
    if (simProgress >= 1.0) simProgress = 0.0;
    isSimulating = true;
    lastFrameTs = null;
    lastBackendSyncTs = 0;
    lastCamEaseTs = 0;
    btnSim.innerHTML = '<span class="material-symbols-outlined text-base">pause</span> Pausar simulación';
    pushSimStep({ action: 'step', progress: Math.max(0.02, simProgress) }, true);
    rafId = requestAnimationFrame(animateStep);
  });

  btnReset?.addEventListener('click', async () => {
    stopSim();
    simProgress = 0.0;
    if (truckMarker) {
      truckMarker.remove();
      truckMarker = null;
    }
    await pushSimStep({ action: 'reset' }, false);
    drawTrackingRoute(true);
  });
})();
