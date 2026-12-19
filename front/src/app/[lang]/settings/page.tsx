import { redirect } from "next/navigation";
import { legacySettingsHref, settingsSearchParams } from "@/components/settings/settingsRoutes";

/** Lifecycle letters and old tabs continue to reach their current section. */
export default async function SettingsPage({ searchParams }: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = settingsSearchParams(await searchParams);
  redirect(legacySettingsHref(params) ?? (params.size ? `/settings/general?${params}` : "/settings/general"));
}
