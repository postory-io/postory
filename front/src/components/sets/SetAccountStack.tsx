"use client";

import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { atHandle } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import type { PostSetAccount } from "@/services/postSets";

const SHOWN = 4;

/** A Set's account as every screen shows one: its avatar with the network's badge; dimmed once disconnected. */
export function SetAccountAvatar({ account, size }: { account: PostSetAccount; size: number }) {
  return (
    <PlatformAvatar
      platform={account.platform}
      avatarUrl={account.avatar_url}
      username={account.handle}
      displayName={account.display_name}
      size={size}
      wrapperClassName={cn(!account.connected && "opacity-50 grayscale")}
    />
  );
}

/** A Set's accounts as a row of avatars (the first four, then "+N"), named for a screen reader. */
export function SetAccountStack({ accounts }: { accounts: PostSetAccount[] }) {
  return (
    <span className="flex shrink-0 items-center gap-1.5">
      <span className="sr-only">{accounts.map((a) => atHandle(a.handle, a.platform, a.display_name)).join(", ")}</span>
      {accounts.slice(0, SHOWN).map((a) => (
        <SetAccountAvatar key={a.connection_id} account={a} size={22} />
      ))}
      {accounts.length > SHOWN && (
        <span className="text-xs tabular-nums text-muted-foreground" aria-hidden="true">+{accounts.length - SHOWN}</span>
      )}
    </span>
  );
}
