# IMDb year parser (example parser service)

A parser service for `parser.http` ([ADR-0033](../../docs/adr/0033-parser-services-over-http.md), contract parse@1).
It takes one year of IMDb movie ratings as CSV, in the layout of the per-year files of the Kaggle dataset
"IMDb movies by year 1920–2026", and returns six sections the platform indexes as pages:

1. overview (films, rated films, votes, mean and median rating)
2. highest rated films with at least 10,000 votes
3. most voted films
4. ratings by genre (genres with at least 10 rated films)
5. rating distribution
6. critics (Metascore) and audiences (IMDb rating)

Each heading and each list line carries the year, so a chunk taken from any section still says which year it is
about. No IMDb data ships with this repository: get the files yourself and check IMDb's terms before you reuse them.

## Run

```bash
pip install -e examples/imdb-parser
python -m iakare_imdb_parser --port 8092        # or: docker build -t imdb-parser examples/imdb-parser
```

`GET /health`; `POST /parse` with the CSV as the body and `Content-Type: text/csv` returns
`{"parser": "imdb-year@1", "pages": [{"number": 1, "text": "..."}, ...]}`. Other types get 415, bodies over 20 MB
get 413, and a file that is not one release year of this layout gets 422 with the reason. Set
`IAKARE_PARSER_TOKEN` to require `Authorization: Bearer <token>` (store the same value as a secret and reference it
from the node's `api` credential).

## Use it in a design

Add a *Parser service (HTTP)* node between the upload and the chunker, with `baseUrl` `http://127.0.0.1:8092` and
`mimeTypes` `["text/csv"]`, and allow `text/csv` on the upload node. The SSRF guard checks the address and the
port before every request: private addresses are allowed in a self-hosted API by default, but 8092 is not a
default port, so start the API with `IAKARE_EXTRA_ENDPOINT_PORTS=8092`.

## Scripts

- `scripts/split_years.py`: splits the scraped parquet into one CSV per release year, the layout this service reads.
  It needs pyarrow; install it in a throwaway virtual environment, it is not a dependency of the platform.
- `scripts/golden.py`: writes the golden set. That is one question per year with labels computed by this service's
  own functions, plus three negative questions judged by rubric. The cases are marked `generatedBy` and stay
  unreviewed until a person approves them in *HITL actions*.
