(function () {
  // 1. Render compact 3D driver route map (MapLibre GL JS + OpenFreeMap)
  const mapEl = document.getElementById('driver-route-map');
  if (mapEl) {
    const stops = JSON.parse(document.getElementById('driver-stops-data')?.textContent || '[]');
    const coords = JSON.parse(document.getElementById('driver-route-coords')?.textContent || '[]');
    const center = stops.length ? [Number(stops[0].lng), Number(stops[0].lat)] : [-66.879, 10.488];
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
    stops.forEach((st) => {
      if (st.lat == null || st.lng == null) return;
      new maplibregl.Marker({
        element: UrbanMap.makePinEl(String(st.order), st.completed ? '#2ec99b' : '#df1c67'),
      })
        .setLngLat([Number(st.lng), Number(st.lat)])
        .setPopup(new maplibregl.Popup({ offset: 18 }).setHTML(`<strong>#${st.order} ${st.tracking_code}</strong><br>${st.recipient}`))
        .addTo(map);
      lngLatPairs.push([Number(st.lng), Number(st.lat)]);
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

  document.getElementById('deliver-confirm-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const shipmentId = idInput.value;
    const formData = new FormData();
    formData.append('received_by_name', recInput.value);
    formData.append('delivery_notes', document.getElementById('deliver-notes').value);
    if (hasDrawn && canvas) {
      formData.append('signature_data', canvas.toDataURL('image/png'));
    }
    const photoFile = document.getElementById('deliver-photo')?.files?.[0];
    if (photoFile) {
      formData.append('proof_photo', photoFile);
    }

    const res = await fetch(`/api/driver/shipments/${shipmentId}/deliver/`, {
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
  });
})();
