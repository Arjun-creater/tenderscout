import { Benefits } from "@/components/auth/Asides";
import { AuthShell, FormHeading } from "@/components/auth/AuthShell";
import { ForgotPasswordForm } from "@/components/auth/forms";

export const metadata = { title: "Reset your password" };

export default function ForgotPasswordPage() {
  return (
    <AuthShell
      headline="Find the government tenders you can actually win"
      aside={<Benefits />}
      footnote="TenderScout recommends. You always make the final decision."
    >
      <FormHeading
        title="Forgot your password?"
        subtitle="Enter your work email and we'll send you a link to set a new one."
      />
      <ForgotPasswordForm />
    </AuthShell>
  );
}
