"use client";

import Link from "next/link";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";

interface AccountPageNavProps {
  connectionId: string;
  active: "profile" | "data";
  /** The page's action at the row's end. */
  action?: React.ReactNode;
}

export function AccountPageNav({ connectionId, active, action }: AccountPageNavProps) {
  const intl = useIntl();
  return (
    <nav
      aria-label={intl.formatMessage({ id: "connectors.account.pages_label", defaultMessage: "Channel pages" })}
      className="mb-4 flex items-center gap-1 border-b"
    >
      {(
        [
          {
            id: "profile",
            label: intl.formatMessage({ id: "connectors.account.tab_ai_profile", defaultMessage: "Channel settings" }),
            href: `/accounts/${connectionId}`,
          },
          {
            id: "data",
            label: intl.formatMessage({ id: "connectors.account.tab_account_data", defaultMessage: "Channel data" }),
            href: `/accounts/${connectionId}/data`,
          },
        ] as const
      ).map((page) => (
        <Link
          key={page.id}
          href={page.href}
          aria-current={active === page.id ? "page" : undefined}
          className={cn(
            "border-b-2 px-4 py-3 text-sm font-medium transition-colors",
            active === page.id
              ? "border-foreground text-foreground"
              : "border-transparent text-muted-foreground hover:text-foreground",
          )}
        >
          {page.label}
        </Link>
      ))}
      {action && <div className="ml-auto flex shrink-0 items-center pb-1">{action}</div>}
    </nav>
  );
}
