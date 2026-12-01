(function () {
  const cfg = window.OFFICE_LOCATOR_CFG || {};
  let offices = JSON.parse(document.getElementById('pub-offices-data')?.textContent || '[]');

  // Clean 2D Light Map with +/- zoom only (no user location / no distance tracking)
  const map = UrbanMap.createMap('ofi-map', {
    center: [-67.35, 9.8],
    zoom: 6.5,
    showLocate: false,
  });

  let officeMarkers = [];
  const markerById = new Map();

  function clearOfficeMarkers() {
    officeMarkers.forEach((m) => m.remove());
    officeMarkers = [];
    markerById.clear();
  }

  function makeOfficePinEl(office) {
    const el = document.createElement('div');
    el.className = 'ridery-badge-pin';
    el.style.background = office.is_hub ? '#004b87' : '#006BB1';
    el.style.width = office.is_hub ? '34px' : '30px';
    el.style.height = office.is_hub ? '34px' : '30px';
    el.innerHTML = `<span class="material-symbols-outlined" style="font-size:${office.is_hub ? '18px' : '16px'};">storefront</span>`;
    el.title = `${office.city} — ${office.name}`;
    return el;
  }

  function renderOffices(list) {
    document.getElementById('ofi-count').textContent = list.length;
    clearOfficeMarkers();
    const lngLatPairs = [];

    const container = document.getElementById('ofi-list-container');
    if (!list.length) {
      container.innerHTML = '<div class="p-8 text-center text-sm text-slate-400">No se encontraron oficinas con esos filtros.</div>';
      return;
    }

    container.innerHTML = list.map((o) => {
      const hubBadge = o.is_hub
        ? '<span class="text-[10px] font-extrabold px-2 py-0.5 rounded-full bg-sky-100 text-sky-900 border border-sky-200">Principal</span>'
        : '';
      const srvBadges = (o.services || [])
        .map((s) => `<span class="text-[10px] px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 font-medium">${s}</span>`)
        .join(' ');
      return `
        <div class="p-4 hover:bg-sky-50/50 transition cursor-pointer" data-office-id="${o.id}" data-focus-lat="${o.lat}" data-focus-lng="${o.lng}">
          <div class="flex items-start justify-between gap-2">
            <div>
              <div class="flex items-center gap-2 flex-wrap">
                <span class="w-2.5 h-2.5 rounded-full" style="background:#006BB1;"></span>
                <span class="font-bold text-sm text-slate-900">${o.name}</span>
                ${hubBadge}
              </div>
              <div class="text-xs font-semibold text-slate-600 mt-0.5">${o.city}, ${o.state}</div>
            </div>
            <span class="text-[10px] font-mono font-bold text-slate-400">${o.code}</span>
          </div>
          <p class="text-xs text-slate-500 mt-1.5">${o.address}</p>
          <div class="text-[11px] text-slate-500 mt-1 flex items-center gap-1">
            <span class="material-symbols-outlined text-xs">schedule</span>${o.schedule_hours}
          </div>
          <div class="flex flex-wrap gap-1 mt-2">${srvBadges}</div>
          <div class="mt-3 flex items-center gap-3 text-xs font-bold">
            <a href="${cfg.calcUrl}?origin_branch=${o.id}" style="color:#006BB1;" class="hover:underline">Cotizar desde aquí →</a>
            <a href="https://www.openstreetmap.org/?mlat=${o.lat}&mlon=${o.lng}#map=16/${o.lat}/${o.lng}" target="_blank" class="text-slate-500 hover:underline">Ver en mapa externo</a>
          </div>
        </div>
      `;
    }).join('');

    list.forEach((o) => {
      if (o.lat == null || o.lng == null) return;
      const el = makeOfficePinEl(o);
      const popup = new maplibregl.Popup({ offset: 18 }).setHTML(`
        <strong>${o.name}</strong>${o.is_hub ? ' <span style="color:#006BB1;font-weight:700;">(Principal)</span>' : ''}<br>
        <span style="color:#475569;">${o.city}, ${o.state}</span><br>
        <small>${o.address}</small><br>
        <small style="color:#64748b;">${o.schedule_hours}</small>
      `);
      const m = new maplibregl.Marker({ element: el })
        .setLngLat([Number(o.lng), Number(o.lat)])
        .setPopup(popup)
        .addTo(map);
      officeMarkers.push(m);
      markerById.set(String(o.id), m);
      lngLatPairs.push([Number(o.lng), Number(o.lat)]);
    });

    if (lngLatPairs.length) {
      UrbanMap.fitLngLatBounds(map, lngLatPairs, { padding: 55, maxZoom: 13.5 });
    }

    container.querySelectorAll('[data-office-id]').forEach((card) => {
      card.addEventListener('click', (ev) => {
        if (ev.target.tagName === 'A') return;
        const lng = parseFloat(card.dataset.focusLng);
        const lat = parseFloat(card.dataset.focusLat);
        map.flyTo({ center: [lng, lat], zoom: 14.5, duration: 700 });
        const marker = markerById.get(String(card.dataset.officeId));
        if (marker) {
          officeMarkers.forEach((om) => {
            if (om !== marker && om.getPopup()?.isOpen()) om.togglePopup();
          });
          if (!marker.getPopup()?.isOpen()) marker.togglePopup();
        }
      });
    });
  }

  async function fetchOffices() {
    const params = new URLSearchParams();
    const state = document.getElementById('ofi-state').value;
    const service = document.getElementById('ofi-service').value;
    const q = document.getElementById('ofi-q').value.trim();

    if (state) params.set('state', state);
    if (service) params.set('service', service);
    if (q) params.set('q', q);

    const res = await fetch(`${cfg.apiUrl}?${params.toString()}`);
    const data = await res.json();
    if (data.success) {
      offices = data.offices;
      renderOffices(offices);
    }
  }

  ['ofi-state', 'ofi-service'].forEach((id) => {
    document.getElementById(id).addEventListener('change', fetchOffices);
  });

  let qTimer = null;
  document.getElementById('ofi-q').addEventListener('input', () => {
    clearTimeout(qTimer);
    qTimer = setTimeout(fetchOffices, 250);
  });

  renderOffices(offices);
})();
