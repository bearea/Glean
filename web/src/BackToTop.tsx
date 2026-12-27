import { t as tr } from './i18n';
import { useEffect, useRef, useState } from 'react';
import { ArrowUp } from 'lucide-react';
export default function BackToTop() {
  const [visible, setVisible] = useState(false),
    [keyboardLift, setKeyboardLift] = useState(0),
    frame = useRef(0);
  useEffect(() => {
    const update = () => {
      frame.current = 0;
      const container = document.scrollingElement || document.documentElement,
        top = container.scrollTop,
        max = container.scrollHeight - container.clientHeight;
      setVisible(top >= Math.max(400, innerHeight * 0.8) || (top > 160 && max - top < 64));
      const viewport = window.visualViewport;
      setKeyboardLift(
        viewport ? Math.max(0, innerHeight - viewport.height - viewport.offsetTop) : 0,
      );
    };
    const scroll = () => {
      if (!frame.current) frame.current = requestAnimationFrame(update);
    };
    window.addEventListener('scroll', scroll, { passive: true });
    window.addEventListener('resize', scroll);
    window.visualViewport?.addEventListener('resize', scroll);
    window.visualViewport?.addEventListener('scroll', scroll);
    update();
    return () => {
      window.removeEventListener('scroll', scroll);
      window.removeEventListener('resize', scroll);
      window.visualViewport?.removeEventListener('resize', scroll);
      window.visualViewport?.removeEventListener('scroll', scroll);
      cancelAnimationFrame(frame.current);
    };
  }, []);
  if (!visible) return null;
  return (
    <button
      className="back-to-top"
      style={{ bottom: `calc(115px + env(safe-area-inset-bottom) + ${keyboardLift}px)` }}
      aria-label={tr('回到录音列表顶部')}
      title={tr('回到顶部')}
      onClick={() => {
        const container = document.scrollingElement || document.documentElement;
        container.scrollTo({
          top: 0,
          behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
        });
        document.querySelector<HTMLElement>('.folder-current')?.focus({ preventScroll: true });
      }}
    >
      <ArrowUp size={19} />
    </button>
  );
}
