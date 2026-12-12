import Link from "next/link";
import { cx } from "@/components/ui";
import type { ActivityItem } from "@/lib/api/types";
import { clockTime } from "@/lib/format";
import { groupByDay } from "@/lib/tenders";

/** What the agents did, newest first, under IST day headings. */
export function ActivityFeed({ items }: { items: ActivityItem[] }) {
  if (items.length === 0) {
    return <p className="px-7 pb-7 text-muted">Nothing yet. The agents&apos; work shows up here.</p>;
  }
  return (
    <div className="space-y-6 px-7 pb-7">
      {groupByDay(items, (i) => i.at).map(({ day, items: group }) => (
        <section key={day}>
          <h3 className="font-sans text-sm font-semibold tracking-wide text-subtle uppercase">{day}</h3>
          <ol className="mt-3 space-y-4">
            {group.map((item, i) => (
              <li key={`${item.at}-${i}`} className="flex gap-3">
                <span
                  aria-hidden
                  className={cx(
                    "mt-2 size-2 shrink-0 rounded-full",
                    item.highlight ? "bg-accent" : "bg-line",
                  )}
                />
                <div className="min-w-0">
                  <p>
                    <time dateTime={item.at} className="mr-2 text-muted tabular-nums">
                      {clockTime(item.at)}
                    </time>
                    {item.analysis_id ? (
                      <Link
                        href={`/analyses/${item.analysis_id}`}
                        className={cx("hover:underline", item.highlight && "font-semibold")}
                      >
                        {item.text}
                      </Link>
                    ) : (
                      <span className={cx(item.highlight && "font-semibold")}>{item.text}</span>
                    )}
                  </p>
                  {item.detail && <p className="mt-0.5 text-muted">{item.detail}</p>}
                </div>
              </li>
            ))}
          </ol>
        </section>
      ))}
    </div>
  );
}
