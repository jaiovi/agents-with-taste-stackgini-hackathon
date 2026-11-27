import csv
import json
import os
import sys
import anthropic

MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
RULES = open("RULES.md", encoding="utf-8").read()

MAX_TOKENS = 8000

OUTPUT_SCHEMA = """Return ONLY a valid JSON object (no markdown fences) with these exact keys:
{
  "overall": "Green" | "Yellow" | "Red",
  "green_flags": "string with inline (https://...) citations",
  "yellow_flags": "string with inline (https://...) citations",
  "red_flags": "string with inline (https://...) citations",
  "reasoning": "2-4 sentence buyer verdict with inline (https://...) citations"
}
"""

BUYER_PROMPT = f"""{RULES}

{OUTPUT_SCHEMA}"""

AUDITOR_PROMPT = f"""You are the Auditor. A Buyer analyst has drafted a verdict on a software product
using the rules below and an evidence dossier. Challenge the draft and return the final,
corrected verdict. You are not a rubber stamp, but only change what the rules and the
dossier justify.

Audit checklist:
1. Citations: every cited URL must appear verbatim in the dossier. Replace any URL that
   does not with the correct dossier URL, or remove the claim it supports. Check that
   each claim is actually supported by the page or snippet it cites.
2. Unfair downgrades: restore the rating if the draft penalised an ugly-but-active site
   (outdated design on an actively maintained, widely deployed product) or downgraded an
   established, normally operating market leader for context that the calibration rule
   says belongs in yellow_flags only.
3. Missed red flags: scan the dossier's search results and subpages for off-site signals
   the draft overlooked - regulator or legal findings, PE/M&A ownership and its
   consequences, renames, legacy or discontinued product names - and add them with
   citations, raising the severity of the verdict if the rules require it.
4. Consistency: the final `overall` must follow the verdict scale (Green has
   red_flags = "None identified."; Red lists at least one concrete red flag).

--- RULES ---
{RULES}
--- END RULES ---

{OUTPUT_SCHEMA}"""


def extract_text(msg) -> str:
    """Join only the text blocks of a response, skipping thinking blocks."""
    return "".join(
        b.text for b in msg.content
        if getattr(b, "type", "") == "text" and getattr(b, "text", None)
    ).strip()


def call_agent(client: anthropic.Anthropic, role: str, system: str, user: str) -> dict:
    msg = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    if msg.stop_reason == "max_tokens":
        raise RuntimeError(f"{role} response truncated (max_tokens)")
    raw = extract_text(msg)
    # Strip accidental markdown fences if any
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{role} did not return valid JSON: {exc}\n{raw[:500]}")


def analyze_dossier(client: anthropic.Anthropic, dossier_path: str) -> dict:
    with open(dossier_path, encoding="utf-8") as f:
        dossier = json.load(f)
    dossier_json = json.dumps(dossier, ensure_ascii=False)

    # Agent 1 (Buyer): draft verdict from the dossier.
    draft = call_agent(
        client, "Buyer", BUYER_PROMPT,
        f"Evaluate this product dossier strictly using only URLs present in the JSON:\n\n{dossier_json}",
    )
    print(f"      Buyer draft:   {draft.get('overall')}")

    # Agent 2 (Auditor): challenge the draft and produce the final verdict.
    result = call_agent(
        client, "Auditor", AUDITOR_PROMPT,
        f"Dossier:\n\n{dossier_json}\n\n"
        f"Buyer's draft verdict:\n\n{json.dumps(draft, ensure_ascii=False, indent=2)}\n\n"
        "Audit the draft against the rules and the dossier, then return the final corrected JSON.",
    )
    print(f"      Auditor final: {result.get('overall')}")

    return {
        "id": dossier["id"],
        "url": dossier["url"],
        "product": dossier["product"],
        "vendor": dossier["vendor"],
        "overall": result["overall"],
        "green_flags": result.get("green_flags", "None identified."),
        "yellow_flags": result.get("yellow_flags", "None identified."),
        "red_flags": result.get("red_flags", "None identified."),
        "reasoning": result.get("reasoning", ""),
    }

def main(input_csv: str, output_csv: str = "stackgini-verdicts.csv"):
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from env
    fieldnames = ["id", "url", "product", "vendor", "overall", "green_flags", "yellow_flags", "red_flags", "reasoning"]
    rows_out = []

    with open(input_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            dpath = f"dossiers/{row['id']}.json"
            if not os.path.exists(dpath):
                print(f"[SKIP] Missing {dpath}")
                continue
            print(f"[LLM] Analyzing id={row['id']} ({row.get('product', row['url'])}) with {MODEL}...")
            rows_out.append(analyze_dossier(client, dpath))

    with open(output_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(rows_out)
    print(f"[OK] Wrote {len(rows_out)} verdicts to {output_csv}")

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "stackgini-verdicts.csv")