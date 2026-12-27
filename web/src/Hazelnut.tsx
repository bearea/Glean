export default function Hazelnut({ size = 24 }: { size?: number }) {
  return (
    <svg width={size} height={size} aria-hidden="true" viewBox="0 0 32 36" fill="none">
      <path
        d="M7 10C9 7 13 7 16 6C19 5 20 1 23 3C25 4 24 7 27 10C31 14 32 19 29 25C26 31 20 35 14 33C7 31 3 26 3 20C3 16 4 13 7 10Z"
        fill="var(--brand-gold)"
      />
      <path
        d="M7 12C15 10 24 15 29 23"
        stroke="var(--brand-gold-stroke)"
        strokeWidth="2.8"
        strokeLinecap="round"
      />
      <path
        d="M9 9C12 8 16 8 19 6"
        stroke="var(--brand-gold-highlight)"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
    </svg>
  );
}
