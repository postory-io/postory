/**
 * Small shared shapes that do not deserve a module each: notifications,
 * onboarding, publish tasks.
 *
 * The notification TYPES are read from `back/contracts/notification_types.json`
 * so a new backend type cannot silently render as an unhandled default.
 */
import type {
  Notification,
  NotificationType,
  PaginatedNotifications,
} from "@/types/notification";
import type { OnboardingItem, OnboardingStatusResponse } from "@/types/onboarding";

import { backendIso, AT_DATE } from "../support/time";
import { uuid } from "../support/ids";
import { readContractOr } from "../support/backend";

/**
 * The backend's own notification type list. Empty when `back/` is not mounted
 * (the `front` container) — a parity assertion must guard with
 * `describeCrossStack` rather than trust an empty list.
 */
export function notificationTypes(): string[] {
  const raw = readContractOr<string[] | Record<string, unknown>>("notification_types", []);
  return Array.isArray(raw) ? raw : Object.keys(raw);
}

export function notificationFixture(
  type: NotificationType = "post_failed",
  overrides: Partial<Notification> = {},
): Notification {
  return {
    id: uuid(),
    type,
    title: "A post failed to publish",
    body: "Your post to @tester failed — open it to retry.",
    data: null,
    read_at: null,
    created_at: backendIso(AT_DATE),
    ...overrides,
  };
}

export const readNotification = (type: NotificationType = "post_failed", o: Partial<Notification> = {}) =>
  notificationFixture(type, { read_at: backendIso(AT_DATE), ...o });

export function paginatedNotifications(
  items: Notification[] = [notificationFixture()],
  overrides: Partial<PaginatedNotifications> = {},
): PaginatedNotifications {
  return {
    items,
    total: items.length,
    unread_count: items.filter((n) => n.read_at === null).length,
    page: 1,
    page_size: 20,
    has_more: false,
    ...overrides,
  };
}

/* ------------------------------------------------------------------ *
 * Onboarding
 * ------------------------------------------------------------------ */

// The real backend checklist keys, in order (app/services/onboarding.py
// ONBOARDING_ITEMS): Home's three counted setup steps.
const ONBOARDING_KEYS = [
  "connect_account",
  "first_post",
  "connect_ai",
] as const;

// The paid step is priced, and the price arrives as data (see
// types/onboarding.ts) from back/app/plans.py.
const ONBOARDING_COSTS: Record<string, number> = {
};

export function onboardingItem(key: string, overrides: Partial<OnboardingItem> = {}): OnboardingItem {
  return {
    key,
    done: false,
    skipped: false,
    label: key.replace(/_/g, " "),
    description: `Do the ${key.replace(/_/g, " ")} step`,
    action_type: "navigate",
    action_target: "/app",
    cta: "Go",
    cost: ONBOARDING_COSTS[key] ?? null,
    cost_from: false,
    ...overrides,
  };
}

/** Every item, none done — the "fresh account" state. */
export function onboardingStatusFixture(
  overrides: Partial<OnboardingStatusResponse> = {},
): OnboardingStatusResponse {
  const items = ONBOARDING_KEYS.map((k) => onboardingItem(k));
  return {
    completed: false,
    items,
    completed_count: 0,
    skipped_count: 0,
    total: items.length,
    ...overrides,
  };
}

export function completedOnboarding(): OnboardingStatusResponse {
  const items = ONBOARDING_KEYS.map((k) => onboardingItem(k, { done: true }));
  return {
    completed: true,
    items,
    completed_count: items.length,
    skipped_count: 0,
    total: items.length,
  };
}

/* ------------------------------------------------------------------ *
 * Publish tasks (the async publish pipeline)
 * ------------------------------------------------------------------ */

export interface PublishTaskLike {
  id: string;
  status: "pending" | "publishing" | "success" | "failed";
  platform: string;
  social_connection_id: string;
  post_id: string | null;
  error: string | null;
  platform_post_url: string | null;
  created_at: string;
  updated_at: string;
}

export function publishTask(overrides: Partial<PublishTaskLike> = {}): PublishTaskLike {
  return {
    id: uuid(),
    status: "pending",
    platform: "x",
    social_connection_id: uuid(),
    post_id: uuid(),
    error: null,
    platform_post_url: null,
    created_at: backendIso(AT_DATE),
    updated_at: backendIso(AT_DATE),
    ...overrides,
  };
}

export const succeededPublishTask = (o: Partial<PublishTaskLike> = {}) =>
  publishTask({
    status: "success",
    platform_post_url: "https://x.com/tester/status/1234567890",
    ...o,
  });

export const failedPublishTask = (error = "Platform rejected the post", o: Partial<PublishTaskLike> = {}) =>
  publishTask({ status: "failed", error, ...o });
