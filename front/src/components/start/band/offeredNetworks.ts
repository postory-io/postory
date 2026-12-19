import { NETWORKS, type Network } from "@/components/landing/home/homeData";
import { networksSnapshot, type NetworksCatalog } from "@/lib/networkLimits";

/**
 * The networks this server offers to connect, in the landing's order: those in the catalog
 * (`GET /api/networks`, what Settings → Channels offers), every one until it has loaded.
 * Its own file, so the onboarding posters reach it without the band's copy.
 */
export function offeredNetworks(catalog: NetworksCatalog | null = networksSnapshot()): readonly Network[] {
  const platforms = catalog?.networks.map((network) => network.platform);
  return platforms ? NETWORKS.filter((network) => platforms.includes(network.key)) : NETWORKS;
}
