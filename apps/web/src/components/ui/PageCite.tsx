import { pdfPageUrl } from "@/lib/api/browser";

/**
 * A citation: "p. 12", linking to that page of the tender PDF. Hovering shows
 * the exact quote the claim rests on, so a person can check it in a second.
 */
export function PageCite({
  tenderId,
  documentId,
  page,
  quote,
  label,
}: {
  tenderId: string;
  documentId: string | null | undefined;
  page: number;
  quote?: string;
  label?: string;
}) {
  const text = label ?? `p. ${page}`;
  if (!documentId) return <span title={quote}>{text}</span>;
  return (
    <a
      href={pdfPageUrl(tenderId, documentId, page)}
      target="_blank"
      rel="noopener noreferrer"
      title={quote ? `“${quote}”` : undefined}
      className="text-accent underline underline-offset-4 hover:text-accent-hover"
    >
      {text}
    </a>
  );
}
