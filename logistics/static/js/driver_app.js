(function () {
  // 1. Render compact 3D driver route map (MapLibre GL JS + OpenFreeMap)
  const mapEl = document.getElementById('driver-route-map');
  if (mapEl) {
    const stops = JSON.parse(document.getElementById('driver-stops-data')?.textContent || '[]');
    const meta = JSON.parse(document.getElementById('driver-map-meta')?.textContent || '{}');
    const coords = JSON.parse(document.getElementById('driver-route-coords')?.textContent || '[]');
    const center = (meta.origin && meta.origin.lng != null)
      ? [Number(meta.origin.lng), Number(meta.origin.lat)]
      : (stops.length ? [Number(stops[0].lng), Number(stops[0].lat)] : [-66.879, 10.488]);
    const map = UrbanMap.createMap(mapEl, {
      center,
      zoom: 13.5,
      pitch: 0,
      bearing: 0,
    });
    const lngLatPairs = [];
    if (coords.length >= 2) {
      UrbanMap.drawRoute(map, 'driver-route', coords, {
        width: 5,
        fitBounds: false,
      });
      coords.forEach((c) => lngLatPairs.push([Number(c[1]), Number(c[0])]));
    }
    if (meta.origin && meta.origin.lat != null && meta.origin.lng != null) {
      const originColor = (UrbanMap.COLORS && UrbanMap.COLORS.originMint) || '#141517';
      const originEl = UrbanMap.makeRideryPin(`Origen: ${meta.origin.city}`, originColor, false);
      new maplibregl.Marker({ element: originEl })
        .setLngLat([Number(meta.origin.lng), Number(meta.origin.lat)])
        .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(`<strong>Origen</strong><br>${meta.origin.name} (${meta.origin.code})`))
        .addTo(map);
      lngLatPairs.push([Number(meta.origin.lng), Number(meta.origin.lat)]);
    }
    stops.forEach((st) => {
      if (st.lat == null || st.lng == null) return;
      const destColor = (UrbanMap.COLORS && UrbanMap.COLORS.destMagenta) || '#FF4D00';
      const mintColor = (UrbanMap.COLORS && UrbanMap.COLORS.originMint) || '#141517';
      const pinEl = st.is_relay_stop
        ? UrbanMap.makeRideryPin(`Relevo: ${st.recipient}`, UrbanMap.COLORS.secondary, false)
        : UrbanMap.makeRideryPin(`Destino #${st.order}`, st.completed ? mintColor : destColor, !st.completed);
      new maplibregl.Marker({ element: pinEl })
        .setLngLat([Number(st.lng), Number(st.lat)])
        .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(
          st.is_relay_stop
            ? `<strong>Relevo (Fin de tu tramo)</strong><br>${st.recipient}<br><span style="font-size:11px;color:#64748b;">Guía ${st.tracking_code}</span>`
            : `<strong>#${st.order} ${st.tracking_code}</strong><br>${st.recipient}`
        ))
        .addTo(map);
      lngLatPairs.push([Number(st.lng), Number(st.lat)]);
    });
    (meta.final_destinations || []).forEach((dest) => {
      if (dest.lat == null || dest.lng == null) return;
      const destColor = (UrbanMap.COLORS && UrbanMap.COLORS.destMagenta) || '#FF4D00';
      const destEl = UrbanMap.makeRideryPin(`Destino: ${dest.city}`, destColor, true);
      new maplibregl.Marker({ element: destEl })
        .setLngLat([Number(dest.lng), Number(dest.lat)])
        .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(
          `<strong>Destino Final (No incluido en tu tramo)</strong><br>${dest.name} (${dest.code})`
        ))
        .addTo(map);
      lngLatPairs.push([Number(dest.lng), Number(dest.lat)]);
    });
    if (lngLatPairs.length) {
      UrbanMap.fitLngLatBounds(map, lngLatPairs, { padding: 45 });
    }
  }

  // 2. HTML5 Canvas Signature Pad (mouse + touch)
  const canvas = document.getElementById('signature-canvas');
  const ctx = canvas ? canvas.getContext('2d') : null;
  let drawing = false;
  let hasDrawn = false;

  if (canvas && ctx) {
    ctx.strokeStyle = '#0f172a';
    ctx.lineWidth = 2.5;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    const getPos = (e) => {
      const rect = canvas.getBoundingClientRect();
      const src = e.touches ? e.touches[0] : e;
      return {
        x: (src.clientX - rect.left) * (canvas.width / rect.width),
        y: (src.clientY - rect.top) * (canvas.height / rect.height),
      };
    };

    const start = (e) => {
      e.preventDefault();
      drawing = true;
      const p = getPos(e);
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
    };
    const move = (e) => {
      if (!drawing) return;
      e.preventDefault();
      hasDrawn = true;
      const p = getPos(e);
      ctx.lineTo(p.x, p.y);
      ctx.stroke();
    };
    const stop = () => { drawing = false; };

    canvas.addEventListener('mousedown', start);
    canvas.addEventListener('mousemove', move);
    window.addEventListener('mouseup', stop);
    canvas.addEventListener('touchstart', start, { passive: false });
    canvas.addEventListener('touchmove', move, { passive: false });
    window.addEventListener('touchend', stop);

    document.getElementById('btn-clear-signature')?.addEventListener('click', () => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      hasDrawn = false;
    });
  }

  // 3. Delivery Confirmation Modal
  const modal = document.getElementById('deliver-modal');
  const idInput = document.getElementById('deliver-shipment-id');
  const recInput = document.getElementById('deliver-received-by');
  const subEl = document.getElementById('deliver-modal-sub');

  document.querySelectorAll('.btn-open-deliver').forEach(btn => {
    btn.addEventListener('click', () => {
      idInput.value = btn.dataset.deliverId;
      recInput.value = btn.dataset.deliverRecipient || '';
      subEl.textContent = `Guía ${btn.dataset.deliverCode}`;
      if (ctx) {
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        hasDrawn = false;
      }
      modal.classList.remove('hidden');
      modal.classList.add('flex');
    });
  });

  document.getElementById('btn-close-deliver')?.addEventListener('click', () => {
    modal.classList.add('hidden');
    modal.classList.remove('flex');
  });

  const queueKey = 'urban_driver_offline_queue_v1';
  const offlineBar = document.getElementById('driver-offline-bar');
  const offlineMsg = document.getElementById('driver-offline-msg');
  const syncBtn = document.getElementById('btn-sync-offline-queue');

  const getQueue = () => {
    try { return JSON.parse(localStorage.getItem(queueKey) || '[]'); } catch (_) { return []; }
  };
  const saveQueue = (q) => {
    try { localStorage.setItem(queueKey, JSON.stringify(q)); } catch (_) {}
  };
  const refreshOfflineBar = () => {
    if (!offlineBar) return;
    const q = getQueue();
    if (!navigator.onLine || q.length > 0) {
      offlineBar.classList.remove('hidden');
      if (!navigator.onLine) {
        offlineMsg.textContent = q.length
          ? `Sin conexión • ${q.length} entrega(s) en cola local esperando señal.`
          : 'Sin conexión: las confirmaciones se guardarán localmente y se sincronizarán al volver la señal.';
        if (syncBtn) syncBtn.classList.add('hidden');
      } else {
        offlineMsg.textContent = `Conexión restablecida • ${q.length} entrega(s) pendientes por sincronizar.`;
        if (syncBtn) syncBtn.classList.remove('hidden');
      }
    } else {
      offlineBar.classList.add('hidden');
    }
  };

  const flushOfflineQueue = async () => {
    if (!navigator.onLine) return;
    const q = getQueue();
    if (!q.length) return;
    const remaining = [];
    let synced = 0;
    for (const item of q) {
      try {
        const fd = new FormData();
        fd.append('received_by_name', item.received_by_name || '');
        fd.append('delivery_notes', item.delivery_notes || '');
        if (item.signature_data) fd.append('signature_data', item.signature_data);
        const res = await fetch(item.url, {
          method: 'POST',
          headers: { 'X-CSRFToken': UrbanUI.getCsrfToken() },
          body: fd,
        });
        const data = await res.json();
        if (data.success) synced += 1;
        else remaining.push(item);
      } catch (_) {
        remaining.push(item);
      }
    }
    saveQueue(remaining);
    refreshOfflineBar();
    if (synced > 0) {
      showResultModal('Sincronización Completa', `Se sincronizaron ${synced} entrega(s) pendientes.`, true, () => window.location.reload());
    }
  };

  window.addEventListener('online', () => { refreshOfflineBar(); flushOfflineQueue(); });
  window.addEventListener('offline', refreshOfflineBar);
  syncBtn?.addEventListener('click', flushOfflineQueue);
  refreshOfflineBar();
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/driver/sw.js', { scope: '/driver/' }).catch(() => {});
  }

  document.getElementById('deliver-confirm-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();

    const shipmentId = idInput.value;
    const url = `/api/driver/shipments/${shipmentId}/deliver/`;
    const sigData = (hasDrawn && canvas) ? canvas.toDataURL('image/png') : '';
    const formData = new FormData();
    formData.append('received_by_name', recInput.value);
    formData.append('delivery_notes', document.getElementById('deliver-notes').value);
    if (sigData) {
      formData.append('signature_data', sigData);
    }
    const photoFile = document.getElementById('deliver-photo')?.files?.[0];
    if (photoFile) {
      formData.append('proof_photo', photoFile);
    }

    try {
      if (!navigator.onLine) throw new Error('offline');
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'X-CSRFToken': UrbanUI.getCsrfToken() },
        body: formData,
      });
      const data = await res.json();
      if (data.success) {
        modal.classList.add('hidden');
        modal.classList.remove('flex');
        showResultModal('Entrega Confirmada', data.message, true, () => window.location.reload());
      } else {
        showResultModal('Atención', data.error || 'No se pudo confirmar la entrega.', false);
      }
    } catch (_) {
      const q = getQueue();
      q.push({
        url,
        received_by_name: recInput.value,
        delivery_notes: document.getElementById('deliver-notes').value,
        signature_data: sigData,
        queuedAt: new Date().toISOString(),
      });
      saveQueue(q);
      refreshOfflineBar();
      modal.classList.add('hidden');
      modal.classList.remove('flex');
      showResultModal('Guardado Offline', 'Sin conexión a internet. La entrega quedó guardada localmente y se enviará automáticamente al recuperar señal.', true);
    }
  });
})();
