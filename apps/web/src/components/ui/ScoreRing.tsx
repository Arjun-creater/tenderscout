/** The eligibility score as a ring (0–100), for the dark recommendation panel. */
export function ScoreRing({ score, label = "eligibility" }: { score: number; label?: string }) {
  const clamped = Math.max(0, Math.min(100, score));
  const r = 52;
  const circumference = 2 * Math.PI * r;
  return (
    <div className="relative size-36 shrink-0" role="img" aria-label={`${Math.round(clamped)}% ${label}`}>
      <svg viewBox="0 0 120 120" className="size-full -rotate-90">
        <circle cx="60" cy="60" r={r} fill="none" stroke="rgb(255 255 255 / 0.12)" strokeWidth="8" />
        <circle
          cx="60"
          cy="60"
          r={r}
          fill="none"
          stroke="#7d8ff0"
          strokeWidth="8"
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - clamped / 100)}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="font-display text-4xl font-bold">{Math.round(clamped)}%</span>
        <span className="text-sm text-white/70">{label}</span>
      </div>
    </div>
  );
}
