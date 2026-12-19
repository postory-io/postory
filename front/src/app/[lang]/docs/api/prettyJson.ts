/** The docs' JSON as a person writes it — client-safe (no contract import). */

/** JSON on one line with a space after `,` and `:` — strings left exactly as JSON writes them. */
export function inlineJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(inlineJson).join(", ")}]`;
  if (value && typeof value === "object") {
    return `{${Object.entries(value)
      .map(([key, item]) => `${JSON.stringify(key)}: ${inlineJson(item)}`)
      .join(", ")}}`;
  }
  return JSON.stringify(value);
}

/** Indented JSON that keeps a short array or object on one line, as a person writes it. */
export function prettyJson(value: unknown, indent = 0, width = 72, offset = indent): string {
  const line = inlineJson(value);
  if (offset + line.length <= width || value === null || typeof value !== "object") return line;
  const pad = " ".repeat(indent + 2);
  const close = " ".repeat(indent);
  if (Array.isArray(value)) {
    if (!value.length) return "[]";
    return `[\n${value.map((item) => pad + prettyJson(item, indent + 2, width)).join(",\n")}\n${close}]`;
  }
  const entries = Object.entries(value);
  if (!entries.length) return "{}";
  return `{\n${entries
    .map(([key, item]) => `${pad}${JSON.stringify(key)}: ${prettyJson(item, indent + 2, width, indent + 2 + JSON.stringify(key).length + 2)}`)
    .join(",\n")}\n${close}}`;
}
