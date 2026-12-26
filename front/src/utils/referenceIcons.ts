/**
 * Icon mappings for reference data
 * Maps slugs to Lucide icons since icons cannot be stored in database
 */
import type { LucideIcon } from "lucide-react";
import {
  Cpu,
  Brain,
  HeartPulse,
  Megaphone,
  HelpCircle,
  Bitcoin,
  Car,
  Flower2,
  Rocket,
  TrendingUp,
  Gamepad2,
  Briefcase,
  Scale,
  Home,
  Plane,
  GraduationCap,
  UtensilsCrossed,
  Baby,
  Trophy,
  Shirt,
  Tent,
} from "lucide-react";
import type { IconType } from "react-icons";
import {
  GiAmplitude,
  GiBrain,
  RiClaudeLine,
  RiGrokAiLine,
  RiOpenaiFill,
  SiAlibabacloud,
  SiBytedance,
  SiGoogle,
  SiKuaishou,
  SiOllama,
  TbMoonFilled,
} from "@/components/ui/reactIconsSubset";
import { subscriptionProviderOf } from "@/lib/localAi";

// Niche icons by slug
export const nicheIcons: Record<string, LucideIcon> = {
  ai: Brain,
  technology: Cpu,
  "health-fitness": HeartPulse,
  "marketing-smm": Megaphone,
  "crypto-web3": Bitcoin,
  automotive: Car,
  "beauty-personal-care": Flower2,
  "entrepreneurship-startups": Rocket,
  investing: TrendingUp,
  gaming: Gamepad2,
  "career-professional-development": Briefcase,
  "jurisprudence-law": Scale,
  "housing-real-estate": Home,
  "travel-adventure": Plane,
  "education-training": GraduationCap,
  "food-cooking": UtensilsCrossed,
  "parenting-family": Baby,
  sports: Trophy,
  "fashion-style": Shirt,
};

// Fallback icon for unknown slugs
export const fallbackIcon: LucideIcon = HelpCircle;

// Helper to get icon with fallback
export function getNicheIcon(slug: string): LucideIcon {
  return nicheIcons[slug] ?? fallbackIcon;
}

// AI model icons by slug (using react-icons brand icons)
export const aiModelIcons: Record<string, IconType | LucideIcon> = {
  opus: RiClaudeLine,
  sonnet: RiClaudeLine,
  chatgpt: RiOpenaiFill,
  terra: RiOpenaiFill,
  luna: RiOpenaiFill,
  "gemini-pro": SiGoogle,
  "gemini-helium": SiGoogle,
  "gemini-flash": SiGoogle,
  "gemini-flash-3-5": SiGoogle,
  "gemini-flash-lite": SiGoogle,
  "minimax": GiAmplitude,
  "kimi-k": TbMoonFilled,
  grok: RiGrokAiLine,
};

// Vendor inferred from the slug, for rows this file has never heard of. The
// model catalogue lives in the `ai_models` table, so a new model ships as a DB
// row (or a migration) with no FE deploy — and every such row rendered as the
// generic brain until someone remembered to add it above. Order matters only in
// that the first match wins; the exact map still takes precedence.
const aiModelFamilyIcons: [RegExp, IconType | LucideIcon][] = [
  [/^ollama-/, SiOllama],
  [/^(gemini|google|antigravity)/, SiGoogle],
  [/^(claude|opus|sonnet|haiku)/, RiClaudeLine],
  [/^(chatgpt|gpt|openai|codex|o\d)/, RiOpenaiFill],
  [/^(grok|x-ai|xai)/, RiGrokAiLine],
  [/^(kimi|moonshot)/, TbMoonFilled],
  [/^minimax/, GiAmplitude],
];

export function getAiModelIcon(slug: string): IconType | LucideIcon {
  const exact = aiModelIcons[slug];
  if (exact) return exact;
  return aiModelFamilyIcons.find(([pattern]) => pattern.test(slug))?.[1] ?? GiBrain;
}

// An image model's id is "<maker>/<model>" (`back/app/services/images/models.py`).
const imageModelMakerIcons: Record<string, IconType | LucideIcon> = {
  google: SiGoogle,
  openai: RiOpenaiFill,
  "x-ai": RiGrokAiLine,
  "bytedance-seed": SiBytedance,
  "black-forest-labs": Tent,
};

// A video model's, upscaler's or changer's maker, as its catalogue card names it (`maker`,
// `back/app/services/videos/catalog/base.py` MAKERS): the logo, never read from the model's id.
const videoMakerIcons: Record<string, IconType | LucideIcon> = {
  bytedance: SiBytedance,
  "x-ai": RiGrokAiLine,
  "black-forest-labs": Tent,
  kling: SiKuaishou,
  google: SiGoogle,
  openai: RiOpenaiFill,
  alibaba: SiAlibabacloud,
};

/** The mark of a video model's maker (the catalogue's `maker`); null for a maker this file has not heard of. */
export function getVideoMakerIcon(maker: string | null | undefined): IconType | LucideIcon | null {
  return maker ? videoMakerIcons[maker] ?? null : null;
}

// A local subscription provider's mark, by its key (`UserResponse.local_ai_providers`).
const subscriptionProviderIcons: Record<string, IconType> = {
  claude: RiClaudeLine,
  codex: RiOpenaiFill,
  grok: RiGrokAiLine,
  gemini: SiGoogle,
  ollama: SiOllama,
};

/** A local subscription provider's mark; the neutral AI mark for one this file has not heard of. */
export function getSubscriptionProviderIcon(provider: string): IconType {
  return subscriptionProviderIcons[provider] ?? GiBrain;
}

/** The maker's mark of an image or video model; null for a maker this file has not heard of. A local
 * subscription's model (`codex-subscription-image`) takes its provider's mark. */
export function getImageModelIcon(id: string): IconType | LucideIcon | null {
  const provider = subscriptionProviderOf(id);
  if (provider) return getSubscriptionProviderIcon(provider);
  return imageModelMakerIcons[id.split("/")[0]] ?? null;
}
