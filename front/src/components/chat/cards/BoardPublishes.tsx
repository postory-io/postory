"use client";

import type { PublishTaskStatus } from "@/services/publish-tasks";
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import type { ActionCard, ChatMessage, SessionPost } from "@/types/session";

import { ReceiptPostPreview } from "./ActionReceiptLine";
import { PublishStatusLine } from "./PublishCards";

/** One board post's Publish now from its own card: no turn answered it, so no reply carries its line. */
export interface BoardPublish {
  post: SessionPost;
  card: ActionCard;
}

const isReply = (message: ChatMessage) => message.type === "agent" || message.type === "post";

/**
 * The Publish now deliveries a post's own card started, under the reply that was the newest
 * when each began — the chat then says what went out, and when the rest goes.
 * One a reply's own `publish_status` card already follows is left to it.
 */
export function boardPublishes(
  posts: readonly SessionPost[], messages: readonly ChatMessage[],
): Map<ChatMessage, BoardPublish[]> {
  const followed = new Set(messages.flatMap((message) => (message.cards ?? [])
    .filter((card) => card.kind === "publish_status")
    .flatMap((card) => [card.postId, card.sessionPostId].flatMap((id) => card.connectionIds.map((account) => `${id}|${account}`)))));
  const replies = messages.filter(isReply);
  const under = new Map<ChatMessage, BoardPublish[]>();
  for (const post of posts) {
    const placement = post.placement;
    const ids = [post.id, post.savedDraftId, post.dbPostId, placement?.postId];
    const byReply = new Map<ChatMessage, NonNullable<typeof placement>["publishes"]>();
    for (const publish of placement?.publishes ?? []) {
      if (ids.some((id) => id && followed.has(`${id}|${publish.connectionId}`))) continue;
      const reply = replies.findLast((message) => Date.parse(message.timestamp) <= Date.parse(publish.at));
      if (reply) byReply.set(reply, [...(byReply.get(reply) ?? []), publish]);
    }
    for (const [reply, publishes = []] of byReply) {
      under.set(reply, [...(under.get(reply) ?? []), {
        post,
        card: {
          kind: "publish_status", action: null, code: null, sessionPostId: post.id,
          postId: placement?.postId ?? post.savedDraftId ?? post.dbPostId,
          scheduledPostIds: [], connectionIds: publishes.map((publish) => publish.connectionId),
          taskIds: publishes.map((publish) => publish.taskId),
          at: null, nextAllowedAt: null, focus: null, rangeFrom: null, rangeTo: null, issues: [], prompt: null,
        },
      }]);
    }
  }
  return under;
}

/** Each such post as its compact card, with its accounts' lines under it. */
export function BoardPublishLines({ publishes, accounts, sessionId, goingPosts, outcomes, canRetry, disabled, onSettled, onOpen }: {
  publishes: readonly BoardPublish[];
  accounts: StudioAccountRef[];
  sessionId?: string;
  /** The board posts going out now, by any of their ids. */
  goingPosts: ReadonlySet<string>;
  /** Read-only: the owner's outcomes (`PublishStatusLine`). */
  outcomes?: readonly PublishTaskStatus[];
  canRetry: boolean;
  disabled?: boolean;
  onSettled: () => void;
  onOpen: (postId: string) => void;
}) {
  return publishes.map(({ post, card }) => (
    <div key={post.id} data-testid="board-publish" className="flex w-full max-w-[88%] flex-col gap-1 py-1">
      {post.post.trim() && <ReceiptPostPreview text={post.post} onOpen={() => onOpen(post.id)} />}
      <PublishStatusLine
        card={card}
        accounts={accounts}
        sessionId={sessionId}
        boardGoing={goingPosts.has(post.id)}
        quietUntilRead
        onSettled={onSettled}
        canRetry={canRetry}
        disabled={disabled}
        onReview={() => onOpen(post.id)}
        outcomes={outcomes}
      />
    </div>
  ));
}
