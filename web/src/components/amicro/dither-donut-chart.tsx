// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: data only via props (no demo plans/periods); shades of the theme's text colour
// read from CSS; the canvas is aria-hidden and the table beside it is the text alternative
// (label, value, share), so nothing relies on colour. Animates only on screen; with reduced
// motion it draws one static frame per data, size or theme change.
import { useEffect, useMemo, useRef, useState } from 'react';
import { useCanvasSetup } from './hooks/use-canvas-setup';

export interface DonutSegment {
  id: string;
  label: string;
  value: number;
}

interface DitherDonutChartProps {
  segments: DonutSegment[];
  /** Table caption (also the chart's name). */
  caption: string;
  unit: string;
  className?: string;
}

/** Fill strength per segment, darkest first; the legend swatches use the same steps. */
const SHADES = [1, 0.7, 0.48, 0.3, 0.18];
const LOGICAL = 200;
const R_IN = 55;
const R_OUT = 86;
const FRAME_MS = 33; // ~30 fps is plenty for a slow dither wave

const smoothstep = (min: number, max: number, value: number) => {
  const x = Math.max(0, Math.min(1, (value - min) / (max - min)));
  return x * x * (3 - 2 * x);
};

const hash = (x: number, y: number) => {
  const h = Math.sin(x * 12.9898 + y * 78.233) * 43758.5453;
  return h - Math.floor(h);
};

const drawRoundedWedge = (ctx: CanvasRenderingContext2D, cx: number, cy: number, rIn: number, rOut: number, aStart: number, aEnd: number, cr: number) => {
  const sweep = aEnd - aStart;
  if (sweep <= 0.001) return;
  const c = Math.min(cr, (rOut - rIn) / 2, (sweep * rIn) / 2);
  const aStartIn = aStart + c / rIn;
  const aEndIn = aEnd - c / rIn;
  const aStartOut = aStart + c / rOut;
  const aEndOut = aEnd - c / rOut;
  const at = (r: number, a: number): [number, number] => [cx + r * Math.cos(a), cy + r * Math.sin(a)];

  ctx.moveTo(...at(rIn, aStartIn));
  ctx.arc(cx, cy, rIn, aStartIn, aEndIn);
  ctx.arcTo(...at(rIn, aEnd), ...at(rOut, aEnd), c);
  ctx.arcTo(...at(rOut, aEnd), ...at(rOut, aEndOut), c);
  ctx.arc(cx, cy, rOut, aEndOut, aStartOut, true);
  ctx.arcTo(...at(rOut, aStart), ...at(rIn, aStart), c);
  ctx.arcTo(...at(rIn, aStart), ...at(rIn, aStartIn), c);
};

function drawFrame(ctx: CanvasRenderingContext2D, w: number, h: number, shares: number[], color: string, time: number, hover: number | null, still: boolean) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  ctx.save();
  ctx.clearRect(0, 0, ctx.canvas.width, ctx.canvas.height);
  ctx.scale((w * dpr) / LOGICAL, (h * dpr) / LOGICAL);
  ctx.fillStyle = color;

  const gap = shares.filter((s) => s > 0).length > 1 ? 0.07 : 0;
  const cell = 4.6;
  let start = -Math.PI / 2;
  shares.forEach((share, i) => {
    const sweep = share * Math.PI * 2;
    const aStart = start + gap / 2;
    const aEnd = Math.max(aStart, start + sweep - gap / 2);
    start += sweep;
    if (share <= 0) return;

    ctx.save();
    if (hover === i) {
      const mid = (aStart + aEnd) / 2;
      ctx.translate(Math.cos(mid) * 5, Math.sin(mid) * 5);
    }
    ctx.beginPath();
    drawRoundedWedge(ctx, 100, 100, R_IN, R_OUT, aStart, aEnd, 6);
    ctx.clip();
    ctx.globalAlpha = SHADES[i % SHADES.length] * (hover === null || hover === i ? 1 : 0.4);

    for (let x = 14; x <= 186; x += cell) {
      for (let y = 14; y <= 186; y += cell) {
        const dx = x - 100;
        const dy = y - 100;
        const dist = Math.hypot(dx, dy);
        if (dist < R_IN - cell || dist > R_OUT + cell) continue;
        const a = Math.atan2(dy, dx);
        const fullness = smoothstep(0.62, 1.0, (dist - R_IN) / (R_OUT - R_IN));
        const waveRaw = still ? 0 : Math.sin(dist * 0.1 - time) + Math.sin(a * 3 + time * 1.5) + Math.sin((dx + dy) * 0.05 + time * 2);
        const wave = smoothstep(-1.5, 1.5, waveRaw);
        const size = cell * (0.4 + 0.36 * fullness + 0.26 * wave) * (0.78 + 0.42 * hash(x, y));
        ctx.fillRect(x - size / 2, y - size / 2, size, size);
      }
    }
    ctx.restore();
  });
  ctx.restore();
}

export function DitherDonutChart({ segments, caption, unit, className = '' }: DitherDonutChartProps) {
  const [hover, setHover] = useState<number | null>(null);
  const { canvasRef, size, visible, reducedMotion, scheme } = useCanvasSetup();
  const time = useRef(0);

  const total = segments.reduce((sum, s) => sum + s.value, 0);
  const shares = useMemo(() => segments.map((s) => (total > 0 ? s.value / total : 0)), [segments, total]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx || size.width === 0 || !visible) return;
    const color = getComputedStyle(canvas).getPropertyValue('--fg').trim() || 'currentColor';
    const draw = () => drawFrame(ctx, size.width, size.height, shares, color, time.current, hover, reducedMotion);
    if (reducedMotion) {
      draw();
      return;
    }
    let raf = 0;
    let last = 0;
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      if (now - last < FRAME_MS) return;
      last = now;
      time.current += 0.04;
      draw();
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [canvasRef, size, visible, reducedMotion, scheme, shares, hover]);

  return (
    <div className={`flex flex-col items-center gap-6 sm:flex-row sm:items-center ${className}`}>
      <div className="relative size-44 shrink-0">
        <canvas ref={canvasRef} aria-hidden="true" className="block size-full" />
        <div aria-hidden="true" className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-xl font-medium tabular-nums text-fg">{total.toLocaleString()}</span>
          <span className="font-mono text-[11px] text-fg-3">{unit}</span>
        </div>
      </div>
      <table className="w-full text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="font-mono text-xs text-fg-3">
            <th scope="col" className="pb-2 text-left font-normal">Item</th>
            <th scope="col" className="pb-2 text-right font-normal">{unit}</th>
            <th scope="col" className="pb-2 text-right font-normal">Share</th>
          </tr>
        </thead>
        <tbody>
          {segments.map((s, i) => (
            <tr
              key={s.id}
              className="border-t border-line"
              onMouseEnter={() => setHover(i)}
              onMouseLeave={() => setHover(null)}
            >
              <th scope="row" className="py-2 text-left font-normal text-fg">
                <span aria-hidden="true" className="mr-2.5 inline-block size-2.5 rounded-sm bg-fg align-middle" style={{ opacity: SHADES[i % SHADES.length] }} />
                {s.label}
              </th>
              <td className="py-2 text-right tabular-nums text-fg">{s.value.toLocaleString()}</td>
              <td className="py-2 text-right font-mono text-xs tabular-nums text-fg-2">{Math.round(shares[i] * 100)}%</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
