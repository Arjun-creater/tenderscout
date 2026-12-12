import { TopBar } from "@/components/shell/TopBar";

export const metadata = { title: "Company profile" };

export default function ProfilePage() {
  return (
    <>
      <TopBar trail="Settings / Company profile" />
      <main className="mx-auto max-w-[90rem] px-10 py-10">
        <h1 className="text-5xl font-bold">Company profile</h1>
        <p className="mt-3 text-muted">Built in step 7e.</p>
      </main>
    </>
  );
}
