window.UrbanUI = {
  getCsrfToken() {
    const match = document.cookie.match(/csrftoken=([^;]+)/);
    if (match) return decodeURIComponent(match[1]);
    const el = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return el ? el.value : '';
  },

  formatBs(amount) {
    const num = Number(amount || 0);
    const parts = num.toFixed(2).split('.');
    const intPart = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return `Bs. ${intPart},${parts[1]}`;
  },
};

/**
 * UrbanMap — Dark Minimalist MapLibre GL JS + OpenFreeMap Vector Engine
 * - Adapts dynamically to window.URBAN_PALETTE (secondary dark canvas + primary/success accents).
 * - Crisp minimalist street grid without noisy POIs or chunky casings.
 * - Solid glowing primary route + optional dashed alternative route + ETA pills.
 * - Free Photon (Komoot/OSM) address autocomplete. Zero API keys required.
 */
window.UrbanMap = {
  BASE_STYLE_URL: 'https://tiles.openfreemap.org/styles/bright',

  COLORS: {
    get destMagenta() { return (window.URBAN_PALETTE && window.URBAN_PALETTE.primary) || '#FF4D00'; },
    get originMint() { return (window.URBAN_PALETTE && window.URBAN_PALETTE.success) || '#059669'; },
    get routeMint() { return (window.URBAN_PALETTE && window.URBAN_PALETTE.primary) || '#FF4D00'; },
    get routeAlt() { return '#64748B'; },
    get userBlue() { return (window.URBAN_PALETTE && window.URBAN_PALETTE.primary) || '#FF4D00'; },
  },

  _normalizeHex(hex, fallback = '#141517') {
    if (typeof hex !== 'string') return fallback;
    const clean = hex.trim().replace('#', '');
    if (/^[0-9a-fA-F]{6}$/.test(clean)) return `#${clean}`;
    if (/^[0-9a-fA-F]{3}$/.test(clean)) {
      return `#${clean[0]}${clean[0]}${clean[1]}${clean[1]}${clean[2]}${clean[2]}`;
    }
    return fallback;
  },

  _mixHex(hexA, hexB, ratio = 0.5) {
    const a = this._normalizeHex(hexA, '#141517').slice(1);
    const b = this._normalizeHex(hexB, '#ffffff').slice(1);
    const r = Math.max(0, Math.min(1, ratio));
    const mix = (i) => {
      const va = parseInt(a.slice(i, i + 2), 16);
      const vb = parseInt(b.slice(i, i + 2), 16);
      return Math.round(va + (vb - va) * r).toString(16).padStart(2, '0');
    };
    return `#${mix(0)}${mix(2)}${mix(4)}`;
  },

  /**
   * Apply dark minimalist palette derived from window.URBAN_PALETTE across OpenFreeMap vector layers.
   */
  applyUrbanDarkPalette(map) {
    if (!map || !map.getStyle()) return;
    const layers = map.getStyle().layers || [];

    const sec = this._normalizeHex(window.URBAN_PALETTE && window.URBAN_PALETTE.secondary, '#141517');
    const suc = this._normalizeHex(window.URBAN_PALETTE && window.URBAN_PALETTE.success, '#059669');

    const bgDark = this._mixHex(sec, '#000000', 0.16);
    const waterDark = this._mixHex(sec, '#000000', 0.44);
    const parkDark = this._mixHex(sec, suc, 0.08);
    const landDark = this._mixHex(sec, '#ffffff', 0.02);
    const buildingDark = this._mixHex(sec, '#ffffff', 0.045);
    const buildingOutline = this._mixHex(sec, '#ffffff', 0.08);
    const roadMajor = this._mixHex(sec, '#ffffff', 0.21);
    const roadMedium = this._mixHex(sec, '#ffffff', 0.13);
    const roadMinor = this._mixHex(sec, '#ffffff', 0.075);
    const boundaryColor = this._mixHex(sec, '#ffffff', 0.12);
    const labelColor = this._mixHex(sec, '#ffffff', 0.46);
    const waterLabelColor = this._mixHex(sec, '#ffffff', 0.30);

    const setPaint = (id, prop, val) => {
      try {
        map.setPaintProperty(id, prop, val);
      } catch (_) {}
    };
    const hideLayer = (id) => {
      try {
        map.setLayoutProperty(id, 'visibility', 'none');
      } catch (_) {}
    };

    layers.forEach((layer) => {
      const id = layer.id || '';
      if (id.startsWith('urban-route-') || id.startsWith('urban-radius-')) return;

      const type = layer.type;

      if (type === 'background') {
        setPaint(id, 'background-color', bgDark);
        return;
      }

      if (type === 'fill') {
        if (id.includes('water')) {
          setPaint(id, 'fill-color', waterDark);
        } else if (id.includes('park') || id.includes('grass') || id.includes('wood')) {
          setPaint(id, 'fill-color', parkDark);
          setPaint(id, 'fill-opacity', 0.65);
        } else if (id.includes('building')) {
          setPaint(id, 'fill-color', buildingDark);
          if (id === 'building-top') {
            setPaint(id, 'fill-outline-color', buildingOutline);
          }
        } else if (id.includes('landuse') || id.includes('landcover')) {
          setPaint(id, 'fill-color', landDark);
          setPaint(id, 'fill-opacity', 0.45);
        }
        return;
      }

      if (type === 'fill-extrusion') {
        setPaint(id, 'fill-extrusion-color', buildingDark);
        setPaint(id, 'fill-extrusion-opacity', 0.55);
        return;
      }

      if (type === 'line') {
        if (id.includes('casing')) {
          hideLayer(id);
          return;
        }
        if (id.includes('waterway')) {
          setPaint(id, 'line-color', waterDark);
        } else if (id.includes('boundary')) {
          setPaint(id, 'line-color', boundaryColor);
        } else if (id.includes('railway') || id.includes('cablecar') || id.includes('ferry')) {
          setPaint(id, 'line-color', roadMinor);
        } else if (id.includes('motorway') || id.includes('trunk') || id.includes('primary')) {
          setPaint(id, 'line-color', roadMajor);
        } else if (id.includes('secondary') || id.includes('tertiary') || id.includes('link')) {
          setPaint(id, 'line-color', roadMedium);
        } else {
          setPaint(id, 'line-color', roadMinor);
        }
        return;
      }

      if (type === 'symbol') {
        if (id.includes('poi') || id.includes('highway-name') || id.includes('road') || id.includes('shield')) {
          hideLayer(id);
          return;
        }
        if (id.includes('water')) {
          setPaint(id, 'text-color', waterLabelColor);
          setPaint(id, 'text-halo-color', bgDark);
          setPaint(id, 'text-halo-width', 1.4);
        } else if (id.includes('label') || id.includes('place') || id.includes('airport')) {
          setPaint(id, 'text-color', labelColor);
          setPaint(id, 'text-halo-color', bgDark);
          setPaint(id, 'text-halo-width', 1.6);
        }
      }
    });
  },

  applyRideryLightPalette(map) {
    this.applyUrbanDarkPalette(map);
  },

  createMap(containerId, opts = {}) {
    const containerEl = typeof containerId === 'string' ? document.getElementById(containerId) : containerId;

    if (containerEl) {
      const sec = this._normalizeHex(window.URBAN_PALETTE && window.URBAN_PALETTE.secondary, '#141517');
      containerEl.style.backgroundColor = this._mixHex(sec, '#000000', 0.16);
      if (containerEl.offsetHeight < 100) {
        containerEl.style.minHeight = '360px';
        containerEl.style.height = '360px';
      }
    }

    const map = new maplibregl.Map({
      container: containerEl,
      style: this.BASE_STYLE_URL,
      center: opts.center || [-66.879, 10.488], // [lng, lat]
      zoom: opts.zoom !== undefined ? opts.zoom : 14,
      pitch: 0,
      bearing: 0,
      maxPitch: 0,
      pitchWithRotate: false,
      dragRotate: false,
      antialias: true,
      attributionControl: false,
    });

    map._urbanLastBounds = null;
    map._urbanStyleReady = false;
    map._urbanUserMarker = null;

    map.on('style.load', () => {
      map._urbanStyleReady = true;
      this.applyUrbanDarkPalette(map);
      map.resize();
    });
    map.on('load', () => {
      map._urbanStyleReady = true;
      map.resize();
    });

    // Inject clean floating Zoom (+/-) and real GPS Locate FAB controls
    if (opts.showControls !== false && containerEl) {
      const stack = document.createElement('div');
      stack.className = 'urban-map-bottom-controls';

      const zoomGroup = document.createElement('div');
      zoomGroup.className = 'urban-map-zoom-group';

      const zoomInBtn = document.createElement('button');
      zoomInBtn.type = 'button';
      zoomInBtn.className = 'urban-map-zoom-btn';
      zoomInBtn.title = 'Acercar (+)';
      zoomInBtn.innerHTML = '<span class="material-symbols-outlined" style="font-size:20px;">add</span>';
      zoomInBtn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        map.zoomIn({ duration: 220 });
      });

      const divider = document.createElement('div');
      divider.className = 'urban-map-zoom-divider';

      const zoomOutBtn = document.createElement('button');
      zoomOutBtn.type = 'button';
      zoomOutBtn.className = 'urban-map-zoom-btn';
      zoomOutBtn.title = 'Alejar (-)';
      zoomOutBtn.innerHTML = '<span class="material-symbols-outlined" style="font-size:20px;">remove</span>';
      zoomOutBtn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        map.zoomOut({ duration: 220 });
      });

      zoomGroup.appendChild(zoomInBtn);
      zoomGroup.appendChild(divider);
      zoomGroup.appendChild(zoomOutBtn);

      const locateFab = document.createElement('button');
      locateFab.type = 'button';
      locateFab.className = 'urban-map-fab-locate';
      locateFab.title = 'Mi ubicación actual';
      locateFab.innerHTML = '<span class="material-symbols-outlined" style="font-size:22px;">my_location</span>';
      locateFab.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const icon = locateFab.querySelector('.material-symbols-outlined');
        if (!navigator.geolocation) {
          this.showMapToast(containerEl, 'Tu navegador no soporta geolocalización.');
          return;
        }
        if (icon) icon.classList.add('animate-spin');
        this.showMapToast(containerEl, 'Buscando tu ubicación...');
        navigator.geolocation.getCurrentPosition(
          (pos) => {
            if (icon) icon.classList.remove('animate-spin');
            const lat = pos.coords.latitude;
            const lng = pos.coords.longitude;
            const acc = pos.coords.accuracy || 0;
            const isApproxIp = acc > 5000;
            const label = isApproxIp ? 'Ubicación aprox. (red)' : 'Tu ubicación';
            if (map._urbanUserMarker) map._urbanUserMarker.remove();
            map._urbanUserMarker = new maplibregl.Marker({ element: this.makeUserDotEl(label) })
              .setLngLat([lng, lat])
              .addTo(map);
            map.flyTo({ center: [lng, lat], zoom: isApproxIp ? 11 : 15, duration: 750 });
            this.showMapToast(
              containerEl,
              isApproxIp
                ? 'Ubicación aproximada por proveedor de internet. Haz clic en el mapa para fijar tu punto exacto.'
                : 'Ubicación GPS encontrada'
            );
            if (typeof opts.onLocate === 'function') {
              opts.onLocate({ lat, lng, accuracy: acc, isApproxIp, map });
            }
          },
          (err) => {
            if (icon) icon.classList.remove('animate-spin');
            const msg = err && err.code === 1
              ? 'Permiso de ubicación denegado. Haz clic en el mapa para fijar tu ubicación.'
              : 'GPS no disponible en este equipo. Haz clic en el mapa para fijar tu ubicación.';
            this.showMapToast(containerEl, msg);
            if (typeof opts.onLocateError === 'function') {
              opts.onLocateError(err, map);
            }
          },
          { enableHighAccuracy: true, timeout: 9000, maximumAge: 15000 }
        );
      });

      stack.appendChild(zoomGroup);
      if (opts.showLocate === true) {
        stack.appendChild(locateFab);
      }
      containerEl.appendChild(stack);
    }

    return map;
  },

  showMapToast(containerEl, text) {
    if (!containerEl) return;
    let toast = containerEl.querySelector('.urban-map-toast');
    if (toast) toast.remove();
    toast = document.createElement('div');
    toast.className = 'urban-map-toast';
    toast.textContent = text;
    containerEl.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      setTimeout(() => toast.remove(), 260);
    }, 2800);
  },

  /**
   * Free Reverse Geocoding (coordinates -> readable street address) via Photon with Nominatim fallback.
   */
  async reverseGeocode(lat, lng) {
    try {
      const res = await fetch(`https://photon.komoot.io/reverse?lon=${encodeURIComponent(lng)}&lat=${encodeURIComponent(lat)}`);
      if (res.ok) {
        const data = await res.json();
        const f = data.features && data.features[0];
        if (f && f.properties) {
          const p = f.properties;
          const parts = [p.name, p.street, p.district, p.city || p.county, p.state].filter(Boolean);
          const unique = [...new Set(parts)];
          if (unique.length) return unique.join(', ');
        }
      }
    } catch (_) {}

    try {
      const res = await fetch(`https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lng)}&accept-language=es`);
      if (res.ok) {
        const data = await res.json();
        if (data.address) {
          const a = data.address;
          const parts = [a.road || a.pedestrian || a.amenity, a.suburb || a.neighbourhood, a.city || a.town || a.village, a.state].filter(Boolean);
          const unique = [...new Set(parts)];
          if (unique.length) return unique.join(', ');
        }
        if (data.display_name) return data.display_name.split(',').slice(0, 4).join(',').trim();
      }
    } catch (_) {}

    return `${Number(lat).toFixed(5)}, ${Number(lng).toFixed(5)}`;
  },

  /**
   * Exact Ridery floating-pill + white-center donut pin.
   */
  makeRideryPin(pillText, color = '#FF4D00', pulse = false) {
    const donut = document.createElement('div');
    donut.className = 'ridery-donut-pin';
    donut.style.borderColor = color;
    if (pulse) {
      donut.classList.add(color === '#FF4D00' ? 'ridery-pulse-magenta' : 'ridery-pulse-mint');
    }
    if (pillText) {
      const pill = document.createElement('div');
      pill.className = 'ridery-donut-pill';
      pill.style.background = color;
      pill.textContent = pillText;
      donut.appendChild(pill);
    }
    return donut;
  },

  /**
   * Ridery blue GPS location dot.
   */
  makeUserDotEl(pillText = '') {
    const dot = document.createElement('div');
    dot.className = 'ridery-user-dot';
    if (pillText) {
      const pill = document.createElement('div');
      pill.className = 'ridery-donut-pill';
      pill.style.background = '#FF4D00';
      pill.style.bottom = '24px';
      pill.style.fontSize = '11px';
      pill.style.padding = '4px 10px';
      pill.textContent = pillText;
      dot.appendChild(pill);
    }
    return dot;
  },

  /**
   * Smart pin factory: 'D' -> Destino (#df1c67), 'O' -> Origen (#2ec99b),
   * 'Tú' -> Blue GPS dot, and short codes -> crisp 30x30 circular Ridery badges.
   */
  makePinEl(label, bgColor = '#141517', pulse = false) {
    if (label === 'D' || label === 'Destino') {
      return this.makeRideryPin('Destino', this.COLORS.destMagenta, true);
    }
    if (label === 'O' || label === 'Origen') {
      return this.makeRideryPin('Origen', this.COLORS.originMint, pulse);
    }
    if (label === 'Tú') {
      return this.makeUserDotEl('Tu ubicación');
    }
    if (label === 'S') {
      return this.makeRideryPin('Sucursal', this.COLORS.destMagenta, true);
    }
    const el = document.createElement('div');
    el.className = 'ridery-badge-pin';
    el.style.background = bgColor;
    if (pulse) el.classList.add('ridery-pulse-mint');
    el.textContent = label;
    return el;
  },

  makeVehicleEl(bgColor = '#FF4D00') {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = 'width:40px;height:40px;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;';
    wrapper.innerHTML = `
      <div class="urban-vehicle-rotator" style="
        width:36px;height:36px;border-radius:9999px;
        background:${bgColor};color:#ffffff;
        border:3px solid #ffffff;
        box-shadow:0 6px 18px rgba(0,0,0,0.34);
        display:flex;align-items:center;justify-content:center;
        transition:transform 0.12s linear;
      ">
        <span class="material-symbols-outlined" style="font-size:19px;font-weight:700;">navigation</span>
      </div>
    `;
    return wrapper;
  },

  setVehicleRotation(markerEl, bearingDeg) {
    const rot = markerEl?.querySelector('.urban-vehicle-rotator');
    if (rot) rot.style.transform = `rotate(${bearingDeg}deg)`;
  },

  computeBearing(lng1, lat1, lng2, lat2) {
    const toRad = (d) => (d * Math.PI) / 180;
    const toDeg = (r) => (r * 180) / Math.PI;
    const dLng = toRad(lng2 - lng1);
    const phi1 = toRad(lat1);
    const phi2 = toRad(lat2);
    const y = Math.sin(dLng) * Math.cos(phi2);
    const x = Math.cos(phi1) * Math.sin(phi2) - Math.sin(phi1) * Math.cos(phi2) * Math.cos(dLng);
    return (toDeg(Math.atan2(y, x)) + 360) % 360;
  },

  /**
   * Draw a crisp vector route (subtle glow casing + primary/success or dashed alternative line) from [[lat, lng], ...].
   */
  drawRoute(map, sourceId, coordsLatLng, opts = {}) {
    const coordsLngLat = (coordsLatLng || []).map((c) => [Number(c[1]), Number(c[0])]);
    if (coordsLngLat.length < 2) return;

    const geojson = {
      type: 'Feature',
      geometry: { type: 'LineString', coordinates: coordsLngLat },
    };

    const fullSourceId = `urban-route-${sourceId}`;
    const casingLayerId = `urban-route-${sourceId}-casing`;
    const lineLayerId = `urban-route-${sourceId}-line`;

    const apply = () => {
      const isDashed = Boolean(opts.dashed);
      const lineColor = opts.color || (isDashed ? this.COLORS.routeAlt : this.COLORS.routeMint);
      const casingColor = opts.casingColor || lineColor;
      const lineWidth = opts.width || (isDashed ? 3.5 : 5);

      if (map.getSource(fullSourceId)) {
        map.getSource(fullSourceId).setData(geojson);
      } else {
        map.addSource(fullSourceId, { type: 'geojson', data: geojson });
        if (!isDashed) {
          map.addLayer({
            id: casingLayerId,
            type: 'line',
            source: fullSourceId,
            layout: { 'line-join': 'round', 'line-cap': 'round' },
            paint: {
              'line-color': casingColor,
              'line-width': lineWidth + 6,
              'line-opacity': 0.22,
            },
          });
        }
        const linePaint = {
          'line-color': lineColor,
          'line-width': lineWidth,
          'line-opacity': isDashed ? 0.78 : 0.98,
        };
        if (isDashed) {
          linePaint['line-dasharray'] = Array.isArray(opts.dashed) ? opts.dashed : [2, 2];
        }
        map.addLayer({
          id: lineLayerId,
          type: 'line',
          source: fullSourceId,
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: linePaint,
        });
      }

      if (opts.fitBounds !== false) {
        this.fitLngLatBounds(map, coordsLngLat, {
          padding: opts.padding || 60,
        });
      }
    };

    if (map._urbanStyleReady || map.isStyleLoaded()) apply();
    else map.once('style.load', apply);
  },

  makeEtaPill(text, variant = 'primary') {
    const el = document.createElement('div');
    el.className = `urban-eta-pill urban-eta-pill--${variant}`;
    el.textContent = text;
    return el;
  },

  fitLngLatBounds(map, lngLatPairs, opts = {}) {
    if (!lngLatPairs || !lngLatPairs.length) return;
    map._urbanLastBounds = lngLatPairs;
    if (lngLatPairs.length === 1) {
      map.flyTo({ center: lngLatPairs[0], zoom: 15.5, pitch: 0 });
      return;
    }
    const bounds = new maplibregl.LngLatBounds();
    lngLatPairs.forEach((p) => bounds.extend(p));
    map.fitBounds(bounds, {
      padding: opts.padding || 60,
      maxZoom: opts.maxZoom || 15.8,
      pitch: 0,
      duration: opts.duration !== undefined ? opts.duration : 700,
    });
  },

  /**
   * Generate a GeoJSON circle polygon for PostGIS radius visualization in MapLibre.
   */
  drawRadiusCircle(map, sourceId, lng, lat, radiusKm) {
    const fullSourceId = `urban-radius-${sourceId}`;
    const layerFill = `${fullSourceId}-fill`;
    const layerLine = `${fullSourceId}-line`;
    const remove = () => {
      if (map.getLayer(layerFill)) map.removeLayer(layerFill);
      if (map.getLayer(layerLine)) map.removeLayer(layerLine);
      if (map.getSource(fullSourceId)) map.removeSource(fullSourceId);
    };
    if (!radiusKm || radiusKm <= 0) {
      if (map.isStyleLoaded()) remove();
      return;
    }
    const points = 64;
    const coords = [];
    const distX = radiusKm / (111.32 * Math.cos((lat * Math.PI) / 180));
    const distY = radiusKm / 110.574;
    for (let i = 0; i <= points; i++) {
      const theta = (i / points) * 2 * Math.PI;
      coords.push([lng + distX * Math.cos(theta), lat + distY * Math.sin(theta)]);
    }
    const geojson = { type: 'Feature', geometry: { type: 'Polygon', coordinates: [coords] } };
    const apply = () => {
      if (map.getSource(fullSourceId)) {
        map.getSource(fullSourceId).setData(geojson);
      } else {
        map.addSource(fullSourceId, { type: 'geojson', data: geojson });
        map.addLayer({
          id: layerFill,
          type: 'fill',
          source: fullSourceId,
          paint: { 'fill-color': '#FF4D00', 'fill-opacity': 0.14 },
        });
        map.addLayer({
          id: layerLine,
          type: 'line',
          source: fullSourceId,
          paint: { 'line-color': '#FF4D00', 'line-width': 2, 'line-dasharray': [2, 2] },
        });
      }
    };
    if (map._urbanStyleReady || map.isStyleLoaded()) apply();
    else map.once('style.load', apply);
  },

  /**
   * Photon (Komoot / OpenStreetMap) real-time address autocomplete (free, no API key).
   */
  attachPhotonAutocomplete(inputEl, onSelect) {
    if (!inputEl) return;
    const parent = inputEl.parentElement;
    if (parent && getComputedStyle(parent).position === 'static') {
      parent.style.position = 'relative';
    }

    let dropdown = null;
    let timer = null;

    function closeDropdown() {
      if (dropdown) {
        dropdown.remove();
        dropdown = null;
      }
    }

    inputEl.addEventListener('input', () => {
      const q = inputEl.value.trim();
      clearTimeout(timer);
      if (q.length < 3) {
        closeDropdown();
        return;
      }
      timer = setTimeout(async () => {
        try {
          const url = `https://photon.komoot.io/api/?q=${encodeURIComponent(q)}&lat=10.4806&lon=-66.9036&limit=5`;
          const res = await fetch(url);
          const data = await res.json();
          const features = data.features || [];
          closeDropdown();
          if (!features.length) return;

          dropdown = document.createElement('div');
          dropdown.className = 'photon-dropdown';
          features.forEach((f) => {
            const p = f.properties || {};
            const [lng, lat] = f.geometry.coordinates;
            const labelParts = [p.name, p.street, p.district, p.city, p.state, p.country].filter(Boolean);
            const fullLabel = labelParts.join(', ');
            const item = document.createElement('div');
            item.className = 'photon-item flex items-start gap-2';
            item.innerHTML = `
              <span class="material-symbols-outlined text-base mt-0.5" style="color:#FF4D00;">location_on</span>
              <div class="min-w-0">
                <div class="font-semibold text-slate-900 truncate">${p.name || p.street || fullLabel}</div>
                <div class="text-[11px] text-slate-500 truncate">${fullLabel}</div>
              </div>
            `;
            item.addEventListener('mousedown', (ev) => {
              ev.preventDefault();
              inputEl.value = fullLabel;
              closeDropdown();
              if (typeof onSelect === 'function') onSelect({ lat, lng, label: fullLabel });
            });
            dropdown.appendChild(item);
          });
          parent.appendChild(dropdown);
        } catch (_) {}
      }, 280);
    });

    inputEl.addEventListener('blur', () => setTimeout(closeDropdown, 180));
  },
};

