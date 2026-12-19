import { LifeBuoy } from "lucide-react";
import { useIntl } from "react-intl";

import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { SUPPORT_EMAIL } from "@/edition/site";

export type HelpKind = string;

/** Who runs this install, when they gave an address (`SUPPORT_EMAIL`). */
export function AccountMenuHelp(_props: { isMobile: boolean; onPick: (kind: HelpKind) => void }) {
  const intl = useIntl();
  if (!SUPPORT_EMAIL) return null;
  return (
    <DropdownMenuItem asChild>
      <a href={`mailto:${SUPPORT_EMAIL}`} className="flex items-center">
        <LifeBuoy className="mr-2 size-4" />
        {intl.formatMessage({ id: "help.contact_support", defaultMessage: "Contact support" })}
      </a>
    </DropdownMenuItem>
  );
}
