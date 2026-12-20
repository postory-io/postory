"use client";

import { useEffect, useRef, useState } from "react";

import { newPostChangeSource, notifyPostChanged, onPostChanged } from "@/lib/postChanged";
import type { SessionDetail, SessionPost } from "@/types/session";

/** Each saved post of the board with the state its card shows: its text's and settings' time, its media's count. */
function savedPostStates(posts: readonly SessionPost[]): Map<string, string> {
  return new Map(posts.flatMap((post) => (post.savedDraftId
    ? [[post.savedDraftId, `${post.updatedAt}|${post.mediaRev ?? 0}|${post.archivedAt ?? ""}`] as const] : [])));
}

/**
 * The chat's board and the saved posts behind its cards, kept as one (`lib/postChanged`). A turn over, or an image or
 * video drawn after it, that changed a saved post tells the calendar, the lists, an open post window and other tabs.
 * A change of one made elsewhere re-reads the chat; what that read brings is only noted, never told again, or two
 * chats holding the same post would answer each other for ever.
 */
export function useBoardPostSync(
  session: SessionDetail | null,
  busy: boolean,
  /** Reads the chat again, handing the answer over before it is shown. */
  reread: (onRead: (data: SessionDetail) => void) => unknown,
): void {
  const [source] = useState(newPostChangeSource);
  const knownRef = useRef<{ sessionId: string; states: Map<string, string> } | null>(null);
  /** The read a heard change caused: its news is not ours to tell. */
  const heardRef = useRef<SessionDetail | null>(null);
  /** A turn ran before the chat's first settled read (opened from Home, or reloaded mid-turn). */
  const turnRanRef = useRef(false);

  useEffect(() => {
    // Mid-turn the board moves before the posts are written: told once, at the turn's end.
    if (busy) turnRanRef.current = true;
    if (!session || busy) return;
    const turnRan = turnRanRef.current;
    turnRanRef.current = false;
    const states = savedPostStates(session.posts);
    const known = knownRef.current?.sessionId === session.id ? knownRef.current.states : null;
    knownRef.current = { sessionId: session.id, states };
    if (session === heardRef.current || session.isOwner === false) return;
    if (!known) {
      // Nothing to compare with: what that turn left is told whole.
      if (turnRan) for (const postId of states.keys()) notifyPostChanged({ postId, from: source });
      return;
    }
    for (const [postId, state] of states) {
      if (known.get(postId) !== state) notifyPostChanged({ postId, from: source });
    }
    // A card that left the board with its post (archived, deleted from the chat).
    for (const postId of known.keys()) if (!states.has(postId)) notifyPostChanged({ postId, from: source });
  }, [session, busy, source]);

  const rereadRef = useRef(reread);
  useEffect(() => { rereadRef.current = reread; });
  useEffect(() => onPostChanged(({ postId, from }) => {
    if (from === source || !knownRef.current?.states.has(postId)) return;
    rereadRef.current((data) => { heardRef.current = data; });
  }), [source]);
}