window.showResultModal = function (title, message, isSuccess = true, callback = null) {
  const modal = document.getElementById('urban-result-modal');
  if (!modal) {
    if (callback) callback();
    return;
  }
  const iconEl = document.getElementById('urban-modal-icon');
  const titleEl = document.getElementById('urban-modal-title');
  const msgEl = document.getElementById('urban-modal-message');
  const btnEl = document.getElementById('urban-modal-close');

  titleEl.textContent = title;
  msgEl.textContent = message;
  iconEl.textContent = isSuccess ? 'check_circle' : 'error';
  iconEl.className = `material-symbols-outlined text-4xl ${isSuccess ? 'text-emerald-600' : 'text-rose-600'}`;

  modal.classList.remove('hidden');
  modal.classList.add('flex');

  const closeHandler = () => {
    modal.classList.add('hidden');
    modal.classList.remove('flex');
    btnEl.removeEventListener('click', closeHandler);
    if (typeof callback === 'function') callback();
  };
  btnEl.addEventListener('click', closeHandler);
};

document.addEventListener('DOMContentLoaded', () => {
  const syncBtn = document.getElementById('btn-sync-bcv');
  if (!syncBtn) return;
  syncBtn.addEventListener('click', async () => {
    const icon = syncBtn.querySelector('.material-symbols-outlined');
    if (icon) icon.classList.add('animate-spin');
    syncBtn.disabled = true;
    try {
      const res = await fetch(syncBtn.dataset.syncUrl, {
        method: 'POST',
        headers: { 'X-CSRFToken': UrbanUI.getCsrfToken() },
      });
      const data = await res.json();
      if (data.success) {
        const disp = document.getElementById('header-usd-rate-display');
        if (disp) disp.textContent = `Bs. ${data.rate_display}`;
        showResultModal('Tasa BCV Actualizada', data.message, true, () => window.location.reload());
      } else {
        showResultModal('Error', data.error || 'No se pudo actualizar la tasa.', false);
      }
    } catch (_) {
      showResultModal('Error de Red', 'No se pudo conectar con el servicio de tasa de cambio.', false);
    } finally {
      if (icon) icon.classList.remove('animate-spin');
      syncBtn.disabled = false;
    }
  });
});
