"use client"

import { useModelMenu, modelMenuSection, type ModelMenuSection } from "@/hooks/useModelMenu"
import { useIntl } from "react-intl"
import { SectionStatusNote } from "@/components/chat/modelSections"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { useLocalAiProviders } from "@/hooks/useLocalAiProviders"
import { providerOfSource, subscriptionSource } from "@/lib/localAi"
import type { AiSource } from "@/services/assistant"

const NO_MODELS: { slug: string }[] = []

/** The model an Ollama section's edits run on: the first turned-on one the server still has; none → not pickable. */
function serverModel(section: ModelMenuSection) {
  return section.models.find((m) => !m.isDisabled)
}

/** Whether a section can run an edit now: ready, and for Ollama one of its turned-on models still on the server. */
function runnable(section: ModelMenuSection) {
  return section.ready && (section.transport !== "ollama" || serverModel(section) !== undefined)
}

/** The fast model an assistant edit runs on per subscription (`back/local_ai/catalogue.py`'s fast tier): a product
 * name, the same in every language. A provider missing here is offered by its name alone. */
const FAST_MODEL_NAMES: Readonly<Record<string, string>> = {
  claude: "Haiku", codex: "Luna", grok: "Grok 4.7 Build Fast", gemini: "Hydrogen Low",
}

interface AssistantSourceSelectProps {
  value: AiSource
  onChange: (source: AiSource) => void
  disabled: boolean
}

/** Fixed fast models: this chooses execution source, never an arbitrary writer. */
export function AssistantSourceSelect({ value, onChange, disabled }: AssistantSourceSelectProps) {
  const { formatMessage } = useIntl()
  const menu = useModelMenu(NO_MODELS)
  const { nameOf } = useLocalAiProviders()
  const heldProvider = providerOfSource(value)
  // A chat-capable subscription's section lists its chat models; an image-only one has none.
  const chatSections = menu.sections.filter((s) => s.models.length > 0)
  const selected = heldProvider === null ? null
    : chatSections.find((s) => s.key === heldProvider) ?? modelMenuSection(undefined, heldProvider)
  const apiLabel = formatMessage({ id: "composer.assistant.source_api", defaultMessage: "Use API" })
  const label = (provider: string) => {
    const name = nameOf(provider)
    // An Ollama server runs the first turned-on model it still has (`back/local_ai/ollama.py` first_available).
    const section = chatSections.find((s) => s.key === provider)
    if (section?.transport === "ollama") {
      const first = serverModel(section)
      return first
        ? formatMessage({ id: "composer.assistant.source_server", defaultMessage: "Use {name} · {model}" }, { name, model: first.menuName ?? first.name })
        : formatMessage({ id: "composer.assistant.source_server_plain", defaultMessage: "Use {name}" }, { name })
    }
    const model = FAST_MODEL_NAMES[provider]
    return model
      ? formatMessage({ id: "composer.assistant.source_subscription", defaultMessage: "Use {name} subscription · {model}" }, { name, model })
      : formatMessage({ id: "composer.assistant.source_subscription_plain", defaultMessage: "Use {name} subscription" }, { name })
  }
  // Every switched-on subscription is listed; one not ready shows disabled (as Claude did before S1), so the user sees
  // it exists and why it cannot be picked. An unready selection stays held.
  const offered: ModelMenuSection[] = [...chatSections]
  if (selected && !offered.some((s) => s.key === selected.key)) offered.push(selected)
  return (
    <div className="shrink-0 space-y-1.5 pb-2">
      <Select value={value} disabled={disabled} onOpenChange={menu.onOpenChange} onValueChange={(next: AiSource) => onChange(next)}>
        <SelectTrigger size="sm" className="px-2 text-xs md:text-xs" aria-label={formatMessage({ id: "composer.assistant.source_label", defaultMessage: "Assistant source" })}>
          <SelectValue>{heldProvider === null ? apiLabel : label(heldProvider)}</SelectValue>
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="api">{apiLabel}</SelectItem>
          {offered.map((s) => (
            <SelectItem key={s.key} value={subscriptionSource(s.key)} disabled={!runnable(s)}>{label(s.key)}</SelectItem>
          ))}
        </SelectContent>
      </Select>
      {selected && !selected.ready && <SectionStatusNote section={selected} />}
      {selected && selected.ready && !runnable(selected) && (
        <p className="px-2 text-[12.5px] leading-[17px] text-wait-text">
          {formatMessage({ id: "composer.assistant.server_models_gone", defaultMessage: "None of the models you turned on is on your Ollama server. Pull one there or turn on another in Settings." })}
        </p>
      )}
    </div>
  )
}
