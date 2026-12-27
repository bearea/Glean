import { useEffect, useRef } from 'react';

/** The sampler owns amplitudes; this renderer only moves the captured history. */
export default function VoiceWaveform({
  wave,
  recording,
  processing,
}: {
  wave: number[];
  recording: boolean;
  processing: boolean;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const repaint = useRef<(() => void) | null>(null);
  const sample = useRef({ wave, at: performance.now(), sequence: 0 });
  useEffect(() => {
    if (sample.current.wave !== wave)
      sample.current = { wave, at: performance.now(), sequence: sample.current.sequence + 1 };
    if (!recording || matchMedia('(prefers-reduced-motion: reduce)').matches) repaint.current?.();
  }, [wave, recording]);
  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const context = el.getContext('2d');
    if (!context) return;
    const motion = matchMedia('(prefers-reduced-motion: reduce)');
    let frame = 0,
      width = 0,
      height = 34,
      disposed = false;
    function draw(now: number) {
      if (disposed || !context || !el) return;
      const ratio = window.devicePixelRatio || 1;
      if (el.width !== Math.round(width * ratio) || el.height !== Math.round(height * ratio)) {
        el.width = Math.round(width * ratio);
        el.height = Math.round(height * ratio);
      }
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      context.fillStyle = getComputedStyle(el).color;
      const current = sample.current;
      // Three real 15 Hz windows per bar give a six-second, 30-bar history.
      // Smooth subpixel movement continues between arrivals, bounded at one sample
      // when capture stalls, so no invented amplitude or endless fake recording.
      const pitch = width / 30,
        offset =
          recording && !motion.matches
            ? (Math.min(1, (now - current.at) / (1000 / 15)) * pitch) / 3
            : 0;
      const phase = current.sequence % 3;
      for (let end = 93 - phase; end > 0; end -= 3) {
        const value = Math.max(...current.wave.slice(Math.max(0, end - 3), Math.min(90, end)), 0);
        const barHeight = Math.max(2, Math.min(1, value) * 30) * (processing ? 0.55 : 1);
        const x = width - ((90 - end + 1.5) * width) / 90 - offset;
        context.beginPath();
        context.roundRect(x - 1.375, (height - barHeight) / 2, 2.75, Math.max(2, barHeight), 1.375);
        context.fill();
      }
      if (recording && !motion.matches) frame = requestAnimationFrame(draw);
    }
    const redraw = () => {
      cancelAnimationFrame(frame);
      draw(performance.now());
    };
    const observer = new ResizeObserver((entries) => {
      width = entries[0].contentRect.width;
      redraw();
    });
    observer.observe(el);
    repaint.current = redraw;
    motion.addEventListener('change', redraw);
    redraw();
    return () => {
      repaint.current = null;
      disposed = true;
      cancelAnimationFrame(frame);
      observer.disconnect();
      motion.removeEventListener('change', redraw);
    };
  }, [recording, processing]);
  return (
    <div className="voice-wave" aria-hidden="true">
      <canvas ref={canvas} />
    </div>
  );
}
