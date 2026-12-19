/**
 * `/docs/api`'s data, read from the contract — never a hand-kept route list.
 *
 * `content/api/openapi.v1.json` is `back/openapi.v1.json` (what
 * `GET /api/v1/openapi.json` serves) and `reference.json` carries what the
 * contract does not: each operation's scope and rate class, the rate limits
 * and every problem+json `code`. Both are generated from the back end's
 * contract, never edited by hand.
 *
 * Pure: the reference pages render what this module returns — each
 * operation's parameters, body fields (refs resolved, one nested level
 * expanded), a curl request (a minimal body from the required fields, or the
 * hand-written one in `apiExamples.BODY_EXAMPLES`), a response shaped from the
 * success schema and the statuses the contract lists.
 */
import { SALE_ONLY_ERRORS } from "@/content/api/editionDocs";
import openapiJson from "@/content/api/openapi.v1.json";
import referenceJson from "@/content/api/reference.json";

import { inlineJson, prettyJson } from "./prettyJson";
import { API_ORIGIN, BODY_EXAMPLES, KEY_ENV, RESPONSE_EXAMPLES, placeholder } from "./apiExamples";

export type Schema = {
  $ref?: string;
  type?: string;
  enum?: unknown[];
  const?: unknown;
  anyOf?: Schema[];
  items?: Schema;
  properties?: Record<string, Schema>;
  required?: string[];
  title?: string;
  description?: string;
  default?: unknown;
  example?: unknown;
  examples?: unknown[];
  format?: string;
  minItems?: number;
  maxItems?: number;
  minLength?: number;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
};

type Parameter = { name: string; in: string; required?: boolean; description?: string; schema?: Schema };
type Response = { description?: string; content?: Record<string, { schema?: Schema }> };

type Operation = {
  description?: string;
  tags?: string[];
  parameters?: Parameter[];
  requestBody?: { content?: Record<string, { schema?: Schema }> };
  responses?: Record<string, Response>;
  "x-postory-operation"?: string;
};

export type OpenApi = {
  info: { title: string; version: string };
  paths: Record<string, Record<string, Operation>>;
  components: { schemas: Record<string, Schema> };
};

export type Reference = {
  problem_type_base: string;
  operations: Record<string, { scope: string; rate_class: string }>;
  rate_limits: Record<string, { per: string; limit: number }[]>;
  errors: { code: string; status: number }[];
};

/** What a field's schema says beyond its type, for the reader to word. */
export type FieldFacts = {
  /** JSON of the default, when the schema has one. */
  default?: string;
  minItems?: number;
  maxItems?: number;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
};

export type ApiParam = {
  name: string;
  where: string;
  type: string;
  required: boolean;
  description: string;
  facts: FieldFacts;
};

/** A body field; a nested one is named by its path (`parts[].text`) at `depth` 1+. */
export type ApiBodyField = {
  name: string;
  type: string;
  required: boolean;
  description: string;
  depth: number;
  facts: FieldFacts;
};

export type ApiStatus = { status: string; description: string };

export type ApiOperation = {
  /** The anchor every old link uses: `${method}-${path}`, slugged. */
  id: string;
  method: string;
  path: string;
  tag: string;
  operation: string;
  description: string;
  scope: string;
  rateClass: string;
  success: string;
  params: ApiParam[];
  body: ApiBodyField[];
  /** The other statuses the contract lists (a 202, every error), in order. */
  statuses: ApiStatus[];
  requestExample: string;
  /** JSON of the success answer's shape, or null when the contract gives none. */
  responseExample: string | null;
};

const OPENAPI = openapiJson as unknown as OpenApi;
export const REFERENCE = referenceJson as unknown as Reference;
export const OPENAPI_PATH = "/api/v1/openapi.json";
const METHOD_ORDER = ["get", "post", "patch", "put", "delete"];
const MAX_DEPTH = 2;

function refName(ref: string): string {
  return ref.split("/").pop() ?? ref;
}

function deref(schema: Schema | undefined, doc: OpenApi): Schema | undefined {
  return schema?.$ref ? doc.components.schemas[refName(schema.$ref)] : schema;
}

/** The schema without its `null` branch: `anyOf [X, null]` is X. */
function nonNull(schema: Schema): Schema {
  if (!schema.anyOf) return schema;
  const kinds = schema.anyOf.filter((s) => s.type !== "null");
  return kinds.length === 1 ? kinds[0] : schema;
}

/** A schema as a short type: `string`, `"draft" | "now"`, `NewPart[]`. */
export function typeOf(schema: Schema | undefined): string {
  if (!schema) return "any";
  if (schema.$ref) return refName(schema.$ref);
  if (schema.anyOf) {
    const kinds = schema.anyOf.filter((s) => s.type !== "null").map(typeOf);
    return kinds.length ? kinds.join(" | ") : "null";
  }
  if (schema.enum) return schema.enum.map((v) => JSON.stringify(v)).join(" | ");
  if (schema.type === "array") return `${typeOf(schema.items)}[]`;
  return schema.type ?? "object";
}

