"""CLI: answer a question end to end and print it (the same pipeline as POST /query).

    python -m generation "My landlord locked me out without notice"
    python -m generation "..." --court "Supreme Court of India" --year-from 1990
    python -m generation "..." --json            # the raw API response
    python -m generation "..." --show-dropped    # what the citation verifier removed, and why

Each run is saved as a new conversation, like an API call.
"""

import argparse
import json
import logging
import sys
import textwrap

from core.db import SessionLocal
from core.llm import LLMError
from generation.answer import answer_question
from retrieval.hybrid import Filters


def _claims(title: str, claims: list[dict]) -> None:
    if not claims:
        return
    print(f"\n{title}")
    for c in claims:
        refs = "".join(f"[{n}]" for n in c["citations"])
        tag = "  (general guidance)" if c.get("general_guidance") else ""
        print(textwrap.fill(f"{c['text']} {refs}{tag}", width=110, initial_indent="  - ", subsequent_indent="    "))


def _print(response: dict, show_dropped: bool, dropped: dict | None) -> None:
    plan = response["query_plan"]
    print(f"Status: {response['status']}   timings (ms): {response['timing_ms']}")
    if plan["relevant_acts"]:
        print(f"Acts considered: {', '.join(plan['relevant_acts'])}")
    if response["message"]:
        print(f"\n{response['message']}")
    answer = response["answer"]
    if answer:
        _claims("ISSUES", answer["issues"])
        for p in answer["precedents"]:
            print(f"\nPRECEDENT: {p['title']} | {p['court']} | {p['year']} | outcome: {p['outcome']}")
            _claims("  How it was decided", p["how_decided"])
            _claims("  Why it's relevant", p["why_relevant"])
        _claims("ANALYSIS", answer["analysis"])
        _claims("NEXT STEPS", answer["next_steps"])
        print(f"\nModel confidence: {answer['model_confidence']}")
    if response["sources"]:
        print("\nSOURCES")
        for s in response["sources"]:
            para = f"¶{s['para_label']}" if s["para_label"] else f"para #{s['para_seq']}"
            print(textwrap.fill(f"[{s['n']}] {s['title']} ({s['court']}, {s['year']}), {para}: \"{s['quote']}\"",
                                width=110, subsequent_indent="     "))
    for r in response["possibly_related"]:
        print(f"  possibly related: {r['title']} | {r['court']} | {r['year']} | score {r['score']}")
    if show_dropped and dropped:
        print(f"\nVERIFIER: {dropped.get('stats')}")
        for d in dropped.get("items", []):
            print(textwrap.fill(f"dropped {d['where']}: {d['reason']} | {d['text'][:120]}", width=110,
                                initial_indent="  - ", subsequent_indent="    "))
    print(f"\n{response['disclaimer']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m generation", description=__doc__.splitlines()[0])
    parser.add_argument("question")
    parser.add_argument("--court", action="append", default=[])
    parser.add_argument("--year-from", type=int)
    parser.add_argument("--year-to", type=int)
    parser.add_argument("--area", action="append", default=[])
    parser.add_argument("--json", action="store_true", help="print the raw API-style response")
    parser.add_argument("--show-dropped", action="store_true", help="show what the citation verifier removed")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    filters = Filters(courts=args.court, year_from=args.year_from, year_to=args.year_to, areas=args.area)
    with SessionLocal() as session:
        try:
            response = answer_question(session, args.question, filters=filters)
        except LLMError as exc:
            print(f"Failed: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(response, indent=2, ensure_ascii=False))
            return 0
        from core.models import Message

        dropped = session.get(Message, response["message_id"]).dropped
        _print(response, args.show_dropped, dropped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
