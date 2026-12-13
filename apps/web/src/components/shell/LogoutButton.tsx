import { LogOut } from "lucide-react";
import { logOut } from "@/lib/auth-actions";

/** A form, not a link: logging out changes state, so it's a POST (a link
 * could be triggered by a prefetch or by another site). */
export function LogoutButton() {
  return (
    <form action={logOut}>
      <button
        type="submit"
        className="flex w-full items-center gap-4 rounded-xl px-5 py-3 text-lg text-muted transition-colors hover:bg-sunken hover:text-ink"
      >
        <LogOut className="size-5" strokeWidth={1.75} aria-hidden />
        Log out
      </button>
    </form>
  );
}
