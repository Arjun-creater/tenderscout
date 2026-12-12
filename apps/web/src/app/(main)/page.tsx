export default function DashboardPage() {
  return <Placeholder title="Dashboard" step="7c" />;
}

function Placeholder({ title, step }: { title: string; step: string }) {
  return (
    <div>
      <h1 className="text-5xl font-bold">{title}</h1>
      <p className="mt-3 text-muted">Built in step {step}. See /styleguide for the components.</p>
    </div>
  );
}
