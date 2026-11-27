# StackGini – Software Vendor Risk Agent

Rates software products **Green / Yellow / Red** for business buyers. For each
product URL it collects evidence from the vendor site and the wider web, asks
Claude for a cited verdict, and validates that every citation is grounded in
the collected evidence.

## Pipeline

```
input.csv ──► collect.py ──► dossiers/{id}.json ──► analyze.py ──► stackgini-verdicts.csv ──► validate.py
```

| File | Purpose |
| --- | --- |
| `collect.py` | Fetches the homepage, trust/about/privacy/pricing/imprint subpages and DuckDuckGo search results (ownership, breaches, regulators, reviews, end-of-life, leadership). Writes `dossiers/{id}.json`. |
| `RULES.md` | Evaluation rules and verdict scale; used as the system prompt by `analyze.py`. |
| `analyze.py` | 2-agent Buyer → Auditor pass per product: the Buyer drafts a cited verdict from `RULES.md` and the dossier. |
| | The Auditor then challenges the draft (ungrounded URLs, unfair downgrades, missed off-site red flags) and writes the final verdict to `stackgini-verdicts.csv`. |
| `validate.py` | Checks the verdict CSV: header, allowed values, non-empty fields, Green/Red consistency, inline citations, and that every cited URL exists in the dossier. |
| `run_pipeline.py` | Runs all three steps and stops at the first failure. |

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install anthropic httpx beautifulsoup4 lxml ddgs
export ANTHROPIC_API_KEY=sk-ant-...
# optional: export CLAUDE_MODEL=claude-opus-5-5
```

## Usage

```bash
.venv/bin/python run_pipeline.py test_2.csv
```

Or step by step:

```bash
.venv/bin/python collect.py test_2.csv            # add --force to re-collect cached dossiers
.venv/bin/python analyze.py test_2.csv stackgini-verdicts.csv
.venv/bin/python validate.py stackgini-verdicts.csv --reference hackathon_40_solutions_commented.csv
```

`--reference` prints how often `overall` matches a labelled CSV (informational only).

## Input CSV

Required columns: `id`, `url`. Optional: `product`, `vendor` (otherwise derived
from the page title / domain). Other columns – such as the reviewer verdicts in
`hackathon_40_solutions_commented.csv` – are ignored by `collect.py`, so labels
never leak into the evidence.

## Dossier format

```json
{
  "id": "1",
  "url": "https://...",
  "product": "...",
  "vendor": "...",
  "collected_at": "2026-11-27T18:00:00+00:00",
  "homepage": {"url": "...", "final_url": "...", "status": 200, "title": "...",
               "meta_description": "...", "headings": ["..."], "text": "..."},
  "subpages": [{"url": "...", "final_url": "...", "status": 200, "title": "...", "text": "..."}],
  "search_results": [{"query": "...", "url": "...", "title": "...", "snippet": "..."}],
  "sources": ["every URL the analyst may cite"],
  "errors": ["non-fatal fetch/search problems"]
}
```

## Output CSV

`id, url, product, vendor, overall, green_flags, yellow_flags, red_flags, reasoning`
– all fields quoted; flags and reasoning carry inline `(https://...)` citations,
empty categories read `None identified.`
