import { apiRequest } from "./api";
import type {
  Notification,
  PaginatedNotifications,
} from "@/types/notification";

interface ListParams {
  page?: number;
  pageSize?: number;
  unreadOnly?: boolean;
}

export async function listNotifications(
  params: ListParams = {}
): Promise<PaginatedNotifications> {
  const search = new URLSearchParams();
  if (params.page !== undefined) search.set("page", String(params.page));
  if (params.pageSize !== undefined)
    search.set("page_size", String(params.pageSize));
  if (params.unreadOnly) search.set("unread_only", "true");
  const qs = search.toString();
  return apiRequest<PaginatedNotifications>(
    `/api/v1/notifications${qs ? `?${qs}` : ""}`,
    { method: "GET" }
  );
}

export async function listRecentNotifications(
  limit = 5
): Promise<Notification[]> {
  return apiRequest<Notification[]>(
    `/api/v1/notifications/recent?limit=${limit}`,
    { method: "GET" }
  );
}

export async function getUnreadNotificationCount(): Promise<number> {
  const res = await apiRequest<{ count: number }>(
    "/api/v1/notifications/unread-count",
    { method: "GET" }
  );
  return res.count;
}

export async function markNotificationsRead(
  ids?: string[] | null
): Promise<number> {
  const res = await apiRequest<{ count: number }>(
    "/api/v1/notifications/mark-read",
    { method: "POST", body: { ids: ids ?? null } }
  );
  return res.count;
}

export async function deleteNotifications(
  ids?: string[] | null
): Promise<number> {
  const res = await apiRequest<{ count: number }>(
    "/api/v1/notifications/delete",
    { method: "POST", body: { ids: ids ?? null } }
  );
  return res.count;
}
