import { About } from "@/components/about/About";

export const metadata = { title: "About" };

/** Inside the (main) route group, so it has the sidebar like every other page. */
export default function AboutPage() {
  return <About />;
}
