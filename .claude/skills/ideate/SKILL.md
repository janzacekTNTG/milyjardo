---
name: ideate
description: Run the multi-agent product ideation process (Designer -> Skeptic -> Analyst, 5 rounds) on a problem statement and produce an ideation report with an MVP plan. Use when the user asks for a structured multi-agent brainstorm, product ideation, or "/ideate <problem>".
---

# Multi-Agent Ideation

Run the three-agent ideation orchestrator on the problem the user provided.

## Arguments and switches

Parse the skill arguments before running:

- `--preset anthropic` (aliases the user may use: "anthropic", "čistě
  anthropic", "více anthropic agentů") — all-Claude line-up from the
  `presets.anthropic` section of the config.
- `--preset multi` (aliases: "multi", "multimodel", "více multimodel
  agentů", "mix s OpenAI") — mixed Anthropic + OpenAI line-up from
  `presets.multi`.
- No preset — the default `agents` section of the config.
- Everything else is the problem statement.

## Steps

1. Take the problem statement and optional preset from the skill arguments
   (map natural-language phrasing to `--preset` per the aliases above). If
   no problem was given, ask the user what to ideate on before running.
2. Check that credentials for every provider in the SELECTED line-up
   (`multi-agent/agents.config.json`, section `agents` or `presets.<name>`)
   are available:
   - `anthropic` agents need `ANTHROPIC_API_KEY` (or an `ant auth login` profile)
   - `openai` agents need `OPENAI_API_KEY` and the `openai` package installed
   If a key is missing, tell the user which one and stop.
3. Run from the repo root:

   ```bash
   python multi-agent/ideation_orchestrator.py [--preset anthropic|multi] "<problem statement>"
   ```

   The run streams all 5 rounds and can take several minutes — run it in the
   background if it is long, and report progress per round.
4. When it finishes, read `ideation_report.md` and give the user a short
   summary in their language: the winning concept, why it won, and the top 3
   points of the MVP plan. Offer the full report file.

## Configuration

Agent -> model mapping is in `multi-agent/agents.config.json`. If the user
asks to change which model or provider an agent uses, edit that file (see the
`_examples` section in it) — do not edit the orchestrator script for model
changes.
