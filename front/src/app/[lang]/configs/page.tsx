import { redirect } from "next/navigation";
import { settingsSearchParams } from "@/components/settings/settingsRoutes";

/** Bookmarks from the former Setup page keep their section and query. */
export default async function ConfigsPage({ searchParams }: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = settingsSearchParams(await searchParams);
  const section = params.get("tab") === "feeds" ? "feeds" : "ai-instructions";
  redirect(`/settings/${section}${params.size ? `?${params}` : ""}`);
}
