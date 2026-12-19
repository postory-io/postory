export type PlanMetric = string;

const NO_GATE = {
  upgradeFor: (_metric: PlanMetric): string | null => null,
  openUpgrade: (_metric: PlanMetric): boolean => false,
};

/** Every feature is on. */
export function usePlanGate(): typeof NO_GATE {
  return NO_GATE;
}
