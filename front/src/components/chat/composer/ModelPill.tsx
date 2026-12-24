"use client";

import { createElement, useState } from "react";
import { ChevronDown } from "lucide-react";
import { useIntl, type MessageDescriptor } from "react-intl";

import type { FormatOption } from "@/components/studio/workspace/types";
import { isSectionModelPickable, useModelMenu } from "@/hooks/useModelMenu";
import type { AIModelItem } from "@/types/reference";
import { useRoomySide } from "@/hooks/useRoomySide";
import { NotReadyDot, PANEL_WIDE_WIDTH, PanelModelColumns, SectionStatusNote, startCommandShownBefore, useApiModelHeading, useSubscriptionTriggerName } from "@/components/chat/modelSections";
import { getAiModelIcon } from "@/utils/referenceIcons";

import { TOOL_PILL } from "./glass";
import { SegmentGroup, SettingsPanel, SettingsSection } from "./settings";

/**
 * When to use each model, by its slug: the maker's own words for it and, for Luna's speed,
 * our measured first drafts. A model without a line shows its name alone.
 */
const MODEL_HINTS: Record<string, MessageDescriptor> = {
  luna: { id: "studio.composer.model_hint_luna", defaultMessage: "Quick posts and small edits" },
  opus: { id: "studio.composer.model_hint_opus", defaultMessage: "Complex ideas and careful edits" },
  sonnet: { id: "studio.composer.model_hint_sonnet", defaultMessage: "Clear, polished everyday posts" },
  chatgpt: { id: "studio.composer.model_hint_chatgpt", defaultMessage: "Creative, high-quality writing" },
  "gemini-pro": { id: "studio.composer.model_hint_gemini_pro", defaultMessage: "Direct tone, strong on long sources" },
  "gemini-helium": { id: "studio.composer.model_hint_gemini_helium", defaultMessage: "Fast and reliable, a balance of speed and quality" },
  grok: { id: "studio.composer.model_hint_grok", defaultMessage: "Works through detailed topics" },
};
const MODEL_MARKS: Record<string, MessageDescriptor> = {
  luna: { id: "studio.composer.model_mark_fastest", defaultMessage: "Fastest" },
};

interface ModelPillProps {
  value: FormatOption | null;
  models: FormatOption[];
  onChange: (model: FormatOption) => void;
  disabled?: boolean;
}

/** The composer's model: its maker's mark and short name; a click lists each model with when to use it. */
export function ModelPill({ value, models, onChange, disabled }: ModelPillProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const [open, setOpen] = useState(false);
  const { ref: triggerRef, side, measure } = useRoomySide();
  // With local subscription sections: the API models, then a section each; else `models` as is.
  const menu = useModelMenu(models);
  const subscription = useSubscriptionTriggerName(menu.labelFor(value?.slug));
  const title = formatMessage({ id: "studio.composer.format_model", defaultMessage: "Model" });
  const apiHeading = useApiModelHeading();
  if (models.length === 0 && menu.sections.length === 0) return null;
  // The subscription sections beside the API models, in a wider panel.
  const columns = menu.models.length > 0 && menu.sections.length > 0;
  const label = value
    ? formatMessage({ id: "studio.composer.model_label", defaultMessage: "Model: {name}" }, { name: subscription?.name ?? value.name })
    : title;
  const pick = (model: FormatOption) => onChange(model);
  const options = (list: readonly FormatOption[]) => list.map((model) => {
    const MakerIcon = getAiModelIcon(model.slug);
    const hint = MODEL_HINTS[model.slug];
    const mark = MODEL_MARKS[model.slug];
    return {
      value: model.slug,
      label: model.name,
      icon: <MakerIcon aria-hidden />,
      ...(hint ? { hint: formatMessage(hint) } : {}),
      ...(mark ? { badge: formatMessage(mark) } : {}),
    };
  });

  const apiModels = menu.models.length > 0 && (
    <SettingsSection label={menu.sections.length > 0 ? apiHeading : title} className="[&_h3]:px-2" data-testid="composer-format-model">
      <SegmentGroup
        variant="row"
        columns={1}
        options={options(menu.models)}
        value={value?.slug ?? null}
        onChange={(slug) => {
          const model = menu.models.find((one) => one.slug === slug);
          if (model) pick(model);
        }}
        onPick={() => setOpen(false)}
      />
    </SettingsSection>
  );
  const sections = menu.sections.map((section, index) => {
    // Each writer's row, named under the header that says the subscription; its line says who writes and assists.
    const option = (model: AIModelItem): FormatOption => ({ slug: model.slug, name: model.name, short: model.name });
    return (
      <SettingsSection
        key={section.key}
        label={section.title}
        className="mt-2 border-t border-line2 pt-2.5 [&_h3]:px-2"
        data-testid={`composer-model-section-${section.key}`}
      >
        {section.models.length > 0 && (
          <SegmentGroup
            variant="row"
            columns={1}
            options={section.models.map((model) => ({
              value: model.slug,
              label: model.menuName ?? model.name,
              icon: createElement(getAiModelIcon(model.slug), { "aria-hidden": true }),
              ...(model.description ? { hint: model.description } : {}),
              disabled: !isSectionModelPickable(section, model),
            }))}
            value={value?.slug ?? null}
            onChange={(slug) => {
              const model = section.models.find((one) => one.slug === slug);
              if (model) pick(option(model));
            }}
            onPick={() => setOpen(false)}
          />
        )}
        <SectionStatusNote section={section} repeated={startCommandShownBefore(menu.sections, index)} />
      </SettingsSection>
    );
  });

  return (
    <SettingsPanel
      title={title}
      tooltip={label}
      open={open}
      onOpenChange={(next) => {
        if (next) measure();
        setOpen(next);
        menu.onOpenChange(next);
      }}
      disabled={disabled}
      align="start"
      side={side}
      className={columns ? `${PANEL_WIDE_WIDTH} px-2 py-3` : "w-[min(calc(100vw-16px),360px)] px-2 py-3"}
      trigger={
        <button
          ref={triggerRef}
          type="button"
          data-testid="composer-model-pill"
          disabled={disabled}
          aria-label={label}
          className={TOOL_PILL}
        >
          {subscription ? (
            <span className="relative flex shrink-0">
              {createElement(getAiModelIcon(value?.slug ?? ""), { className: "size-4 shrink-0", "aria-hidden": true })}
              {!subscription.ready && <NotReadyDot />}
            </span>
          ) : (
            createElement(getAiModelIcon(value?.slug ?? ""), { className: "size-4 shrink-0", "aria-hidden": true })
          )}
          <span className={subscription ? "max-w-56 truncate" : "max-w-36 truncate"}>{subscription?.text ?? value?.short ?? value?.name ?? title}</span>
          <ChevronDown className="size-3.5 shrink-0 text-faint" aria-hidden />
        </button>
      }
    >
      {columns ? <PanelModelColumns models={apiModels} sections={sections} /> : <>{apiModels}{sections}</>}
    </SettingsPanel>
  );
}
