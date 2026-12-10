// Optional Leaflet map (pinned CDN + SRI, global window.L). Every layer is also in a table, so if
// Leaflet fails the map, its help, skip link and legend are hidden and a notice is shown instead.
import { useEffect, useRef, useState } from "react";
import type * as Leaflet from "leaflet";
import type { PageConfig } from "@/lib/config";
import { statusLabel } from "@/lib/format";
import type { LatLng, StateSnapshot } from "@/lib/types";
import { Eyebrow, hintCls, panelCls } from "./ui";

declare global {
  interface Window {
    L?: typeof Leaflet;
  }
}

// Severity = outline pattern + width + label, not colour alone; colours are CSS vars (3:1 both themes).
const HAZARD_STYLE: Record<string, { css: string; weight: number; dashArray: string; lineCap?: "round" }> = {
  MODERATE: { css: "--hz-moderate", weight: 3, dashArray: "2 5", lineCap: "round" },
  SEVERE: { css: "--hz-severe", weight: 3, dashArray: "10 5" },
  EXTREME: { css: "--hz-extreme", weight: 5, dashArray: "14 4 3 4" },
};
const PANES = ["tilePane", "overlayPane", "shadowPane", "markerPane", "tooltipPane", "popupPane"];
const cssVar = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** Text label as a DOM node: Leaflet would parse a string as HTML. */
function label(text: string, kind: string, extra = ""): HTMLElement {
  const span = document.createElement("span");
  span.className = `pin pin--${kind} ${extra}`.trim();
  span.textContent = text;
  return span;
}

function pin(L: typeof Leaflet, at: LatLng, text: string, kind: string, extra = ""): Leaflet.Marker {
  return L.marker([at.lat, at.lng], {
    icon: L.divIcon({ className: "pin-host", html: label(text, kind, extra), iconSize: undefined }),
    keyboard: false, // reachable through the tables; avoids dozens of extra tab stops
    interactive: false,
  });
}

type MapStatus = "pending" | "ready" | "failed";

interface Props {
  cfg: PageConfig;
  state: StateSnapshot | null;
  onPick: (p: LatLng) => void;
}

