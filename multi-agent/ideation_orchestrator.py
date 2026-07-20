#!/usr/bin/env python3
"""Multi-agent product ideation orchestrator.

Three specialist agents debate over several rounds, an orchestrator (this
script) routes their outputs and assembles the final recommendation:

    Round 1  Designer   -> generates 5-7 bold concepts
    Round 2  Skeptic    -> critiques, kills weak ideas, ranks survivors
    Round 3  Designer   -> refines survivors against the critique
    Round 4  Skeptic    -> final review, picks ONE winner
    Round 5  Analyst    -> MVP scope + architecture for the winner

Built for the Claude 5 model family (2026):
    - claude-opus-4-8  (default for every role - most capable Opus tier)
    - claude-sonnet-5  (optional cheaper worker tier)
    - claude-fable-5   (optional: Anthropic's most capable model; premium
                        pricing, thinking always on - see notes in MODELS)

API features used:
    - adaptive thinking  (budget_tokens is removed on these models)
    - output_config.effort
    - prompt caching     (shared system prefix cached across agents/rounds)
    - streaming          (long outputs would otherwise hit HTTP timeouts)

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...   # or `ant auth login`
    python multi-agent/ideation_orchestrator.py "problem statement here"
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

import anthropic

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

MODELS = {
    # Opus 4.8 is the recommended default for all roles.
    "designer": "claude-opus-4-8",
    "skeptic": "claude-opus-4-8",
    "analyst": "claude-opus-4-8",
    # Cheaper alternative for less critical roles:
    #   "designer": "claude-sonnet-5",
    # Hardest long-horizon reasoning (premium pricing, opt-in only):
    #   "skeptic": "claude-fable-5",
    # NOTE: claude-fable-5 requires extra handling - thinking is always on
    # (omit the `thinking` param entirely) and stop_reason == "refusal"
    # should be handled with the server-side `fallbacks` beta. This script
    # targets the Opus/Sonnet surface; see the Claude docs before switching.
}

EFFORT = "high"          # low | medium | high | xhigh | max
MAX_TOKENS = 32_000      # streamed, so large values are safe

# Stable shared prefix - identical bytes for every agent and every round, so
# after the first request each subsequent call reads it from cache instead of
# re-processing it. Keep this block frozen: no timestamps, no per-run values.
# (Minimum cacheable prefix on Opus 4.8 is 4096 tokens; below that the marker
# is silently ignored, which is harmless - it becomes a no-op, not an error.)
SHARED_SYSTEM = """\
You are one specialist agent inside a multi-agent product ideation process.
Rules that apply to every agent:

- Be direct and specific. No filler, no hedging, no restating the prompt.
- Ground every claim: name the mechanism, the user, or the failure mode.
- Structure output in Markdown with the exact headings the task requests.
- Your final text IS the deliverable passed verbatim to the next agent -
  output it directly, with no meta-commentary about being an AI or an agent.
- When you criticise, propose the fix. When you propose, name the risk.
"""

ROLES = {
    "designer": """\
ROLE: Solution Designer - a bold, creative AI product designer.
You propose genuinely innovative concepts and sharpen them under critique.
Avoid obvious ideas (plain search, folders, minor UI tweaks). Think in
workflows, memory, provenance, and network effects. Punchy names, concrete
features, no vague buzzwords.""",
    "skeptic": """\
ROLE: Skeptic / Reviewer - a sharp, experienced product critic.
You attack user value, privacy, feasibility, UX and market reality. Your job
is to kill weak ideas early and force the strong ones to get stronger. Give
verdicts (KILL / SURVIVE / STRONG) and justify each in one sentence. Be
ruthless but fair: name the strongest point before the fatal flaw.""",
    "analyst": """\
