"use client";

import { useContext, useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { failedActionText } from "@/lib/apiErrorText";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/apiError";
import {
  getOllamaSettings, listOllamaModels, saveOllamaSettings, type OllamaModel, type OllamaSettings as Saved,
} from "@/services/localAi";

/** Bytes as people read a model's size ("9.3 GB"). */
function gigabytes(size: number | null): string | null {
  return size ? `${(size / 1e9).toFixed(1)} GB` : null;
}

/**
 * Ollama's part of Local AI, while it is on: the server's address, its models (read from it) and which of them the
 * model menus offer. A key for a server behind auth is the server's environment's (`OLLAMA_API_KEY`), never typed
 * here (`back/local_ai/ollama.py`).
 */
export function OllamaSettings() {
  const intl = useIntl();
  const reloadReferences = useContext(ReferenceDataContext)?.refresh;
  const [saved, setSaved] = useState<Saved | null>(null);
  const [address, setAddress] = useState("");
  const [models, setModels] = useState<OllamaModel[] | null>(null);
  /** The address ``models`` was read from: a list read from another one decides nothing about this one. */
  const [checkedFor, setCheckedFor] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const refusal = (error: unknown, fallback: string): string => {
    const code = error instanceof ApiError ? error.code : null;
    const model = error instanceof ApiError && typeof error.body?.model === "string" ? error.body.model : "";
    switch (code) {
      case "ollama_unavailable":
        return intl.formatMessage({ id: "settings.ollama.unavailable", defaultMessage: "Ollama isn't answering at this address. Start it or check the address." });
      case "ollama_key_refused":
        return intl.formatMessage({ id: "settings.ollama.key_refused", defaultMessage: "The server refused the API key set on this installation." });
      case "ollama_bad_address":
        return intl.formatMessage({ id: "settings.ollama.bad_address", defaultMessage: "Enter an address like http://host.docker.internal:11434." });
      case "ollama_model_missing":
        return intl.formatMessage({ id: "settings.ollama.model_missing", defaultMessage: "{model} isn't on this server." }, { model });
      case "ollama_model_no_tools":
        return intl.formatMessage({ id: "settings.ollama.model_no_tools", defaultMessage: "{model} can't call tools, so it can't run the Postory Agent." }, { model });
      case "ollama_model_name_too_long":
        return intl.formatMessage({ id: "settings.ollama.model_name_too_long", defaultMessage: "{model} has too long a name. Copy it under a shorter one with ollama cp." }, { model });
      default:
        return failedActionText(error, intl, fallback);
    }
  };

  const check = async (url: string) => {
    setChecking(true);
    setProblem(null);
    try {
      const found = await listOllamaModels(url);
      setModels(found);
      setCheckedFor(url);
    } catch (error) {
      setModels(null);
      setCheckedFor(null);
      setProblem(refusal(error, intl.formatMessage({ id: "settings.ollama.check_failed", defaultMessage: "Couldn't read the server's models. Try again." })));
    } finally {
      setChecking(false);
    }
  };

  useEffect(() => {
    let live = true;
    getOllamaSettings().then((settings) => {
      if (!live) return;
      setSaved(settings);
      setAddress(settings.base_url);
      setChosen(settings.models);
      if (settings.state !== null) void check(settings.base_url);
    }, () => {});
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- read once on opening
  }, []);

  // A turned-on model the server no longer has, or can no longer offer (no tools, a name too long), is dropped on
  // saving, as its box shows it: the server refuses to offer one.
  // Only the list read from the address being saved says what can run there.
  const kept = models && checkedFor === address
    ? chosen.filter((name) => models.some((model) => model.name === name && model.tools !== false && model.fits))
    : chosen;

  const save = async () => {
    setSaving(true);
    setProblem(null);
    try {
      const next = await saveOllamaSettings(address, kept);
      setSaved(next);
      setAddress(next.base_url);
      setChosen(next.models);
      await reloadReferences?.();
      toast.success(intl.formatMessage({ id: "settings.ollama.saved", defaultMessage: "Ollama models saved" }));
    } catch (error) {
      setProblem(refusal(error, intl.formatMessage({ id: "settings.ollama.save_failed", defaultMessage: "Couldn't save your Ollama settings. Try again." })));
    } finally {
      setSaving(false);
    }
  };

  if (!saved) return null;
  const toggle = (name: string, on: boolean) => setChosen((now) => (on ? [...now, name] : now.filter((m) => m !== name)));
  const changed = address !== saved.base_url || kept.join("\n") !== saved.models.join("\n");

  return (
    <div className="space-y-3 pt-2" data-testid="ollama-settings">
      <div className="space-y-1.5">
        <label htmlFor="ollama-address" className="block text-sm font-medium">
          {intl.formatMessage({ id: "settings.ollama.address", defaultMessage: "Server address" })}
        </label>
        <div className="flex gap-2 max-sm:flex-wrap">
          <Input id="ollama-address" value={address} placeholder={saved.default_base_url} spellCheck={false} inputMode="url" autoCapitalize="none" autoCorrect="off"
            onChange={(event) => setAddress(event.target.value)} className="min-w-0 flex-1 max-sm:basis-full" />
          <Button variant="outline" size="sm" className="h-9 shrink-0" disabled={checking || !address.trim()} onClick={() => { void check(address); }}>
            {checking
              ? intl.formatMessage({ id: "settings.ollama.checking", defaultMessage: "Checking…" })
              : intl.formatMessage({ id: "settings.ollama.check", defaultMessage: "Check server" })}
          </Button>
        </div>
        {saved.has_key && (
          <p className="text-xs text-muted-foreground">
            {intl.formatMessage({ id: "settings.ollama.key_set", defaultMessage: "API key: set on the server (OLLAMA_API_KEY)" })}
          </p>
        )}
      </div>
      {problem && <p className="text-sm text-wait-text" role="alert">{problem}</p>}
      {models && models.length === 0 && (
        <p className="text-sm text-muted-foreground">
          {intl.formatMessage({ id: "settings.ollama.no_models", defaultMessage: "No models on this server yet. Pull one there first, like: ollama pull qwen3:14b" })}
        </p>
      )}
      {models && models.length > 0 && (
        <fieldset className="space-y-2">
          <legend className="pb-1 text-sm font-medium">
            {intl.formatMessage({ id: "settings.ollama.models", defaultMessage: "Models in your menus" })}
          </legend>
          {models.map((model) => {
            const usable = model.tools !== false && model.fits;
            const id = `ollama-model-${model.name}`;
            const facts = [model.parameters, gigabytes(model.size)].filter(Boolean).join(" · ");
            const note = model.tools === false
              ? intl.formatMessage({ id: "settings.ollama.no_tools", defaultMessage: "No tool support: can't run the Postory Agent" })
              : !model.fits
                ? intl.formatMessage({ id: "settings.ollama.name_too_long", defaultMessage: "Name too long" })
                : model.tools === null
                  ? intl.formatMessage({ id: "settings.ollama.tools_unknown", defaultMessage: "Tool support not reported" })
                  : null;
            return (
              <div key={model.name} className="flex items-start gap-2">
                <Checkbox id={id} className="mt-0.5" disabled={!usable} checked={usable && chosen.includes(model.name)}
                  onCheckedChange={(checked) => toggle(model.name, checked === true)} />
                <label htmlFor={id} className={cn("min-w-0 text-sm", !usable && "text-muted-foreground")}>
                  <span className="font-medium">{model.name}</span>
                  {facts && <span className="text-muted-foreground"> · {facts}</span>}
                  {note && <span className="block text-xs text-muted-foreground">{note}</span>}
                </label>
              </div>
            );
          })}
        </fieldset>
      )}
      {saved.missing.length > 0 && (
        <p className="text-sm text-wait-text">
          {intl.formatMessage({ id: "settings.ollama.missing", defaultMessage: "No longer on the server: {models}" }, { models: saved.missing.join(", ") })}
        </p>
      )}
      <Button size="sm" disabled={saving || !changed || !address.trim()} onClick={() => { void save(); }}>
        {saving
          ? intl.formatMessage({ id: "settings.ollama.saving", defaultMessage: "Saving…" })
          : intl.formatMessage({ id: "settings.ollama.save", defaultMessage: "Save" })}
      </Button>
    </div>
  );
}
