// Optional Leaflet map: every layer is also in a table.
import { el, statusText } from "./dom.js";

// Severity = outline pattern + width + label, not colour alone; colours are CSS vars (3:1 both themes).
const HAZARD_STYLE = {
  MODERATE: { css: "--hz-moderate", weight: 3, dashArray: "2 5", lineCap: "round" },
  SEVERE: { css: "--hz-severe", weight: 3, dashArray: "10 5" },
  EXTREME: { css: "--hz-extreme", weight: 5, dashArray: "14 4 3 4" },
};
const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

/** Text label as a DOM node (Leaflet would use innerHTML for strings). */
function label(text, kind, extra = "") {
  return el("span", { className: `pin pin--${kind} ${extra}`.trim() }, text);
}

function pin(L, latlng, text, kind, extra) {
  return L.marker(latlng, {
    icon: L.divIcon({ className: "pin-host", html: label(text, kind, extra), iconSize: null }),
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
    scrollWheelZoom: false, // never capture page scroll; +/- still zoom
  });
  L.control.attribution({ prefix: false })
    .addAttribution('<a href="https://www.openstreetmap.org/copyright">&copy; OpenStreetMap contributors</a>')
    .addTo(map);
  L.tileLayer(cfg.tileUrl, { maxZoom: 18, minZoom: 5 }).addTo(map);
  // Drawn layers duplicate the tables: hidden from AT. Controls stay reachable.
  for (const pane of ["tilePane", "overlayPane", "shadowPane", "markerPane", "tooltipPane", "popupPane"]) {
    map.getPane(pane)?.setAttribute("aria-hidden", "true");
  }
  map.fitBounds(cfg.regionBounds, { animate: false });

  // Follow live motion-preference changes.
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
        const { css, ...style } = HAZARD_STYLE[h.severity] || HAZARD_STYLE.SEVERE;
        const color = cssVar(css);
        L.polygon(
          h.ring.map(([lng, lat]) => [lat, lng]),
          { ...style, color, fillColor: color, fillOpacity: 0.14, interactive: false },
        )
          .bindTooltip(label(`${statusText(h.severity)} hazard`, "hazard"), {
            permanent: true,
            direction: "center",
            className: "tip",
          })
          .addTo(layers);
      }
      for (const o of state.orders) {
        if (o.status === "DISPATCHED" && o.route) {
          L.polyline(o.route.path.map((p) => [p.lat, p.lng]), {
            color: cssVar("--accent"),
            weight: 4,
            interactive: false,
          }).addTo(layers);
        }
        if (o.status === "DISPATCHED" || o.status === "PENDING_HUMAN_APPROVAL") {
          // Diamond, hollow while awaiting approval; ids are in the table.
          const held = o.status === "PENDING_HUMAN_APPROVAL" ? "held" : "";
          pin(L, [o.destination.lat, o.destination.lng], "", "dest", held).addTo(layers);
        }
      }
      for (const d of state.depots) pin(L, [d.location.lat, d.location.lng], d.id, "depot", "plate").addTo(layers);
      for (const v of state.vehicles) pin(L, [v.location.lat, v.location.lng], v.id, "vehicle", "plate").addTo(layers);
    },
  };
}
