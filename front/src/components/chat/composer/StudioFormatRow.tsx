"use client";

import { useMemo } from "react";
import { useIntl } from "react-intl";

import { CUT_OPTIONS, CUT_OPTION_LABELS } from "@/config/quickActions";
import type { FormatOption, StudioFormatChoices, StudioFormatValue } from "@/components/studio/workspace/types";
import { useNetworks } from "@/contexts/NetworksContext";
import { isPickableModel, type ChatInputActions, type ChatInputState } from "@/hooks/useChatInputState";
import { isAvailableNetwork } from "@/lib/networkLimits";
import type { ConnectorResponse } from "@/types/connector";
import type { AllReferences, DropdownOption } from "@/types/reference";

import { chatMaxChars, lengthOptionsFor } from "../quickActions/lengthOptions";
import { AccountStackPicker } from "./AccountStackPicker";
import { FormatPill } from "./FormatPill";
import { ModelPill } from "./ModelPill";

/** How many languages one turn writes in (the old language dropdown's cap). */
const MAX_LANGUAGES = 5;

/** What the row reads: the chat composer's state. */
export type FormatRowState = Pick<
  ChatInputState,
  "selectedConnectionIds" | "selectedPostType" | "selectedLength" | "selectedLanguages" | "selectedModel"
>;
/** What the row sets, the same way. */
export type FormatRowActions = Pick<
  ChatInputActions,
  "setSelectedConnectionIds" | "setSelectedPostType" | "setSelectedLength" | "setSelectedLanguages" | "setSelectedModel" | "keepOneAccount"
>;

export interface StudioFormatRowProps {
  state: FormatRowState;
  actions: FormatRowActions;
  referenceData: AllReferences;
  connectors?: ConnectorResponse[];
  disabled?: boolean;
  /** The fields set here (default all four): the Post assistant start shows language and model. */
  formatFields?: Array<keyof StudioFormatValue>;
}

/** The pill's word for a model: its name without the maker ("Sonnet 5.6"). */
const modelShort = (name: string) => name.replace(/^(Claude|Google|OpenAI|xAI)\s+/i, "");
const toDropdown = (option: FormatOption | null): DropdownOption | null =>
  option ? { slug: option.slug, name: option.name } : null;

/** The pill's choices from the reference data, its words the composer's own. */
export function useFormatChoices(referenceData: AllReferences): StudioFormatChoices {
  const intl = useIntl();
  return useMemo<StudioFormatChoices>(() => {
    const toModel = (m: { slug: string; name: string }) => ({ slug: m.slug, name: m.name, short: modelShort(m.name) });
    const held = referenceData.aiModels.filter((m) => !!m.section && !isPickableModel(m)).map(toModel);
    return {
      postTypes: referenceData.postTypes.map((t) => ({ slug: t.slug, name: t.name })),
      lengths: CUT_OPTIONS.map((o) => ({
        slug: o.value,
        name: CUT_OPTION_LABELS[o.value] ? intl.formatMessage(CUT_OPTION_LABELS[o.value]) : o.label,
        short: o.value,
      })),
      languages: referenceData.translations.map((l) => ({ slug: l.slug, name: l.name, short: l.slug.toUpperCase() })),
      models: referenceData.aiModels.filter(isPickableModel).map(toModel),
      // A held subscription model off the list still shows as itself (formatRowValue).
      ...(held.length > 0 ? { heldModels: held } : {}),
    };
  }, [referenceData, intl]);
}

/** A composer's format as the pill's value, over its choices. */
export function formatRowValue(
  listed: StudioFormatChoices,
  state: Pick<FormatRowState, "selectedPostType" | "selectedLength" | "selectedLanguages" | "selectedModel">,
): { choices: StudioFormatChoices; value: StudioFormatValue; selectedLanguages: FormatOption[] } {
  let choices = listed;
  // A length off the list (a restored chat's) still shows (and clears) as itself.
  const ownLength = state.selectedLength && !choices.lengths.some((o) => o.slug === state.selectedLength)
    ? { slug: state.selectedLength, name: state.selectedLength, short: state.selectedLength }
    : null;
  if (ownLength) choices = { ...choices, lengths: [...choices.lengths, ownLength] };
  const find = (options: FormatOption[], slug: string | null | undefined) =>
    (slug ? options.find((o) => o.slug === slug) : undefined) ?? null;
  const selectedLanguages = state.selectedLanguages
    .map((l) => find(choices.languages, l.slug))
    .filter((l): l is FormatOption => !!l);
  const value: StudioFormatValue = {
    postType: find(choices.postTypes, state.selectedPostType?.slug),
    length: find(choices.lengths, state.selectedLength),
    language: selectedLanguages[0] ?? null,
    model: find(choices.models, state.selectedModel?.slug) ?? find(choices.heldModels ?? [], state.selectedModel?.slug),
  };
  return { choices, value, selectedLanguages };
}

/**
 * The Studio composer's row under the text ("UI/UX"): the chat's account
 * stack (several, up to five, the main one first), the format pill — post type,
 * length, language(s) — and the model's own pill, over the composer's own state.
 */
export function StudioFormatRow({ state, actions, referenceData, connectors = [], disabled, formatFields }: StudioFormatRowProps) {
  // Subscribed, so an account on a network closed to the user (a preview network
  // after their access ended) leaves the picker once the catalog says so.
  useNetworks();
  const accounts = connectors.filter((c) => isAvailableNetwork(c.platform));
  const all = useFormatChoices(referenceData);
  // Lengths past what the chat's accounts take are not offered (1,000 on an X post).
  const fit = lengthOptionsFor(chatMaxChars(accounts, state.selectedConnectionIds));
  const listed = { ...all, lengths: all.lengths.filter((o) => fit.some((f) => f.value === o.slug)) };
  const { choices, value, selectedLanguages } = formatRowValue(listed, state);

  const onChange = (next: StudioFormatValue) => {
    if (next.postType?.slug !== value.postType?.slug) actions.setSelectedPostType(toDropdown(next.postType));
    if (next.length?.slug !== value.length?.slug) actions.setSelectedLength(next.length?.slug ?? null);
  };

  return (
    <div className="flex shrink-0 items-center gap-1 sm:gap-1.5" data-testid="composer-format-row">
      {accounts.length > 0 && (
        <AccountStackPicker
          accounts={accounts}
          selectedIds={state.selectedConnectionIds}
          onChange={actions.setSelectedConnectionIds}
          keepOne={actions.keepOneAccount}
          disabled={disabled}
        />
      )}
      <FormatPill
        value={value}
        choices={choices}
        onChange={onChange}
        disabled={disabled}
        fields={formatFields}
        languages={{
          selected: selectedLanguages,
          max: MAX_LANGUAGES,
          onToggle: (option) => actions.setSelectedLanguages((prev) =>
            prev.some((l) => l.slug === option.slug)
              ? prev.filter((l) => l.slug !== option.slug)
              : prev.length >= MAX_LANGUAGES ? prev : [...prev, { slug: option.slug, name: option.name }]),
          onClear: () => actions.setSelectedLanguages([]),
        }}
      />
      {(!formatFields || formatFields.includes("model")) && (
        <ModelPill
          value={value.model}
          models={choices.models}
          // A model chosen here is the user's pick, unlike the composer's default.
          onChange={(model) => { if (model.slug !== value.model?.slug) actions.setSelectedModel({ slug: model.slug, name: model.name, picked: true }); }}
          disabled={disabled}
        />
      )}
    </div>
  );
}
