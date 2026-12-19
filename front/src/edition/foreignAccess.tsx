/**
 * What a viewer sees of other users' chats and channels: nothing. No one opens another user's chat (every chat
 * is the viewer's own, `SessionDetail.isOwner`) or starts a run on another user's channel.
 */
import type { ReactNode } from "react";
import type { MessageDescriptor } from "react-intl";

import type { SessionDetail } from "@/types/session";

/** Whether the signed-in person may open other users' chats, and read their sources: no one may. */
export function useOpensOthersChats(): boolean {
  return false;
}

/** Drawn in place of the composer under another user's chat. */
export function OthersChatBar(props: { session: SessionDetail }): ReactNode {
  void props;
  return null;
}

/** The header's line under the title of another user's chat. */
export function OthersChatSubtitle(): ReactNode {
  return null;
}

/** The header's action on another user's chat. */
export function OthersChatBack(): ReactNode {
  return null;
}

/** What another user's empty chat says of its first message, which never ran (`limited`: the credit gate refused it). */
export function OthersChatUnsent(props: { limited: boolean }): ReactNode {
  void props;
  return null;
}

/** The Activity tab's names for who started a run on another user's channel (`x_import_runs.trigger`): none. */
export const FOREIGN_RUN_TRIGGERS: Record<string, MessageDescriptor> = {};
