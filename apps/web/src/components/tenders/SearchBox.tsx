import { Search } from "lucide-react";
import { cx } from "@/components/ui";

/**
 * A plain GET form to /tenders?q=…: works without JavaScript, and the query
 * lives in the URL so a search can be shared or bookmarked.
 */
export function SearchBox({ defaultValue, className }: { defaultValue?: string; className?: string }) {
  return (
    <form action="/tenders" role="search" className={cx("relative", className)}>
      <Search
        className="pointer-events-none absolute top-1/2 left-4 size-4 -translate-y-1/2 text-subtle"
        aria-hidden
      />
      <input
        type="search"
        name="q"
        defaultValue={defaultValue}
        placeholder="Search tenders, buyers, places"
        aria-label="Search tenders"
        maxLength={200}
        className="w-full rounded-xl border border-line bg-surface py-2.5 pr-4 pl-11 placeholder:text-subtle"
      />
    </form>
  );
}
