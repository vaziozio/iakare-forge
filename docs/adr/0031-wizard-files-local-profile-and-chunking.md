# ADR-0031: Wizard files: a local profile, a rule-based chunking suggestion, content only through the description

- Status: accepted
- Date: 2026-12-09

## Context
- BACKLOG M3-8 and spec 02 step 3: the wizard accepts optional requirement files (CSV, JSON, Markdown, PDF). Their
  metadata is processed locally. Content is shared with a model only after a preview and consent. Limit 10 MB per
  file; no macros or scripts are run.
- BACKLOG M3-13: sample the documents to suggest chunking (size, overlap, splitting by structure). The profile is
  computed locally: pages, text density, headings, tables, language. Excerpts are sent only with consent and a
  preview. The suggestion is checked like any adjustment (ADR-0015).
- Spec 02: the raw file is never sent to the planner by default.
- The runtime chunker is `chunker.recursive@1`. It has two settings, `chunkSize` and `overlap` (approximate tokens),
  and splits at blank lines, then lines, then sentences, then words. It cannot split at headings or keep table rows
  together on purpose. (Since ADR-0033's amendment, `chunker.recursive@0.2.0` keeps a Markdown heading with the text
  that follows it; it still does not split at headings. Version 0.1.0 is unchanged.)

## Decision
**A local profile, one file per request, nothing stored.**
- `POST /api/v1/wizard/files?filename=` takes the raw bytes (10 MB at most) and returns a profile. The file is sniffed
  (the declared type is not trusted), parsed with the same parsers as ingestion (PDF text layer, UTF-8 text) and
  dropped.
  - Accepted: PDF, `.txt`, `.md`, `.csv`, `.json`. Anything else is refused (415).
  - Nothing is executed. CSV is read with the `csv` module; JSON with `json.loads`.
- The profile is metadata:
  - pages, pages with text, characters, approximate tokens (4 characters per token, as the chunker);
  - units and their length: paragraphs (blank-line separated), sections between headings, or CSV rows;
  - headings (Markdown `#` lines; in other text, heading-like lines, reported as a heuristic);
  - tables (Markdown table blocks, or the CSV itself) and their size;
  - language guessed from common words in English, Portuguese and Spanish, labelled as a guess, or `unknown`;
  - PII signals counted with the same detectors as the guardrail (email, phone, CPF, card). Counts only, never the
    values;
  - prompt-injection signals, as for the description;
  - warnings, such as little text in a PDF (probably images; OCR is not supported).
- The response also carries an `extract`: the file's text, cut at the description limit (4,000 characters). The
  extract goes only to the browser that sent the file.

**The chunking suggestion comes from rules, not a model.**
- `POST /api/v1/wizard/chunking` takes the profiles' unit statistics and returns `chunkSize`, `overlap` and the reason
  for each. Fixed rules, versioned `chunking-rules@1`:
  - Short self-contained units (median at most 150 tokens, as in an FAQ): 256 and 32, one answer per chunk.
  - Long continuous units (median over 600 tokens): 768 and 96, more context per chunk.
  - Otherwise: the template's 512 and 64.
  - A local embedding model caps the size at 80% of its window, as the templates already do.
- What the chunker cannot do is said, not suggested: splitting at headings, and keeping table rows together. The
  alternative is stated: paragraphs come first, so sections and rows separated by blank lines usually stay together.
- The studio applies the suggestion as a template adjustment (`chunk.chunkSize`, `chunk.overlap`) by "document
  profile (rules)". It goes through the same checks as a planner adjustment and shows in the same diff.
- Nothing is measured here. The suggestion does not claim better retrieval; comparing chunkings on a labelled
  dataset is what the label metrics (ADR-0029) are for.

**Content reaches a model only through the description.**
- The studio shows the extract and lets the user add it to the description, where it can be read and edited.
- From there, the usual consent applies (ADR-0014): sending the description to a hosted planner needs `consent`.
- No other path sends file content to a model. The profile is not sent to the planner.

## Consequences
- Requirement files and documents to index use the same upload. The studio says which use is which: the extract for
  the description, the profile for chunking.
- The suggestion is only as good as the rules. It sees the files the user chose, not the documents indexed later.
- Structure-aware splitting needs a new chunker (a new component version): BACKLOG.
- The 10 MB limit applies to this path in the request-size middleware, like document uploads.
