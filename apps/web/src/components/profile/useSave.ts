"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

/**
 * Run a change against the API, then re-render the page's Server Components
 * with fresh data (router.refresh keeps client state such as open forms).
 * Errors, from the form checks or the API, become a message to show.
 */
export function useSave() {
  const router = useRouter();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(change: () => Promise<unknown>): Promise<boolean> {
    setSaving(true);
    setError(null);
    try {
      await change();
      router.refresh();
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setSaving(false);
    }
  }

  return { saving, error, setError, save };
}