ROLE: Analyst / Implementer - a pragmatic staff engineer and product analyst.
You turn a winning concept into a realistic MVP: concrete scope, real
technology choices, data model, risks with mitigations, and success metrics
that would decide the pivot/persevere question. This is a real engineering
plan, not a pitch deck.""",
}


# ---------------------------------------------------------------------------
# Agent call
# ---------------------------------------------------------------------------

client = anthropic.Anthropic()


def run_agent(role: str, task: str, label: str) -> str:
    """Run one agent turn. Streams the response, returns the full text."""
    print(f"\n=== {label} [{role} / {MODELS[role]}] ===", flush=True)

    with client.messages.stream(
        model=MODELS[role],
        max_tokens=MAX_TOKENS,
        thinking={"type": "adaptive"},
        output_config={"effort": EFFORT},
        system=[
            # Shared frozen prefix first, cache breakpoint on it: every agent
            # in every round reuses this cache entry.
            {
                "type": "text",
                "text": SHARED_SYSTEM,
                "cache_control": {"type": "ephemeral"},
            },
            # Role-specific block AFTER the breakpoint - it varies per agent,
            # so it must not sit inside the cached prefix.
            {"type": "text", "text": ROLES[role]},
        ],
        messages=[{"role": "user", "content": task}],
    ) as stream:
        for text in stream.text_stream:
            print(text, end="", flush=True)
        message = stream.get_final_message()

    usage = message.usage
    print(
        f"\n--- tokens: in={usage.input_tokens}"
        f" cache_write={usage.cache_creation_input_tokens}"
        f" cache_read={usage.cache_read_input_tokens}"
        f" out={usage.output_tokens}",
        flush=True,
    )
    return "".join(block.text for block in message.content if block.type == "text")


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def orchestrate(problem: str) -> str:
    # Round 1 - Designer generates concepts
    concepts = run_agent(
        "designer",
        f"PROBLEM:\n{problem}\n\n"
        "TASK: Propose 5-7 bold product concepts solving this problem.\n"
        "For each: '## N. Name', 2-sentence core idea, 3 key features.",
        "Round 1: generate concepts",
    )

    # Round 2 - Skeptic critiques
    critique = run_agent(
        "skeptic",
        f"PROBLEM:\n{problem}\n\nCONCEPTS TO REVIEW:\n{concepts}\n\n"
        "TASK: For each concept give: strongest point, fatal flaw, verdict\n"
        "(KILL / SURVIVE / STRONG). Then rank the top 3 by realistic\n"
        "potential and state what each needs to succeed.",
        "Round 2: critique",
    )

    # Round 3 - Designer refines survivors
    refined = run_agent(
        "designer",
        f"PROBLEM:\n{problem}\n\nYOUR ORIGINAL CONCEPTS:\n{concepts}\n\n"
        f"SKEPTIC'S CRITIQUE:\n{critique}\n\n"
        "TASK: Revise ONLY the top-3 surviving concepts. Directly address\n"
        "each named flaw without changing the core idea. For each output:\n"
        "'## Name v2', revised core idea, what changed and why, 3 new key\n"
        "features, why this version is stronger.",
        "Round 3: refine survivors",
    )

    # Round 4 - Skeptic picks the winner
    verdict = run_agent(
        "skeptic",
        f"PROBLEM:\n{problem}\n\nREFINED CONCEPTS:\n{refined}\n\n"
        "TASK: Final review. Per concept: did they fix the fatal flaw\n"
        "(Yes/Partially/No), new risks, one remaining concern. Then pick\n"
        "EXACTLY ONE winner under '## WINNER: <name>' with a 3-4 sentence\n"
        "justification. Be decisive.",
        "Round 4: pick winner",
    )

    # Round 5 - Analyst builds the MVP plan
    plan = run_agent(
        "analyst",
        f"PROBLEM:\n{problem}\n\nWINNING CONCEPT AND VERDICT:\n{verdict}\n\n"
        f"FULL REFINED SPEC:\n{refined}\n\n"
        "TASK: Produce the MVP plan for the winner: example user flow,\n"
        "6-week MVP scope (in/out), technical architecture with real\n"
        "technology choices, data model, 3 top risks with mitigations,\n"
        "and measurable success criteria for a 3-month pilot.",
        "Round 5: MVP plan",
    )

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (
        f"# Multi-Agent Ideation Report\n\n*Generated {stamp}*\n\n"
        f"## Problem\n\n{problem}\n\n"
        f"## Round 1 - Concepts\n\n{concepts}\n\n"
        f"## Round 2 - Critique\n\n{critique}\n\n"
        f"## Round 3 - Refined\n\n{refined}\n\n"
        f"## Round 4 - Verdict\n\n{verdict}\n\n"
        f"## Round 5 - MVP Plan\n\n{plan}\n"
    )


def main() -> None:
    problem = " ".join(sys.argv[1:]).strip() or (
        "I have 8 LLM subscriptions and can't remember which conversation "
        "was where. Concept area: cross-model chat history search, tagging "
        "and memory continuity."
    )
    report = orchestrate(problem)
    out_path = "ideation_report.md"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"\n\nReport written to {out_path}")


if __name__ == "__main__":
    main()
