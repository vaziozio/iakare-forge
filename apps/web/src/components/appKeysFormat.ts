import type { AppKey } from "../api/client";
import { when } from "./qualityFormat";

/** Who the end user is for this key's requests (ADR-0051). */
export function endUserLine(k: Pick<AppKey, "assertPrincipal">): string {
  return k.assertPrincipal ? "names the end user (X-Iakare-Principal)" : "anonymous: shared documents only";
}

/** "12 today · 340 in 30 days · last used 2026-12-15 10:02 UTC"; "never used" before the first request. */
export function usageLine(k: Pick<AppKey, "requests24h" | "requests30d" | "lastUsedAt">): string {
  if (!k.lastUsedAt) return "never used";
  return `${k.requests24h} in 24 h · ${k.requests30d} in 30 days · last used ${when(k.lastUsedAt)}`;
}

/** Valid days to expire: empty (never) or 1–365. */
export function parseExpiry(raw: string): number | null | "invalid" {
  const t = raw.trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isInteger(n) && n >= 1 && n <= 365 ? n : "invalid";
}
