# ADR-0008: Rename to Iakare Forge, keep legacy documents readable

- Status: accepted
- Date: 2026-12-07

## Context
The working name "EvalMesh" was replaced by the product name **Iakare Forge** before the first public release.
Drafts, revisions and YAML exports already exist with `apiVersion: evalmesh.io/v2alpha1` (and `evalmesh.io/v1alpha1`).

## Decision
- Everything is renamed: Python packages `iakare_core` / `iakare_api`, distributions `iakare-core` / `iakare-api`,
  CLI `iakare`, env prefix `IAKARE_`, web package `@iakare-forge/web`, Compose project/database `iakare`.
- Current IR apiVersion: `iakare-forge/v2alpha1`. We do not use a DNS-style group because we do not own a matching
  domain, and a version group must not suggest ownership of someone else's name.
- `evalmesh.io/v2alpha1` (identical schema) is accepted on import (with a migration note) and when loading stored
  drafts/revisions; it is written back only under the new name. `evalmesh.io/v1alpha1` keeps its existing migration.
- The PT-BR specifications in `docs/spec/` keep their original wording as historical requirements.

## Consequences
- The semantic hash covers `apiVersion`, so the first revision committed after the rename gets a new hash even if
  nothing else changed. Pre-release, no external consumers: accepted.
- Compose uses a new project name, so it creates a new database volume; the old `evalmesh_*` volume is left untouched
  and can be removed manually.
- Old localStorage autosaves (`evalmesh.draft.*`) are ignored.
