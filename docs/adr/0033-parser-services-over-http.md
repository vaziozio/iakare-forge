# ADR-0033: Parser services over HTTP (`parser.http`) and planned chunking strategies

- Status: accepted
- Date: 2026-12-09

## Context
The ingestion pipeline has one parser, `parser.pdf-text`: the text layer of PDFs, plain text and Markdown. Many
corpora are data, not prose: exports and tables (CSV) whose rows mean nothing as raw text. Turning them into
searchable documents needs a transformation that knows the domain, such as "summarise the ratings of one year of
films".

That transformation does not belong in the platform's core:
- every domain needs its own;
- an in-process plugin would run third-party code inside the API and the worker.

The platform already calls user-configured services through a guarded HTTP client: model endpoints and MCP servers.
A parser can be one more.

Chunking has one strategy, `chunker.recursive`. Users ask for others, such as fixed-size windows, semantic breakpoints,
boundaries proposed by a model, or structure-aware splitting (BACKLOG M3-21). They should see these as choices, marked
as not yet available, rather than not at all.

## Decision

### `parser.http@0.1.0`
A parser node that sends each uploaded document to a service and receives its pages.

**Contract v1.**
- **Request:** `POST {baseUrl}/parse`.
  - The body is the uploaded bytes, unchanged.
  - `Content-Type` is the MIME type the platform detected (never the one the client declared).
  - `X-Iakare-Filename` is the file name, percent-encoded.
  - `Authorization: Bearer …` is sent when a `token` credential reference is set.
- **Response:** `200` with JSON `{"parser": "name@version", "pages": [{"number": 1, "text": "…"}], "warning": null}`.
  - `parser`: 1–30 characters, stored on the document as `http:name@version`.
  - `pages`: at least one page with text. Numbers start at 1 and strictly increase. At most `maxPages` pages and
    `maxChars` characters in total.
  - Text is normalized like any parsed document.
- **Errors:**
  - A `4xx` reply means the service rejects the document. The document fails with the service's `detail` (truncated)
    and is not retried.
  - A `5xx`, a timeout or a connection error is retryable. The ingestion job retries up to its attempt limit (3).
  - A reply that breaks the contract fails the document without a retry.
- **Pages are the unit of citation.** A service may use them for logical sections, and a chunk never crosses a page.

**Configuration.**
- `baseUrl` is required.
- `mimeTypes` (required) lists the types the service handles: `text/csv`, `text/plain`, `text/markdown` or
  `application/pdf`.
- `timeoutMs` defaults to 30,000 (maximum 120,000).
- `maxPages` defaults to 500.
- `maxChars` defaults to 2,000,000.

**Guarding the endpoint.**
- The endpoint goes through the same SSRF guard as model endpoints and MCP servers: scheme, port allowlist, and every
  resolved address, checked before each request.
- Redirects are not followed, and the reply is read up to a byte limit.

**What leaves the platform.**
- The document's bytes go to the service the design names. The manifest declares egress as configurable, like MCP
  servers.
- Logs keep the size, status and duration only, never the content.

**Upload.**
- Content sniffing now recognizes `.csv` files as `text/csv` (UTF-8 text, as before).
- `source.upload` may allow `text/csv`.
- An upload is accepted only if both the upload source and the pipeline's parser handle its type. Otherwise it is
  refused at upload (`422`), not later in the worker.

**One parser per pipeline**, as today. A corpus that mixes PDFs and CSVs needs two stacks until a routing node exists.

### Example service: `examples/imdb-parser`
A real service, not a fixture.
- It turns one release year of the IMDb dataset (one CSV file) into sections: overview, top rated, most voted,
  genres, rating distribution.
- Every section repeats the year, so that a chunk never loses it.
- Built with Starlette 1.10.0 (BSD-3-Clause, already in the API's dependency tree through FastAPI) and uvicorn
  0.56.0, the same versions as the API.

### Chunking strategies
- Four `chunker.*` manifests are added with `status: planned` and `executable: false`: fixed-size windows, semantic
  breakpoints, model-proposed boundaries and structure-aware splitting.
- They have no adapter, and the ingestion compiler refuses them as it refuses any non-runnable node.
- The canvas lists them as planned.
- The chunker inspector gains a strategy selector with every chunker, the planned ones disabled and labelled as
  coming.

## Alternatives considered
- **In-process parser plugins (Python entry points).** Rejected: third-party code would run with the API's
  privileges and database access.
- **Parsing through an MCP tool.** Rejected: MCP tools are agent actions with their own policy (confirmation,
  writes), not an ingestion step.
- **A JSON body with base64 content.** Rejected: 33% larger, for no gain over the raw bytes and two headers.
- **Parse the IMDb data with a script and upload Markdown.** Rejected by the user: the transformation must be part of
  the pipeline the platform runs and records.

## Consequences
- Domain formats are supported without new code in the platform, by writing a small service.
- A parser service is a dependency of ingestion. When it is down, documents fail with a retryable error, and the
  failure shows on the document.
- The parser's name and version are recorded per document, so a reindex with another parser can be told apart.
- Planned chunkers are visible and clearly unavailable, so no fictitious adapter fills the catalog.

## Amendment (2026-12-09): headings stay with their text (`chunker.recursive@0.2.0`)

The IMDb run showed a failure of `chunker.recursive`: it splits at blank lines first, so when a section is longer than
`chunkSize` its heading becomes a chunk of its own. That chunk is the nearest to a question about the section, ranks
first, and carries no data; with 256-token chunks every top-rated and most-voted question was refused this way.

Decision: after the split, a block of Markdown ATX heading lines (`#`–`######`) that ends a piece moves to the start
of the next piece on the same page. The move is bounded: a heading block longer than a quarter of the chunk limit
stays where it is, so a chunk exceeds `chunkSize` by at most that much. Chunks remain contiguous slices of one page.
This is a new component version, `chunker.recursive@0.2.0` (behaviour `recursive@2`), with the same settings.
`chunker.recursive@0.1.0` (`recursive@1`) is kept unchanged, so a saved revision chunks the same way whenever its
documents are ingested again: the version in the IR decides the behaviour, never the installed release. New designs
(wizard, templates, `examples/stack.yaml`) use 0.2.0. The studio's palette offers the latest version of each
component; the chunking strategy selector keeps a node's older version listed until the user picks the new one, and
moving to another version of the same component keeps its settings. Splitting *at* headings stays the job of the
planned structure-aware chunker (`chunker.structure`).

Consequences: upgrading a design to 0.2.0 is a new revision; its documents must be uploaded again to be
re-chunked (a reindex re-embeds stored chunks and does not re-chunk). *Update 2026-12-11:* a reindex now parses
and chunks the stored originals with the latest revision (BACKLOG M2-F2), so no upload is needed. On 0.2.0, text without Markdown headings,
including PDF text layers, chunks exactly as on 0.1.0. Measured on the IMDb golden set (23 cases, Gemini judge),
0.1.0 → 0.2.0: pass rate 0.83 → 1.0 at 512 and 0.52 → 0.96 at 256.
