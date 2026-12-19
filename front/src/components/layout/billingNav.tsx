import type { NavItem } from "@/components/layout/app-nav";
import type { UserResponse } from "@/types/auth";

/** The rail's Billing item, right above Settings: none, nothing is sold here. */
export const BILLING_NAV: NavItem | null = null;

/** An entry of the account menu past its own: none. */
export function AccountMenuExtra(props: { user: UserResponse | null }): null {
  void props;
  return null;
}
