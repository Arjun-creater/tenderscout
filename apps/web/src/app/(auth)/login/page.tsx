import { Suspense } from "react";
import { Benefits } from "@/components/auth/Asides";
import { AuthShell, FormHeading } from "@/components/auth/AuthShell";
import { LoginForm, TryDemo } from "@/components/auth/forms";

export const metadata = { title: "Log in" };

export default function LoginPage() {
  return (
    <AuthShell
      headline="Find the government tenders you can actually win"
      aside={<Benefits />}
      footnote="TenderScout recommends. You always make the final decision."
    >
      <FormHeading title="Welcome back" subtitle="Log in to see today's matched tenders." />
      <div className="mb-8">
        <TryDemo />
      </div>
      {/* The form reads ?next= and ?reset= from the URL: request-time data. */}
      <Suspense>
        <LoginForm />
      </Suspense>
    </AuthShell>
  );
}
