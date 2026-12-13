import { Suspense } from "react";
import { Benefits } from "@/components/auth/Asides";
import { AuthShell, FormHeading } from "@/components/auth/AuthShell";
import { ResetPasswordForm } from "@/components/auth/forms";

export const metadata = { title: "Set a new password" };

export default function ResetPasswordPage() {
  return (
    <AuthShell
      headline="Find the government tenders you can actually win"
      aside={<Benefits />}
      footnote="TenderScout recommends. You always make the final decision."
    >
      <FormHeading
        title="Set a new password"
        subtitle="You'll be logged out everywhere else, then you can log in with the new one."
      />
      {/* The form reads ?token= from the URL: request-time data. */}
      <Suspense>
        <ResetPasswordForm />
      </Suspense>
    </AuthShell>
  );
}
