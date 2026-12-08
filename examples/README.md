# Examples v2
`stack.yaml` is the target integrated RAG + MCP + agent + evaluation graph; `stack-v1-legacy.yaml` is the previous evaluation-only fixture for migration tests. `component.json` illustrates the original manifest format; extend with v2 capabilities and port definitions per 04/13. Component refs, model IDs and endpoints are illustrative; implement registry manifests and validate all ports before claiming executable. No credentials or live integrations included. YAML/JSON syntax and graph references checked; semantic schema validation and execution are implementation tasks.

`planner-eval/` is a fixed set of 12 invented descriptions (English and Portuguese) with the answers they state, and
`run.py`, which measures the wizard planner against a running API: accuracy per sample and after consensus, and
stability across runs (ADR-0016). It sends the descriptions to the chosen provider only with `--consent`.

`docs/` holds two **fictional** sample documents (an invented company; all figures made up) used for the live demo:
upload `sample-travel-policy.txt` as visible to everyone and `sample-salary-bands.txt` as private to show access control.
