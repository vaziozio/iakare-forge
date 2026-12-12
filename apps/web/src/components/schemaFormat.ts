import type { JsonSchema } from "../ir/types";

/** The allowed range of a numeric field, shown under it, so a platform limit is never invisible. */
export function rangeText(schema: JsonSchema): string | null {
  const { minimum: min, maximum: max } = schema;
  if (min !== undefined && max !== undefined) return `Allowed: ${min.toLocaleString("en-US")}–${max.toLocaleString("en-US")}`;
  if (min !== undefined) return `Allowed: at least ${min.toLocaleString("en-US")}`;
  if (max !== undefined) return `Allowed: at most ${max.toLocaleString("en-US")}`;
  return null;
}
