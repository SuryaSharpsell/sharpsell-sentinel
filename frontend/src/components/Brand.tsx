/** Sharpsell's mark: a rounded crimson tile with a sun-yellow "S" stroke, as on sharpsell.ai. */
export function BrandMark({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden>
      <defs>
        <linearGradient id="tp-tile" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#cc2e6a" />
          <stop offset="1" stopColor="#960d42" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill="url(#tp-tile)" />
      <path d="M21.5 10.5c-1.2-1.4-3-2.1-5.2-2.1-3 0-5.1 1.6-5.1 3.9 0 5 10.4 2.8 10.4 7.9 0 2.4-2.2 4-5.4 4-2.4 0-4.4-.9-5.7-2.5"
        fill="none" stroke="#ffc21a" strokeWidth="3.2" strokeLinecap="round" />
    </svg>
  );
}

export function Wordmark() {
  return (
    <span className="flex items-baseline gap-1.5 leading-none">
      <span className="text-[22px] font-extrabold tracking-tight text-brand-600">sharpsell</span>
      <span className="rounded-full bg-plum-900 px-2 py-0.5 text-[11px] font-bold uppercase tracking-wider text-sun-400">Test Pilot</span>
    </span>
  );
}
