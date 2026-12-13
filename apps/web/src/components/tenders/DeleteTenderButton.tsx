"use client";

// Only on tenders your company uploaded (TenderView.owned). Deleting removes
// the PDF, its text and embeddings, and every analysis of it, so it asks first.
import { Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui";
import { deleteTender } from "@/lib/api/actions";

export const CONFIRM_DELETE =
  "Delete this upload? Its PDF, extracted text and every analysis of it will be removed. This can't be undone.";

export function DeleteTenderButton({
  tenderId,
  title,
  confirm = (message: string) => window.confirm(message),
}: {
  tenderId: string;
  title: string;
  /** Injected so tests don't need a browser dialog. */
  confirm?: (message: string) => boolean;
}) {
  const router = useRouter();
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    if (!confirm(CONFIRM_DELETE)) return;
    setDeleting(true);
    setError(null);
    try {
      await deleteTender(tenderId);
      router.refresh();
    } catch (e) {
      setError((e as Error).message);
      setDeleting(false);
    }
  }

  return (
    <div className="flex flex-col items-end gap-1">
      <Button
        variant="ghost"
        className="px-3 py-1.5 text-sm"
        disabled={deleting}
        onClick={remove}
        aria-label={`Delete upload: ${title}`}
      >
        <Trash2 className="size-4" aria-hidden />
        {deleting ? "Deleting…" : "Delete upload"}
      </Button>
      {error && (
        <p role="alert" className="max-w-48 text-sm text-bad">
          {error}
        </p>
      )}
    </div>
  );
}
