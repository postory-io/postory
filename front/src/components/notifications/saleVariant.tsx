import type { Variant } from "@/components/notifications/notificationVariant";
import type { Notification } from "@/types/notification";

/** The look of a row about plans, credits and payments: none in this edition, which sells neither. */
export function saleVariant(n: Notification, stored: string | null): Variant | null {
  void n;
  void stored;
  return null;
}
