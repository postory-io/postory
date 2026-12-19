"use client";

import { AnalyticsView } from "@/components/analytics/AnalyticsView";
import { useAnalytics } from "@/components/analytics/useAnalytics";

export default function AnalyticsPage() {
  const state = useAnalytics();
  return <AnalyticsView state={state} />;
}
