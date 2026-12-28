import { LifeBuoy } from "lucide-react";
import { useIntl } from "react-intl";

import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { RiDiscordFill } from "@/components/ui/reactIconsSubset";
import { DISCORD_URL, SUPPORT_EMAIL } from "@/edition/site";

export type HelpKind = string;

/** Who runs this install, when they gave an address (`SUPPORT_EMAIL`); then the project's Discord. */
export function AccountMenuHelp(_props: { isMobile: boolean; onPick: (kind: HelpKind) => void }) {
  const intl = useIntl();
  return (
    <>
      {SUPPORT_EMAIL && (
        <DropdownMenuItem asChild>
          <a href={`mailto:${SUPPORT_EMAIL}`} className="flex items-center">
            <LifeBuoy className="mr-2 size-4" />
            {intl.formatMessage({ id: "help.contact_support", defaultMessage: "Contact support" })}
          </a>
        </DropdownMenuItem>
      )}
      <DropdownMenuItem asChild>
        <a href={DISCORD_URL} target="_blank" rel="noopener noreferrer" className="flex items-center">
          <RiDiscordFill className="mr-2 size-4" />
          {intl.formatMessage({ id: "help.discord", defaultMessage: "Join our Discord" })}
        </a>
      </DropdownMenuItem>
    </>
  );
}
