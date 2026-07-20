# Multi-Agent Ideation Orchestrator

Tříagentní produktově-ideační proces (Designer → Skeptik → Analytik) řízený
deterministickým orchestrátorem v Pythonu, postavený na **Claude 5 frontier
modelech**, s volitelnou podporou agentů na modelech OpenAI.

## Konfigurace agentů — `agents.config.json`

Mapování agent → provider/model je v odděleném souboru
`multi-agent/agents.config.json` (sekce `_examples` obsahuje vzory):

```json
"skeptic": { "provider": "anthropic", "model": "claude-fable-5" },
"analyst": { "provider": "openai", "model": "sol-5.6" }
```

| Role | Výchozí model | Alternativy |
|---|---|---|
| Designer | `claude-opus-4-8` | `claude-sonnet-5` (levnější) |
| Skeptik | `claude-opus-4-8` | `claude-fable-5` (nejnáročnější reasoning, prémiová cena) |
| Analytik | `claude-opus-4-8` | libovolný OpenAI model (`provider: "openai"`) |

Provider `openai` vyžaduje `pip install openai` a `OPENAI_API_KEY`. Přesné
API ID modelu (např. pro „sol 5.6") ověř v dokumentaci OpenAI — v configu je
jen placeholder.

## Presety — přepínač `--preset` / `-p`

Kromě výchozí sekce `agents` má config sekci `presets` s hotovými sestavami:

| Preset | Sestava | Spuštění |
|---|---|---|
| *(bez presetu)* | sekce `agents` (vše Opus 4.8) | `python multi-agent/ideation_orchestrator.py "problém"` |
| `anthropic` | čistě Claude — Sonnet 5 designer, Opus 4.8 skeptik+analytik | `... -p anthropic "problém"` |
| `multi` | multimodel mix — Claude + OpenAI skeptik | `... -p multi "problém"` |

Vlastní preset přidáš jako další klíč v sekci `presets` configu — je hned
dostupný přes `-p <název>`.

## Skill `/ideate`

Proces je zprovozněný i jako Claude Code skill
(`.claude/skills/ideate/SKILL.md`) — v repozitáři pak stačí:

```
/ideate popis problému k řešení
/ideate --preset multi popis problému        # nebo slovně: "více multimodel agentů"
```

Skill namapuje přepínač i slovní formulace ("více anthropic agentů" →
`-p anthropic`, "více multimodel agentů" → `-p multi`), ověří API klíče
podle zvolené sady a spustí orchestrátor.

Poznámky k API (rodina Claude 5 / Opus 4.7+):

- **Adaptive thinking** — `thinking: {"type": "adaptive"}`; `budget_tokens`
  je odstraněn (vrací 400).
- **Sampling parametry odstraněny** — `temperature`/`top_p`/`top_k` na
  Opus 4.8 vrací 400; chování se řídí promptem a `output_config.effort`.
- **Prompt caching** — sdílený systémový prefix je označen
  `cache_control: {"type": "ephemeral"}`, takže se cachuje napříč agenty
  i koly. Cache hity ověříš ve výpisu `cache_read=` po každém kole.
- **Streaming** — dlouhé výstupy se streamují (`messages.stream()` +
  `get_final_message()`), jinak hrozí HTTP timeout.
- **`claude-fable-5`** vyžaduje navíc: vynechat `thinking` parametr úplně
  (je vždy zapnutý), ošetřit `stop_reason == "refusal"` a ideálně zapnout
  server-side `fallbacks` beta. Viz komentář v `MODELS`.

## Spuštění

```bash
pip install anthropic
export ANTHROPIC_API_KEY=sk-ant-...   # nebo `ant auth login`

python multi-agent/ideation_orchestrator.py "popis problému k řešení"
```

Bez argumentu běží ukázkový problém (fragmentace konverzací napříč LLM
nástroji). Výstup: `ideation_report.md` s kompletním záznamem všech 5 kol.

## Průběh

1. **Designer** vygeneruje 5–7 odvážných konceptů
2. **Skeptik** kritizuje: KILL / SURVIVE / STRONG + top 3
3. **Designer** zpřesní přeživší koncepty proti kritice
4. **Skeptik** vybere jednoho vítěze
5. **Analytik** postaví MVP plán (scope, architektura, rizika, metriky)
