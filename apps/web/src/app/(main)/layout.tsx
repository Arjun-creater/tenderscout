import { Sidebar } from "@/components/shell/Sidebar";

/** Pages with the sidebar: dashboard, tenders, bids. (A route group: "(main)" is not in the URL.) */
export default function MainLayout({ children }: LayoutProps<"/">) {
  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <main className="min-w-0 flex-1 px-12 py-12">{children}</main>
    </div>
  );
}
