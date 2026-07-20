#!/usr/bin/env python3
"""Multi-agent product ideation orchestrator.

Three specialist agents debate over several rounds, an orchestrator (this
script) routes their outputs and assembles the final recommendation:

    Round 1  Designer   -> generates 5-7 bold concepts
    Round 2  Skeptic    -> critiques, kills weak ideas, ranks survivors
    Round 3  Designer   -> refines survivors against the critique
    Round 4  Skeptic    -> final review, picks ONE winner
    Round 5  Analyst    -> MVP scope + architecture for the winner

Agent -> model mapping lives in agents.config.json next to this script.
Each agent can run on a different provider:

    provider "anthropic"  - Claude 5 family (claude-opus-4-8 default,
                            claude-sonnet-5, claude-fable-5*)
    provider "openai"     - any OpenAI chat model; set the exact model ID
                            in the config (requires `pip install openai`
                            and OPENAI_API_KEY)

*claude-fable-5 notes: thinking is always on (the script omits the
`thinking` param for it) and stop_reason == "refusal" should ideally be
handled with the server-side fallbacks beta - not wired up here.

Anthropic API features used: adaptive thinking, output_config.effort,
shared-prefix prompt caching, streaming.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...   # or `ant auth login`
    export OPENAI_API_KEY=sk-...          # only if an agent uses openai
    python multi-agent/ideation_orchestrator.py "problem statement here"
    python multi-agent/ideation_orchestrator.py -p anthropic "problem..."
    python multi-agent/ideation_orchestrator.py -p multi "problem..."

The --preset/-p switch selects an agent line-up from the "presets" section
of agents.config.json (e.g. "anthropic" = all-Claude tiers, "multi" =
mixed Anthropic + OpenAI). Without it, the "agents" section is used.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import anthropic

CONFIG_PATH = Path(__file__).parent / "agents.config.json"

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
# Config
# ---------------------------------------------------------------------------

def load_config(preset: str | None = None) -> dict[str, dict]:
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    defaults = raw.get("defaults", {})
    if preset:
        presets = raw.get("presets", {})
        if preset not in presets:
            available = ", ".join(sorted(k for k in presets if not k.startswith("_")))
            raise SystemExit(
                f"Unknown preset '{preset}'. Available presets: {available or '(none)'}"
            )
        source = presets[preset]
    else:
        source = raw.get("agents", {})
    agents = {}
    for role in ROLES:
        cfg = {**defaults, **source.get(role, {})}
        if "model" not in cfg:
            raise SystemExit(
                f"agents.config.json: missing model for '{role}'"
                + (f" in preset '{preset}'" if preset else "")
            )
        agents[role] = cfg
    return agents


# Filled in by main() (or defaults when imported as a module).
AGENTS: dict[str, dict] = load_config()

_anthropic_client: anthropic.Anthropic | None = None
_openai_client = None


def anthropic_client() -> anthropic.Anthropic:
    global _anthropic_client
    if _anthropic_client is None:
        _anthropic_client = anthropic.Anthropic()
    return _anthropic_client


def openai_client():
    global _openai_client
    if _openai_client is None:
        try:
            from openai import OpenAI
        except ImportError:
            raise SystemExit(
                "An agent is configured with provider 'openai' but the SDK "
                "is not installed. Run: pip install openai"
            )
        _openai_client = OpenAI()
    return _openai_client


# ---------------------------------------------------------------------------
# Provider calls
# ---------------------------------------------------------------------------

def call_anthropic(cfg: dict, role: str, task: str) -> str:
    kwargs: dict = dict(
        model=cfg["model"],
        max_tokens=cfg.get("max_tokens", 32_000),
        output_config={"effort": cfg.get("effort", "high")},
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
    )
    # claude-fable-5: thinking is always on; sending any thinking config
    # other than adaptive is rejected - simplest is to omit the param.
    if not cfg["model"].startswith("claude-fable"):
        kwargs["thinking"] = {"type": "adaptive"}

    with anthropic_client().messages.stream(**kwargs) as stream:
        for text in stream.text_stream:
            print(text, end="", flush=True)
        message = stream.get_final_message()

    if message.stop_reason == "refusal":
        raise SystemExit(
            f"[{role}] request was refused (stop_reason=refusal). "
            "Consider the server-side fallbacks beta for claude-fable-5."
        )

    usage = message.usage
    print(
        f"\n--- tokens: in={usage.input_tokens}"
        f" cache_write={usage.cache_creation_input_tokens}"
        f" cache_read={usage.cache_read_input_tokens}"
        f" out={usage.output_tokens}",
        flush=True,
    )
    return "".join(b.text for b in message.content if b.type == "text")


def call_openai(cfg: dict, role: str, task: str) -> str:
    client = openai_client()
    parts: list[str] = []
    stream = client.chat.completions.create(
        model=cfg["model"],
        max_completion_tokens=cfg.get("max_tokens", 16_000),
        stream=True,
        messages=[
            {"role": "system", "content": SHARED_SYSTEM + "\n\n" + ROLES[role]},
            {"role": "user", "content": task},
        ],
    )
    for chunk in stream:
        delta = chunk.choices[0].delta.content if chunk.choices else None
        if delta:
            parts.append(delta)
            print(delta, end="", flush=True)
    print(flush=True)
    return "".join(parts)


PROVIDERS = {"anthropic": call_anthropic, "openai": call_openai}


def run_agent(role: str, task: str, label: str) -> str:
    """Run one agent turn. Streams the response, returns the full text."""
    cfg = AGENTS[role]
    provider = cfg.get("provider", "anthropic")
    if provider not in PROVIDERS:
        raise SystemExit(f"Unknown provider '{provider}' for agent '{role}'")
    print(f"\n=== {label} [{role} / {provider}:{cfg['model']}] ===", flush=True)
    return PROVIDERS[provider](cfg, role, task)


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
    parser = argparse.ArgumentParser(description="Multi-agent ideation")
    parser.add_argument(
        "-p", "--preset",
        help="agent line-up from the 'presets' section of agents.config.json "
             "(e.g. 'anthropic' = all-Claude, 'multi' = Anthropic + OpenAI mix)",
    )
    parser.add_argument("problem", nargs="*", help="problem statement")
    args = parser.parse_args()

    global AGENTS
    AGENTS = load_config(args.preset)
    lineup = ", ".join(f"{r}={c['provider']}:{c['model']}" for r, c in AGENTS.items())
    print(f"Line-up ({args.preset or 'default'}): {lineup}", flush=True)

    problem = " ".join(args.problem).strip() or (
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
