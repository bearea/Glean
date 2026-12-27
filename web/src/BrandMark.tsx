import type { CSSProperties } from 'react';

export default function BrandMark({ size = 32 }: { size?: number }) {
  return (
    <picture
      className="brand-mark"
      style={{ '--brand-mark-size': size + 'px' } as CSSProperties}
      aria-hidden="true"
    >
      <source media="(prefers-color-scheme: dark)" srcSet="/brand-shizhen-squirrel-themed.svg" />
      <img
        src="/brand-shizhen-squirrel-v1.png"
        width={size}
        height={size}
        alt=""
        draggable={false}
      />
    </picture>
  );
}
