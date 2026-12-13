import { SignupSteps } from "@/components/auth/Asides";
import { AuthShell, FormHeading } from "@/components/auth/AuthShell";
import { SignupForm } from "@/components/auth/forms";

export const metadata = { title: "Create your account" };

export default function SignupPage() {
  return (
    <AuthShell
      headline="Set up once. Get matched tenders every morning."
      aside={<SignupSteps current={1} />}
      footnote="Your documents are only used to check tenders for your company."
    >
      <FormHeading
        title="Create your account"
        subtitle="Next, you'll add your company details so we can find tenders that fit."
      />
      <SignupForm />
    </AuthShell>
  );
}
