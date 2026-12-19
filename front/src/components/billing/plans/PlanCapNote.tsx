export function PlanCapNote({ full, testId }: { metric: "feeds" | "webhooks" | "elements"; full: string; testId: string }) {
  return <p className="text-xs text-muted-foreground" data-testid={testId}>{full}</p>;
}
