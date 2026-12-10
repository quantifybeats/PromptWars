// Leaflet map (optional): every layer is also in a data table, so the page works without it.
import { el, statusText } from "./dom.js";

// Severity is encoded by outline pattern + width (and a text label), not by colour alone.
const HAZARD_STYLE = {
  MODERATE: { color: "#8a5a00", weight: 3, dashArray: "2 5", lineCap: "round" },
  SEVERE: { color: "#c5221f", weight: 3, dashArray: "10 5" },
  EXTREME: { color: "#6a1b9a", weight: 5, dashArray: "14 4 3 4" },
};

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

/** Text label as a DOM node (Leaflet would use innerHTML for strings). */
function label(text, kind) {
  return el("span", { className: `pin pin--${kind}` }, text);
}

function pin(L, latlng, text, kind) {
  return L.marker(latlng, {
    icon: L.divIcon({ className: "pin-host", html: label(text, kind), iconSize: null }),
    keyboard: false, // data is reachable via the tables; avoids dozens of extra tab stops
    interactive: false,
  });
}

/**
 * Create the map, or return null when Leaflet is unavailable.
 * @param {object} cfg page config; @param {(p: {lat:number,lng:number}) => void} onPick
 */
export function createMap(cfg, onPick) {
  const L = window.L;
  const host = document.getElementById("map");
  if (!L || !host) return null;

  const still = reducedMotion.matches;
  const map = L.map(host, {
    keyboard: true, // arrow keys pan, +/- zoom; Tab leaves the map (no trap)
    zoomAnimation: !still,
    fadeAnimation: !still,
    markerZoomAnimation: !still,
    inertia: !still,
    attributionControl: false,
  });
  L.control.attribution({ prefix: false })
    .addAttribution('<a href="https://www.openstreetmap.org/copyright">&copy; OpenStreetMap contributors</a>')
    .addTo(map);
  L.tileLayer(cfg.tileUrl, { maxZoom: 18, minZoom: 5 }).addTo(map);
  // Drawn layers duplicate the data tables, so hide them from assistive tech (no double reading).
  // Controls (zoom, attribution) live in a separate container and stay reachable.
  for (const pane of ["tilePane", "overlayPane", "shadowPane", "markerPane", "tooltipPane", "popupPane"]) {
    map.getPane(pane)?.setAttribute("aria-hidden", "true");
  }
  map.fitBounds(cfg.regionBounds, { animate: false });

  // Follow live preference changes (zoom animation is fixed at creation; CSS removes transitions).
  reducedMotion.addEventListener("change", (e) => {
    const animate = !e.matches;
    Object.assign(map.options, {
      zoomAnimation: animate,
      fadeAnimation: animate,
      markerZoomAnimation: animate,
      inertia: animate,
    });
  });

  map.on("click", (e) => onPick({ lat: e.latlng.lat, lng: e.latlng.lng }));
  const layers = L.layerGroup().addTo(map);

  return {
    render(state) {
      layers.clearLayers();
      for (const h of state.hazards) {
        const style = HAZARD_STYLE[h.severity] || HAZARD_STYLE.SEVERE;
        L.polygon(
          h.ring.map(([lng, lat]) => [lat, lng]),
          { ...style, fillColor: style.color, fillOpacity: 0.12, interactive: false },
        )
          .bindTooltip(label(`${statusText(h.severity)} hazard ${h.id}`, "hazard"), {
            permanent: true,
            direction: "center",
            className: "tip",
          })
          .addTo(layers);
      }
      for (const o of state.orders) {
        if (o.status === "DISPATCHED" && o.route) {
          L.polyline(o.route.path.map((p) => [p.lat, p.lng]), {
            color: "#0b57d0",
            weight: 4,
            interactive: false,
          }).addTo(layers);
        }
        if (o.status === "DISPATCHED" || o.status === "PENDING_HUMAN_APPROVAL") {
          const mark = o.status === "PENDING_HUMAN_APPROVAL" ? "⚠ " : "";
          pin(L, [o.destination.lat, o.destination.lng], `${mark}${o.id}`, "dest").addTo(layers);
        }
      }
      for (const d of state.depots) pin(L, [d.location.lat, d.location.lng], d.id, "depot").addTo(layers);
      for (const v of state.vehicles) {
        pin(L, [v.location.lat, v.location.lng], `${v.id} ${statusText(v.status)}`, "vehicle").addTo(layers);
      }
    },
  };
}
