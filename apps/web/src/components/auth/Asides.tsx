import { Check } from "lucide-react";
import { cx } from "@/components/ui";

/** Login page: what you get. */
export function Benefits() {
  const items = [
    "Daily matches from GeM and your uploads",
    "Every eligibility rule checked against your profile",
    "Each answer cites the tender page it came from",
  ];
  return (
    <ul className="space-y-5 text-xl text-white/85">
      {items.map((item) => (
        <li key={item} className="flex gap-4">
          <Check className="mt-1 size-5 shrink-0 text-[#a5b4fc]" strokeWidth={2.5} aria-hidden />
          {item}
        </li>
      ))}
    </ul>
  );
}

/** Signup page: the three steps, with the current one filled in. */
export function SignupSteps({ current = 1 }: { current?: number }) {
  const steps = [
    ["Create your account", "You're here"],
    ["Add your company profile", "Turnover, services, states and certificates"],
    ["Get your first matches", "Scored against your profile, on your dashboard"],
  ];
  return (
    <ol className="space-y-6">
      {steps.map(([title, detail], i) => (
        <li key={title} className="flex gap-4" aria-current={i + 1 === current ? "step" : undefined}>
          <span
            className={cx(
              "grid size-10 shrink-0 place-items-center rounded-full font-semibold",
              i + 1 === current ? "bg-white text-ink" : "border border-white/40 text-white/80",
            )}
            aria-hidden
          >
            {i + 1}
          </span>
          <div>
            <p className="text-xl font-semibold">{title}</p>
            <p className="text-white/65">{detail}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}