function factsOf(schema: Schema): FieldFacts {
  const inner = nonNull(schema);
  const facts: FieldFacts = {};
  if (schema.default !== undefined && schema.default !== null) facts.default = JSON.stringify(schema.default);
  if (inner.minItems !== undefined) facts.minItems = inner.minItems;
  if (inner.maxItems !== undefined) facts.maxItems = inner.maxItems;
  if (inner.maxLength !== undefined) facts.maxLength = inner.maxLength;
  if (inner.minimum !== undefined) facts.minimum = inner.minimum;
  if (inner.maximum !== undefined) facts.maximum = inner.maximum;
  return facts;
}

/** The contract's prose: `` ``x`` `` (docstrings) read as `` `x` ``, wrapped lines joined. */
export function cleanText(text: string | undefined): string {
  return (text ?? "")
    .replace(/``/g, "`")
    .split(/\n\s*\n/)
    .map((para) => para.replace(/\s*\n\s*/g, " ").trim())
    .filter(Boolean)
    .join("\n\n");
}

/** The object a field holds (itself, beside null, or an array's item), to expand. */
function nested(schema: Schema, doc: OpenApi): { schema: Schema; suffix: string } | undefined {
  const inner = nonNull(schema);
  const obj = deref(inner, doc);
  if (obj?.properties) return { schema: obj, suffix: "." };
  if (inner.type === "array" && inner.items) {
    const item = deref(inner.items, doc);
    if (item?.properties) return { schema: item, suffix: "[]." };
  }
  return undefined;
}

function bodyRows(schema: Schema | undefined, doc: OpenApi, prefix = "", depth = 0): ApiBodyField[] {
  const resolved = deref(schema, doc);
  if (!resolved?.properties) return [];
  const required = new Set(resolved.required ?? []);
  return Object.entries(resolved.properties).flatMap(([name, field]) => {
    const row: ApiBodyField = {
      name: `${prefix}${name}`,
      type: typeOf(field),
      required: required.has(name),
      description: cleanText(field.description ?? nonNull(field).description),
      depth,
      facts: factsOf(field),
    };
    const child = depth < MAX_DEPTH ? nested(field, doc) : undefined;
    return child ? [row, ...bodyRows(child.schema, doc, `${row.name}${child.suffix}`, depth + 1)] : [row];
  });
}

type ExampleMode = "request" | "response";

/** A JSON value for `schema`: its own example, default or enum first, else a typed placeholder. */
export function exampleOf(schema: Schema | undefined, doc: OpenApi, name: string, mode: ExampleMode, depth = 0): unknown {
  if (!schema) return undefined;
  if (schema.example !== undefined) return schema.example;
  if (schema.examples?.length) return schema.examples[0];
  if (schema.$ref) return exampleOf(deref(schema, doc), doc, name, mode, depth);
  if (schema.const !== undefined) return schema.const;
  if (schema.default !== undefined && schema.default !== null) return schema.default;
  if (schema.anyOf) {
    const branch = schema.anyOf.find((s) => s.type !== "null") ?? schema.anyOf[0];
    return exampleOf(branch, doc, name, mode, depth);
  }
  if (schema.enum?.length) return schema.enum[0];
  switch (schema.type) {
    case "string":
      return schema.format === "date-time" ? "2026-12-01T09:00:00Z" : placeholder(name);
    case "integer":
    case "number":
      if (mode === "response") return 0;
      return schema.minimum ?? (schema.exclusiveMinimum !== undefined ? schema.exclusiveMinimum + 1 : 1);
    case "boolean":
      return mode === "response";
    case "array": {
      // An array of what the contract does not describe is left out, never `[{}]`.
      const item = depth > 3 ? undefined : exampleOf(schema.items, doc, name, mode, depth + 1);
      return item === undefined ? undefined : [item];
    }
    default: {
      // A free-form object (no properties) is left out, never `{}`.
      if (!schema.properties || depth > 3) return undefined;
      const required = new Set(schema.required ?? []);
      const keys = Object.keys(schema.properties).filter((key) => mode === "response" || required.has(key));
      // A body with no required field shows its first one, so the example says something.
      const shown = keys.length || mode === "response" || depth > 0 ? keys : Object.keys(schema.properties).slice(0, 1);
      const entries = shown
        .map((key) => [key, exampleOf(schema.properties![key], doc, key, mode, depth + 1)] as const)
        .filter(([, value]) => value !== undefined);
      return entries.length ? Object.fromEntries(entries) : undefined;
    }
  }
}

/** The body as curl's `-d` argument, indented under it. */
function bodyArgument(body: unknown): string {
  const json = prettyJson(body, 0, 68).replace(/\n/g, "\n  ");
  return `'${json.replace(/'/g, "'\\''")}'`;
}

