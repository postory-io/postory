"use client"

/** A publish confirm names no price in this edition: these lines draw nothing. */
export function PublishCostLine(_props: { total: number; testId?: string }) {
  return null
}

export function PublishPriceNote(_props: { total: number | null; failed: boolean; onRetry: () => void }) {
  return null
}

export function DeliveryPlanPriceNote(_props: { total: number | null; failed: boolean; onRetry: () => void }) {
  return null
}