export function MapPanel({ cfg, state, onPick }: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<{ map: Leaflet.Map; layers: Leaflet.LayerGroup } | null>(null);
  const pickRef = useRef(onPick);
  pickRef.current = onPick;
  const [status, setStatus] = useState<MapStatus>(() => (window.L ? "ready" : "pending"));
  const [scheme, setScheme] = useState(0); // bumps when the colour scheme changes (re-read CSS vars)

  // Leaflet's deferred script runs before this module; if it is still missing at window load, give up.
  useEffect(() => {
    if (status !== "pending") return;
    const decide = () => setStatus(window.L ? "ready" : "failed");
    if (document.readyState === "complete") decide();
    else window.addEventListener("load", decide, { once: true });
    return () => window.removeEventListener("load", decide);
  }, [status]);

  useEffect(() => {
    const L = window.L;
    const host = hostRef.current;
    if (status !== "ready" || !L || !host) return;
    let map: Leaflet.Map;
    try {
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
      const still = reduce.matches;
      map = L.map(host, {
        keyboard: true, // arrow keys pan, +/- zoom; Tab leaves the map (no trap)
        zoomAnimation: !still,
        fadeAnimation: !still,
        markerZoomAnimation: !still,
        inertia: !still,
        attributionControl: false, // the credits are the visible links right under the map
        scrollWheelZoom: false, // never capture page scroll; +/- still zoom
      });
      L.tileLayer(cfg.tileUrl, { maxZoom: 18, minZoom: 5 }).addTo(map);
      // Drawn layers duplicate the tables: hidden from assistive tech. Controls stay reachable.
      for (const pane of PANES) map.getPane(pane)?.setAttribute("aria-hidden", "true");
      map.fitBounds(cfg.regionBounds, { animate: false });
      map.on("click", (e: Leaflet.LeafletMouseEvent) => pickRef.current({ lat: e.latlng.lat, lng: e.latlng.lng }));
      mapRef.current = { map, layers: L.layerGroup().addTo(map) };

      const onMotion = (e: MediaQueryListEvent) => {
        const animate = !e.matches;
        Object.assign(map.options, { zoomAnimation: animate, fadeAnimation: animate, markerZoomAnimation: animate, inertia: animate });
      };
      const dark = window.matchMedia("(prefers-color-scheme: dark)");
      const onScheme = () => setScheme((n) => n + 1);
      reduce.addEventListener("change", onMotion);
      dark.addEventListener("change", onScheme);
      return () => {
        reduce.removeEventListener("change", onMotion);
        dark.removeEventListener("change", onScheme);
        mapRef.current = null;
        map.remove();
      };
    } catch (err) {
      console.error("map failed", err);
      setStatus("failed");
    }
  }, [status, cfg]);

  // Redraw the layers from each snapshot (and when the colour scheme changes).
  useEffect(() => {
    const L = window.L;
    const m = mapRef.current;
    if (!L || !m || !state) return;
    m.layers.clearLayers();
    for (const h of state.hazards) {
      const { css, ...style } = HAZARD_STYLE[h.severity] ?? HAZARD_STYLE.SEVERE;
      const color = cssVar(css);
      L.polygon(
        h.ring.map(([lng, lat]) => [lat, lng] as [number, number]),
        { ...style, color, fillColor: color, fillOpacity: 0.14, interactive: false },
      )
        .bindTooltip(label(`${statusLabel(h.severity)[0]} hazard`, "hazard"), {
          permanent: true,
          direction: "center",
          className: "tip",
        })
        .addTo(m.layers);
    }
    const accent = cssVar("--accent");
    for (const o of state.orders) {
      if (o.status === "DISPATCHED" && o.route) {
        L.polyline(
          o.route.path.map((p) => [p.lat, p.lng] as [number, number]),
          { color: accent, weight: 4, interactive: false },
        ).addTo(m.layers);
      }
      if (o.status === "DISPATCHED" || o.status === "PENDING_HUMAN_APPROVAL") {
        // Diamond, hollow while awaiting approval; ids are in the table.
        pin(L, o.destination, "", "dest", o.status === "PENDING_HUMAN_APPROVAL" ? "held" : "").addTo(m.layers);
      }
    }
    for (const d of state.depots) pin(L, d.location, d.id, "depot", "plate").addTo(m.layers);
    for (const v of state.vehicles) pin(L, v.location, v.id, "vehicle", "plate").addTo(m.layers);
  }, [state, status, scheme]);

  const failed = status === "failed";
  return (
    <section aria-labelledby="map-heading" className={panelCls}>
      <Eyebrow>03 / map</Eyebrow>
      <h2 id="map-heading" tabIndex={-1} className="mt-1 mb-3 text-xl font-medium tracking-tight">
        Map
      </h2>
      <a className="skip-map map-only mb-2 inline-block text-sm" href="#data-heading" hidden={failed}>
        Skip past the map to the data tables
      </a>
      <p className={`${hintCls} map-only mb-3`} id="map-help" hidden={failed}>
        Keyboard: focus the map, then use the arrow keys to pan and the plus and minus keys to zoom. Press Tab to leave
        the map. Every item on the map is also listed in the tables below.
      </p>
      <div
        id="map"
        ref={hostRef}
        role="region"
        aria-label="Map of hazards, depots, vehicles and active routes"
        aria-describedby="map-help"
        hidden={failed}
        className="rs-map h-[22rem] rounded-lg border border-line bg-raised sm:h-[28rem]"
      />
      <p id="map-fallback" hidden={!failed} className="m-0 rounded-lg border border-line-strong bg-raised p-4 text-sm text-fg">
        The interactive map could not be loaded. All map information is available in the tables below.
      </p>
      <p className="attribution mt-3 mb-0 text-[13px] text-fg-2">
        <a href="https://www.openstreetmap.org/copyright">&copy; OpenStreetMap contributors</a> &middot;{" "}
        <a href="https://open-meteo.com/">Weather data by Open-Meteo.com</a> &middot;{" "}
        <a href="https://openrouteservice.org/">Routing by openrouteservice</a>
      </p>
      <h3 id="legend-heading" className="map-only mt-5 mb-2 text-sm font-medium" hidden={failed}>
        Map legend
      </h3>
      <ul id="legend" className="legend map-only m-0 grid list-none gap-x-6 gap-y-2 p-0 text-[13px] text-fg-2 sm:grid-cols-2" hidden={failed}>
        <li className="flex items-center gap-2.5">
          <Swatch className="stroke-[var(--hz-moderate)]" width={3} dash="2 5" round /> Moderate hazard: dotted outline
        </li>
        <li className="flex items-center gap-2.5">
          <Swatch className="stroke-[var(--hz-severe)]" width={3} dash="10 5" /> Severe hazard: dashed outline
        </li>
        <li className="flex items-center gap-2.5">
          <Swatch className="stroke-[var(--hz-extreme)]" width={5} dash="14 4 3 4" /> Extreme hazard: thick dash-dot outline
        </li>
        <li className="flex items-center gap-2.5">
          <Swatch className="stroke-accent" width={4} /> Active delivery route: solid blue line
        </li>
        <li className="flex items-center gap-2.5">
          <span className="pin pin--depot plate" aria-hidden="true">D-BBSR</span> Depot, labelled with its ID
        </li>
        <li className="flex items-center gap-2.5">
          <span className="pin pin--vehicle plate" aria-hidden="true">V-03</span> Truck, labelled with its ID
        </li>
        <li className="flex items-center gap-2.5">
          <span className="pin pin--dest" aria-hidden="true" /> Delivery point: filled once dispatched
        </li>
        <li className="flex items-center gap-2.5">
          <span className="pin pin--dest held" aria-hidden="true" /> Delivery point awaiting approval: hollow
        </li>
      </ul>
    </section>
  );
}

function Swatch({ className, width, dash, round }: { className: string; width: number; dash?: string; round?: boolean }) {
  return (
    <svg aria-hidden="true" width="44" height="14" className="shrink-0">
      <line
        x1="2"
        y1="7"
        x2="42"
        y2="7"
        className={className}
        strokeWidth={width}
        strokeDasharray={dash}
        strokeLinecap={round ? "round" : undefined}
      />
    </svg>
  );
}