/** The operation as a curl call: placeholders for path and required query parameters. */
export function curlExample(method: string, path: string, params: Parameter[], body: unknown | undefined): string {
  const query = params
    .filter((p) => p.in === "query" && p.required)
    .map((p) => `${p.name}=${placeholder(p.name)}`)
    .join("&");
  const url = `${API_ORIGIN}${path.replace(/\{(\w+)\}/g, (_, name: string) => placeholder(name))}${query ? `?${query}` : ""}`;
  const quoted = /[<>?&]/.test(url) ? `"${url}"` : url;
  const verb = method === "GET" || (method === "POST" && body !== undefined) ? "" : `-X ${method} `;
  const lines = [`curl ${verb}${quoted}`, `-H "Authorization: Bearer ${KEY_ENV}"`];
  if (params.some((p) => p.in === "header" && p.name.toLowerCase() === "idempotency-key")) {
    lines.push(`-H "Idempotency-Key: ${placeholder("unique-key")}"`);
  }
  if (body !== undefined) lines.push(`-H "Content-Type: application/json"`, `-d ${bodyArgument(body)}`);
  return lines.join(" \\\n  ");
}

function successOf(op: Operation): string {
  return Object.keys(op.responses ?? {}).find((code) => code.startsWith("2")) ?? "200";
}

function jsonSchema(holder: { content?: Record<string, { schema?: Schema }> } | undefined): Schema | undefined {
  return holder?.content?.["application/json"]?.schema;
}

/** The answer an operation shows: the hand-written one, else one shaped from its schema, else none. */
function responseExample(key: string, schema: Schema | undefined, doc: OpenApi): string | null {
  const value = RESPONSE_EXAMPLES[key] ?? (schema ? exampleOf(schema, doc, "value", "response") : undefined);
  return value === undefined ? null : prettyJson(value);
}

/** Every public operation, grouped order: by tag, then path, then method. */
export function apiOperations(doc: OpenApi = OPENAPI, reference: Reference = REFERENCE): ApiOperation[] {
  const rows: ApiOperation[] = [];
  for (const [path, item] of Object.entries(doc.paths)) {
    for (const [method, op] of Object.entries(item)) {
      const operation = op["x-postory-operation"];
      if (!operation) continue;
      const meta = reference.operations[operation];
      const verb = method.toUpperCase();
      const parameters = op.parameters ?? [];
      const bodySchema = jsonSchema(op.requestBody);
      const success = successOf(op);
      const successSchema = jsonSchema(op.responses?.[success]);
      const body = bodySchema ? (BODY_EXAMPLES[`${verb} ${path}`] ?? exampleOf(bodySchema, doc, "body", "request")) : undefined;
      rows.push({
        id: `${method}-${path}`.replace(/[^a-z0-9]+/gi, "-").replace(/-+$/, "").toLowerCase(),
        method: verb,
        path,
        tag: op.tags?.[0] ?? "Other",
        operation,
        description: cleanText(op.description),
        scope: meta?.scope ?? "",
        rateClass: meta?.rate_class ?? "",
        success,
        params: parameters.map((p) => ({
          name: p.name,
          where: p.in,
          type: typeOf(p.schema),
          required: Boolean(p.required),
          description: cleanText(p.description ?? p.schema?.description),
          facts: p.schema ? factsOf(p.schema) : {},
        })),
        body: bodyRows(bodySchema, doc),
        statuses: Object.entries(op.responses ?? {})
          .filter(([code]) => code !== success)
          .map(([status, answer]) => ({ status, description: cleanText(answer.description) })),
        requestExample: curlExample(verb, path, parameters, body),
        responseExample: responseExample(`${verb} ${path}`, successSchema, doc),
      });
    }
  }
  return rows.sort(
    (a, b) =>
      a.tag.localeCompare(b.tag) ||
      a.path.localeCompare(b.path) ||
      METHOD_ORDER.indexOf(a.method.toLowerCase()) - METHOD_ORDER.indexOf(b.method.toLowerCase())
  );
}

/** Operations by tag, in first-seen order of `apiOperations`. */
export function byTag(operations: ApiOperation[]): [string, ApiOperation[]][] {
  const groups = new Map<string, ApiOperation[]>();
  for (const op of operations) groups.set(op.tag, [...(groups.get(op.tag) ?? []), op]);
  return [...groups.entries()];
}

/** Error codes by HTTP status, as `reference.json` lists them. */
export function errorsByStatus(reference: Reference = REFERENCE): [number, string[]][] {
  const groups = new Map<number, string[]>();
  for (const { code, status } of reference.errors) if (!SALE_ONLY_ERRORS.has(code)) groups.set(status, [...(groups.get(status) ?? []), code]);
  return [...groups.entries()].sort((a, b) => a[0] - b[0]);
}

/** One operation by method and path — the guides' examples come from the reference's. */
export function operationAt(method: string, path: string, operations: ApiOperation[] = apiOperations()): ApiOperation | undefined {
  return operations.find((op) => op.method === method && op.path === path);
}

export const API_VERSION = OPENAPI.info.version;

export { inlineJson, prettyJson };
