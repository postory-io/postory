import { apiRequest } from "./api";
import type { NotificationPreferences } from "@/types/notification-preferences";

export async function getNotificationPreferences(): Promise<NotificationPreferences> {
  return apiRequest<NotificationPreferences>("/api/notification-preferences", {
    method: "GET",
  });
}

export async function updateNotificationPreferences(
  data: Partial<NotificationPreferences>
): Promise<NotificationPreferences> {
  return apiRequest<NotificationPreferences>("/api/notification-preferences", {
    method: "PUT",
    body: data,
  });
}
