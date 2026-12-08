"""Measure the wizard planner against a running API (ADR-0016): accuracy and stability, per sample and after consensus.

Usage (sends every description to the chosen hosted planner with your stored key; costs provider tokens):

    python examples/planner-eval/run.py --api http://127.0.0.1:8001 --provider gemini --runs 3 --consent

Each run asks with refresh=true (no cache). Accuracy counts only the answers listed in "expect". Stability compares
the answers and the kept adjustments across runs of the same description. Nothing is measured that the API does not
return; tokens are provider-reported, and no price is applied.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from iakare_core.ir.canonical import semantic_hash
from iakare_core.ir.models import StackSpec
from iakare_core.planner.wizard import TemplateAdjustment, WizardInput, recommend
from iakare_core.registry.loader import Registry, load_builtin_registry

HERE = Path(__file__).parent


def post(api: str, body: dict[str, Any]) -> dict[str, Any]:
    if not api.startswith(("http://", "https://")):
        raise SystemExit("--api must be an http(s) URL")
    req = urllib.request.Request(  # noqa: S310 - scheme checked above
        f"{api}/api/v1/wizard/interpret", json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=180) as r:  # noqa: S310 - scheme checked above
        result: dict[str, Any] = json.load(r)
        return result


def kept_adjustments(r: dict[str, Any]) -> list[str]:
    return sorted(i["target"] + "=" + json.dumps(i.get("value")) for i in (r.get("consensus") or {}).get("adjustments", []) if i["kept"])


def designs(run: dict[str, Any], registry: Registry, *, tailored: bool) -> tuple[str, ...]:
    """Semantic hashes of the three candidate designs the deterministic builder makes from this run's answers."""
    answers = WizardInput.model_validate(run["answers"] | {"name": "eval"})
    adjust = (
        {t["template"]: TemplateAdjustment.model_validate(t["adjust"]) for t in run["proposal"]["suggestedTemplates"] if t.get("adjust")}
        if tailored
        else None
    )
    rec = recommend(answers, registry, adjustments=adjust, adjusted_by="eval")
    return tuple(semantic_hash(StackSpec.model_validate(c.stack)) for c in rec.candidates)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8001")
    ap.add_argument("--provider", default="gemini")
    ap.add_argument("--model", default=None)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--pause", type=float, default=12.0, help="seconds between interpretations (provider rate limits)")
    ap.add_argument("--consent", action="store_true", help="required: the descriptions are sent to the provider")
    ap.add_argument("--out", default=None, help="write the raw results (no keys) to this JSON file")
    ap.add_argument("--from", dest="source", default=None, help="analyse a saved --out file again: no calls")
    args = ap.parse_args()
    if args.source:
        return report(json.loads(Path(args.source).read_text(encoding="utf-8")), Counter(), args.runs)
    if not args.consent:
        print("refusing to send the descriptions without --consent", file=sys.stderr)
        return 2
    cases = [json.loads(line) for line in (HERE / "descriptions.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    planner = {"provider": args.provider} | ({"modelId": args.model} if args.model else {})
    raw: list[dict[str, Any]] = []
    totals: Counter[str] = Counter()
    for case in cases:
        runs = []
        for n in range(args.runs):
            try:
                r = post(args.api, {"description": case["text"], "planner": planner, "consent": True, "refresh": True})
            except urllib.error.HTTPError as exc:
                print(f"{case['id']} run {n}: HTTP {exc.code}", file=sys.stderr)
                return 1
            if r["fallbackReason"] and "limit" in r["fallbackReason"]:
                print(f"stopped: {r['fallbackReason']}", file=sys.stderr)
                return 1
            runs.append(r)
            totals["tokens"] += (r["usage"]["inputTokens"] or 0) + (r["usage"]["outputTokens"] or 0)
            totals["interpretations"] += 1
            totals["samples_requested"] += r["sampling"]["requested"]
            totals["samples_valid"] += r["sampling"]["valid"]
            totals["fallbacks"] += r["source"] == "rules"
            valid = f"{r['sampling']['valid']}/{r['sampling']['requested']}"
            print(f"{case['id']:16} run {n}: source={r['source']} valid={valid} {r['latencyMs']:.0f} ms")
            time.sleep(args.pause)
        raw.append({"case": case, "runs": runs})
    if args.out:
        Path(args.out).write_text(json.dumps(raw, indent=1, ensure_ascii=False), encoding="utf-8")
    return report(raw, totals, args.runs)


def report(raw: list[dict[str, Any]], totals: Counter[str], runs_each: int) -> int:
    if not totals:  # re-analysis of a saved file: usage from the saved responses
        for item in raw:
            for r in item["runs"]:
                totals["tokens"] += (r["usage"]["inputTokens"] or 0) + (r["usage"]["outputTokens"] or 0)
                totals["interpretations"] += 1
                totals["samples_requested"] += r["sampling"]["requested"]
                totals["samples_valid"] += r["sampling"]["valid"]
                totals["fallbacks"] += r["source"] == "rules"
    for item in raw:
        for r in item["runs"]:
            totals["retries"] += r["sampling"].get("retries", 0)
    # Accuracy: each expected answer, per sample (from the votes) and after consensus.
    for item in raw:
        expect = item["case"]["expect"]
        for r in item["runs"]:
            votes = {i["target"]: i for i in (r.get("consensus") or {}).get("fields", [])}
            for key, want in expect.items():
                totals["answers"] += 1
                totals["answers_ok"] += r["answers"].get(key) == want
                for said in votes.get(key, {}).get("proposals", []):
                    totals["sample_answers"] += 1
                    totals["sample_answers_ok"] += said == want
                if votes.get(key, {}).get("status") == "no_majority":
                    totals["no_majority"] += 1
            for i in votes.values():
                totals["field_votes"] += 1
                totals["field_unanimous"] += i["status"] == "unanimous"
    # Stability across runs of the same description. The name is a cosmetic slug (always editable): left out.
    # Designs are compared by semantic hash after the deterministic builder, with and without the planner's tailoring.
    registry = load_builtin_registry()
    for item in raw:
        runs = item["runs"]
        answers = {json.dumps({k: v for k, v in r["answers"].items() if k != "name"}, sort_keys=True) for r in runs}
        adjustments = {json.dumps(kept_adjustments(r)) for r in runs}
        templates = {json.dumps([t["template"] for t in r["proposal"]["suggestedTemplates"]]) for r in runs}
        totals["stable_answers"] += len(answers) == 1
        totals["stable_templates"] += len(templates) == 1
        totals["stable_adjustments"] += len(adjustments) == 1
        totals["stable_designs_plain"] += len({designs(r, registry, tailored=False) for r in runs}) == 1
        totals["stable_designs_tailored"] += len({designs(r, registry, tailored=True) for r in runs}) == 1

    def pct(a: str, b: str) -> str:
        return f"{totals[a]}/{totals[b]} ({100 * totals[a] / totals[b]:.0f}%)" if totals[b] else "n/a"

    totals["cases"] = len(raw)
    print()
    print(f"descriptions: {len(raw)}, runs each: {runs_each}, interpretations: {totals['interpretations']}")
    print(f"samples valid: {pct('samples_valid', 'samples_requested')}, rule fallbacks: {totals['fallbacks']}")
    print(f"expected answers correct, per sample: {pct('sample_answers_ok', 'sample_answers')}")
    print(f"expected answers correct, after consensus: {pct('answers_ok', 'answers')}")
    print(f"answers voted unanimously: {pct('field_unanimous', 'field_votes')}")
    print(f"expected answers without a majority: {totals['no_majority']}")
    print(f"same answers in every run (name excluded): {pct('stable_answers', 'cases')}")
    print(f"same suggested templates in every run: {pct('stable_templates', 'cases')}")
    print(f"same kept adjustments in every run: {pct('stable_adjustments', 'cases')}")
    print(f"same designs in every run, templates only: {pct('stable_designs_plain', 'cases')}")
    print(f"same designs in every run, with tailoring: {pct('stable_designs_tailored', 'cases')}")
    print(f"provider-reported tokens: {totals['tokens']}, transient failures retried: {totals['retries']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
