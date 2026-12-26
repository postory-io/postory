"use client";

import { ShieldX, ShieldAlert, LogOut } from "lucide-react";
import { useIntl } from "react-intl";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/hooks/useAuth";
import type { UserStatusInfo } from "@/contexts/AuthContext";
import { cloudLines } from "@/lib/cloudLines";

interface BannedPageProps {
  statusInfo: UserStatusInfo;
}

export function BannedPage({ statusInfo }: BannedPageProps) {
  const { logout } = useAuth();
  const { formatMessage } = useIntl();
  const isBanned = statusInfo.type === "banned";

  // The chassis: the grid ground, one ruled square panel with a mono status
  // label, a square status tile (block for banned, wait for suspended), the
  // notes as ruled rows, a square log-out.
  return (
    <div
      data-testid="account-restricted"
      data-status={statusInfo.type}
      className="flex min-h-dvh items-center justify-center bg-background app-glow p-4"
    >
      <div className="w-full max-w-md overflow-hidden rounded-[20px] border border-[color:var(--line2)] bg-card shadow-float">
        <div className="flex items-center gap-4 border-b border-[color:var(--line2)] p-6">
          <span
            className={
              isBanned
                ? "inline-flex size-12 shrink-0 items-center justify-center rounded-lg border border-[color:var(--block)] text-[color:var(--block)]"
                : "inline-flex size-12 shrink-0 items-center justify-center rounded-lg border border-[color:var(--wait)] text-wait-text"
            }
          >
            {isBanned ? <ShieldX className="size-6" /> : <ShieldAlert className="size-6" />}
          </span>
          <h1 className="font-display text-2xl font-title leading-tight tracking-[-.03em]">
            {isBanned
              ? formatMessage({ id: "account_restricted.banned", defaultMessage: "Your account has been banned" })
              : formatMessage({ id: "account_restricted.suspended", defaultMessage: "Your account has been suspended" })}
          </h1>
        </div>

        <p data-testid="banned-reason" className="border-b border-[color:var(--line)] break-words px-6 py-5 text-muted-foreground">
          {statusInfo.reason || formatMessage({ id: "account_restricted.no_reason", defaultMessage: "Your account has been restricted." })}
        </p>

        {statusInfo.subscriptionPaused && cloudLines.restrictedSubscriptionPaused && (
          <p className="border-b border-[color:var(--line)] px-6 py-4 text-sm text-muted-foreground">
            {cloudLines.restrictedSubscriptionPaused(formatMessage)}
          </p>
        )}

        <p className="border-b border-[color:var(--line2)] px-6 py-4 text-sm text-muted-foreground">
          {formatMessage({
            id: "account_restricted.mistake",
            defaultMessage: "If you believe this is a mistake, please contact support.",
          })}
        </p>

        <div className="p-6">
          <Button variant="outline" onClick={() => logout()} className="gap-2">
            <LogOut className="size-4" />
            {formatMessage({ id: "account_restricted.log_out", defaultMessage: "Log out" })}
          </Button>
        </div>
      </div>
    </div>
  );
}
