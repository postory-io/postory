"use client";

import * as SelectPrimitive from "@radix-ui/react-select";
import { Check } from "lucide-react";
import { useIntl } from "react-intl";

import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectTrigger, SelectValue } from "@/components/ui/select";
import { cn } from "@/lib/utils";
import { ELEMENT_CATEGORIES, PHOTO_ONLY_CATEGORIES, type ElementCategory } from "@/types/elements";

import { CATEGORY_ICON, categoryCopy } from "./elementCategories";

/**
 * The category: a dropdown whose options each carry their one line (plan decision 3). An element
 * the user picks it always (a tab or example only starts it); a character adds how its video works.
 */
export function CategoryField({ value, hasVideo, error, onChange }: {
  value: ElementCategory | null;
  /** Its files hold a video: a character, prop or location cannot be picked. */
  hasVideo: boolean;
  error?: string;
  onChange: (value: ElementCategory) => void;
}) {
  const intl = useIntl();
  const chosen = value ? categoryCopy(intl, value) : null;
  const ChosenIcon = value ? CATEGORY_ICON[value] : null;
  return (
    <div className="space-y-2">
      <Label htmlFor="element-category">{intl.formatMessage({ id: "elements.form.category", defaultMessage: "Category" })}</Label>
      <Select value={value ?? ""} onValueChange={(next) => onChange(next as ElementCategory)}>
        <SelectTrigger
          id="element-category"
          className="h-10"
          aria-invalid={error ? true : undefined}
          aria-describedby="element-category-hint"
          data-testid="element-category"
        >
          <SelectValue placeholder={intl.formatMessage({ id: "elements.form.category_placeholder", defaultMessage: "Pick what it is" })}>
            {chosen && ChosenIcon && (
              <span className="flex items-center gap-2">
                <ChosenIcon className="size-4 text-dim" aria-hidden />
                {chosen.label}
              </span>
            )}
          </SelectValue>
        </SelectTrigger>
        <SelectContent side="bottom" avoidCollisions={false} className="max-w-[min(32rem,calc(100vw-2rem))]" data-testid="element-category-options">
          {ELEMENT_CATEGORIES.map((option) => {
            const copy = categoryCopy(intl, option);
            const Icon = CATEGORY_ICON[option];
            const noVideo = hasVideo && PHOTO_ONLY_CATEGORIES.includes(option);
            return (
              <SelectPrimitive.Item
                key={option}
                value={option}
                disabled={noVideo}
                data-testid={`element-category-${option}`}
                className="relative block w-full cursor-pointer select-none rounded-lg py-2.5 pl-3 pr-9 outline-hidden transition-colors focus:bg-spot-text/[0.07] data-[disabled]:pointer-events-none"
              >
                {/* The glyph sits on the name's line; the hint runs under the name. */}
                <span className={cn("flex items-center gap-2.5", noVideo && "opacity-50")}>
                  <Icon className="size-4 shrink-0 text-dim" aria-hidden />
                  <SelectPrimitive.ItemText>
                    <span className="text-sm font-medium leading-5 text-ink">{copy.label}</span>
                  </SelectPrimitive.ItemText>
                  {noVideo && (
                    <span className="rounded-full border border-line2 px-1.5 text-[10.5px] font-medium leading-[18px] text-dim" data-testid="element-category-photos-only">
                      {intl.formatMessage({ id: "elements.category.photos_only", defaultMessage: "Photos only" })}
                    </span>
                  )}
                </span>
                <span className={cn("mt-0.5 block pl-[26px] text-xs leading-snug text-muted-foreground", noVideo && "opacity-50")}>{copy.hint}</span>
                <span className="absolute right-3 top-[12px] flex size-4 items-center justify-center">
                  <SelectPrimitive.ItemIndicator>
                    <Check className="size-4 text-spot-text" aria-hidden />
                  </SelectPrimitive.ItemIndicator>
                </span>
              </SelectPrimitive.Item>
            );
          })}
        </SelectContent>
      </Select>
      <div id="element-category-hint" className="space-y-1">
        {error ? (
          <p className="text-xs text-block-text" role="alert">{error}</p>
        ) : chosen ? (
          <p className="text-xs text-muted-foreground" data-testid="element-category-hint">{chosen.hint}</p>
        ) : null}
        {!error && value === "character" && (
          <p className="text-xs text-muted-foreground" data-testid="element-character-hint">
            {intl.formatMessage({ id: "elements.form.character_video_hint", defaultMessage: "A photo of a real person works too: make their videos with HappyWan. Seedance takes a realistic person only when created from words, not from a photo." })}
          </p>
        )}
      </div>
    </div>
  );
}
