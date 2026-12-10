// Adapted from amicro (MIT, (c) 2026 Syed Subhan Uddin; see ./LICENSE):
// https://github.com/Subhan-code/Amicro--Micro-transitions-
// ReliefSwarm: size, visibility, reduced motion and colour scheme are React state, so a chart
// redraws a single static frame when one changes and stops its animation loop off-screen.
import { useEffect, useRef, useState, type RefObject } from 'react';

interface CanvasSize {
  width: number;
  height: number;
}

interface UseCanvasSetupResult {
  canvasRef: RefObject<HTMLCanvasElement | null>;
  /** Logical (CSS px) size, from a ResizeObserver; the backing store is kept at <= 2x DPR. */
  size: CanvasSize;
  /** In (or within 100px of) the viewport and the tab is visible. */
  visible: boolean;
  /** prefers-reduced-motion: reduce (live). */
  reducedMotion: boolean;
  /** Changes when the colour scheme does, so theme colours read from CSS are re-read. */
  scheme: 'dark' | 'light';
}

function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const onChange = () => setMatches(mq.matches);
    onChange();
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, [query]);
  return matches;
}

export function useCanvasSetup(): UseCanvasSetupResult {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState<CanvasSize>({ width: 0, height: 0 });
  const [inView, setInView] = useState(false);
  const [tabVisible, setTabVisible] = useState(() => document.visibilityState === 'visible');
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  const dark = useMediaQuery('(prefers-color-scheme: dark)');

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const ro = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      setSize({ width, height });
    });
    ro.observe(canvas);

    const io = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting), { rootMargin: '100px' });
    io.observe(canvas);

    const onVisibility = () => setTabVisible(document.visibilityState === 'visible');
    document.addEventListener('visibilitychange', onVisibility);

    return () => {
      ro.disconnect();
      io.disconnect();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  return { canvasRef, size, visible: inView && tabVisible, reducedMotion, scheme: dark ? 'dark' : 'light' };
}
