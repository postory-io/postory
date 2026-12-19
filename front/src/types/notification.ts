/** The kinds a row names; an edition may write more of its own (the open string). */
export type NotificationType =
  | "scheduled_reminder"
  | "post_failed"
  | "auto_run_issue"
  | "mcp_approval_pending"
  | "webhook_turned_off"
  | (string & {});

export interface Notification {
  id: string;
  type: NotificationType;
  title: string;
  body: string | null;
  data: Record<string, unknown> | null;
  read_at: string | null;
  created_at: string;
}

export interface PaginatedNotifications {
  items: Notification[];
  total: number;
  unread_count: number;
  page: number;
  page_size: number;
  has_more: boolean;
}

/** Payload for a ``scheduled_reminder`` notification — a reminder-mode
 *  scheduled post that passed its time without being published. */
export interface ScheduledReminderData {
  scheduled_post_id: string;
  post_id: string;
  social_connection_id: string | null;
  social_connection_platform: string | null;
  social_connection_username: string | null;
  scheduled_at: string;
}

export const NOTIFICATIONS_CHANGED_EVENT = "postory:notifications-changed";
