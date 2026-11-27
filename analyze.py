import csv
import json
import os
import sys
import anthropic

MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
RULES = open("RULES.md", encoding="utf-8").read()

SYSTEM_PROMPT = f"""{RULES}

Return ONLY a valid JSON object (no markdown fences) with these exact keys:
{{
  "overall": "Green" | "Yellow" | "Red",
  "green_flags": "string with inline (https://...) citations",
  "yellow_flags": "string with inline (https://...) citations",
  "red_flags": "string with inline (https://...) citations",
  "reasoning": "2-4 sentence buyer verdict with inline (https://...) citations"
}}
"""

def analyze_dossier(client: anthropic.Anthropic, dossier_path: str) -> dict:
    with open(dossier_path, encoding="utf-8") as f:
        dossier = json.load(f)

    msg = client.messages.create(
        model=MODEL,
        max_tokens=8000,
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": f"Evaluate this product dossier strictly using only URLs present in the JSON:\n\n{json.dumps(dossier, ensure_ascii=False)}"
        }],
    )
    # The response may start with thinking blocks; keep only the text output.
    raw = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
    if msg.stop_reason == "max_tokens":
        raise RuntimeError(f"Response truncated (max_tokens) for {dossier_path}")
    # Strip accidental markdown fences if any
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    result = json.loads(raw)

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