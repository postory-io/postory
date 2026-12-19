"use client";

import { useId, useState } from "react";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { apiErrorText } from "@/lib/apiErrorText";
import { ApiError } from "@/services/api";
import { SET_NAME_MAX } from "@/services/postSets";

interface SetNameDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** "save": a new Set from the post (a name taken offers to replace it); "rename": an existing one's name. */
  mode: "save" | "rename";
  initialName?: string;
  /** "save": a channel of the post has a text of its own, which a Set does not keep. */
  ownTexts?: boolean;
  /** Throws the API's refusal; `replace` only after the user chose to replace the Set of that name. */
  onSubmit: (name: string, replace: boolean) => Promise<void>;
}

/** The one name field of a Set, for "Save as set" in the composer and Rename in Settings → Sets. */
export function SetNameDialog({ open, onOpenChange, mode, initialName = "", ownTexts = false, onSubmit }: SetNameDialogProps) {
  const intl = useIntl();
  const nameId = useId();
  const errorId = useId();
  const [name, setName] = useState(initialName);
  const [error, setError] = useState<string | null>(null);
  const [taken, setTaken] = useState(false);
  const [busy, setBusy] = useState(false);

  const reset = (next: boolean) => {
    if (busy) return;
    if (next) setName(initialName);
    setError(null);
    setTaken(false);
    onOpenChange(next);
  };

  const submit = async (replace: boolean) => {
    const clean = name.trim();
    if (!clean) {
      setError(intl.formatMessage({ id: "sets.name.required", defaultMessage: "Enter a name for the set." }));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onSubmit(clean, replace);
      setTaken(false);
      onOpenChange(false);
    } catch (err) {
      const isTaken = err instanceof ApiError && err.code === "set_name_taken";
      setTaken(isTaken && mode === "save");
      setError(isTaken
        ? intl.formatMessage({ id: "sets.name.taken", defaultMessage: "You already have a set with this name." })
        : apiErrorText(err, intl) ?? intl.formatMessage({ id: "sets.save_failed", defaultMessage: "Couldn’t save the set. Try again." }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={reset}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>
            {mode === "save"
              ? intl.formatMessage({ id: "sets.save.title", defaultMessage: "Save as set" })
              : intl.formatMessage({ id: "sets.rename.title", defaultMessage: "Rename set" })}
          </DialogTitle>
          {mode === "save" && (
            <DialogDescription>
              {intl.formatMessage({
                id: "sets.save.description",
                defaultMessage: "Keeps this post’s accounts and their settings, its text, first comment and tags, to start new posts from.",
              })}
              {ownTexts && <> {intl.formatMessage({ id: "sets.save.own_texts", defaultMessage: "A channel’s own text isn’t kept: new posts start with the text for all channels." })}</>}
            </DialogDescription>
          )}
        </DialogHeader>
        <form
          className="grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void submit(false);
          }}
        >
          <label htmlFor={nameId} className="grid gap-1.5 text-sm">
            {intl.formatMessage({ id: "sets.name.label", defaultMessage: "Set name" })}
            <Input
              id={nameId}
              autoFocus
              maxLength={SET_NAME_MAX}
              value={name}
              onChange={(event) => {
                setName(event.target.value);
                setTaken(false);
              }}
              disabled={busy}
              aria-invalid={!!error}
              aria-describedby={error ? errorId : undefined}
              data-testid="set-name-input"
            />
          </label>
          {error && <p id={errorId} role="alert" className="text-sm text-danger">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => reset(false)} disabled={busy}>
              {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
            </Button>
            {taken ? (
              <Button type="button" variant="destructive" onClick={() => void submit(true)} disabled={busy} data-testid="set-replace">
                {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
                {intl.formatMessage({ id: "sets.name.replace", defaultMessage: "Replace it" })}
              </Button>
            ) : (
              <Button type="submit" disabled={busy} data-testid="set-name-save">
                {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
                {mode === "save"
                  ? intl.formatMessage({ id: "sets.save.submit", defaultMessage: "Save set" })
                  : intl.formatMessage({ id: "sets.rename.submit", defaultMessage: "Save name" })}
              </Button>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
