import json, pathlib, re, sys
import yaml
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import vlm_client

MD = "data/spec/mineru_out/mesi_spec.md"
RAW = pathlib.Path("data/spec/drafts/raw")
OUT = pathlib.Path("data/spec/drafts")
DESIGN = yaml.safe_load(open("data/spec/design.yaml", encoding="utf-8"))

def norm(s):
    return " ".join(s.split())

def chapters():
    text = pathlib.Path(MD).read_text(encoding="utf-8")
    text = re.sub(r"data:image/\w+;base64,[A-Za-z0-9+/=]+", "[IMAGE]", text)
    text = text.replace("\\_", "_").replace("&lt;", "<").replace("&gt;", ">")  # prompt-only cleanup
    pieces = re.split(r"(?m)^(?=## )", text)
    parts, cur = [], ""
    for piece in pieces:
        if cur and len(cur) + len(piece) > 8000:
            parts.append(cur)
            cur = ""
        cur += piece
    if cur:
        parts.append(cur)
    return parts

COMMON = """You are extracting information from one chapter of a hardware specification.
Use ONLY the text below. Do not use outside knowledge of caches or MESI. Copy wording exactly as written.
Treat every part of the chapter equally; do not skip parts or give some parts more detail than others.
Images appear as [IMAGE] and are not visible to you; do not describe or guess their content.
Return ONLY a JSON object.

Chapter text:
{chapter}
"""

INSTR = {
 "glossary": 'Task: list every term, signal name, message name or abbreviation that this text itself defines or explains.\n'
             'Return {"items": [{"term": "...", "definition": "the spec\'s own words, copied exactly", '
             '"aliases": ["other names the spec itself states"], "section": "number on the nearest heading above it, as printed, or empty", '
             '"uncertain": "" or a short reason}]}',
 "rules": 'Task: list every statement that sets a requirement, constraint, invariant, ordering, address mapping, '
          'replacement behavior, or reset/initialization assumption.\n'
          'Return {"items": [{"kind": one of ' + json.dumps(DESIGN["rule_kinds"]) + ', "text": "the spec\'s sentence(s), copied exactly", '
          '"section": "number on the nearest heading above it, as printed, or empty", "uncertain": "" or a short reason}]}',
}

import hashlib
FORMATS = pathlib.Path("data/spec/FORMATS.md").read_text(encoding="utf-8")
FORMATS_SHA = hashlib.sha256(FORMATS.encode()).hexdigest()[:12]
kind = sys.argv[1]
parts = chapters()
want = [int(x) for x in sys.argv[2:]] or list(range(1, len(parts) + 1))
RAW.mkdir(parents=True, exist_ok=True)

for n in want:
    prompt = ("Your output must follow this file-format specification exactly. "
              "Do not add, rename or drop fields.\n<formats>\n" + FORMATS + "\n</formats>\n\n"
              + COMMON.format(chapter=parts[n - 1]) + "\n" + INSTR[kind])
    try:
        raw = vlm_client.ask(prompt, None, max_tokens=3000)
    except Exception as e:
        print(f"part {n}: FAILED, rerun it later: {str(e)[:150]}")
        continue
    rec = {"model": vlm_client.MODEL, "formats_sha": FORMATS_SHA, "prompt": prompt, "raw_text": raw, "parsed": None}
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        rec["parsed"] = json.loads(m.group(0))
    except Exception as e:
        print(f"chapter {n}: PARSE FAILED ({e}); raw text saved")
    (RAW / f"{kind}_ch{n}.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
    if rec["parsed"]:
        print(f"chapter {n}: {len(rec['parsed'].get('items', []))} items")

# assemble from every saved chapter file for this kind
items = []
for f in sorted(RAW.glob(f"{kind}_ch*.json"), key=lambda f: int(re.search(r"_ch(\d+)", f.stem).group(1))):
    n = int(re.search(r"_ch(\d+)", f.stem).group(1))
    p = json.loads(f.read_text(encoding="utf-8"))["parsed"]
    for it in (p or {}).get("items", []):
        items.append((n, it))

out, seen = [], set()
for n, it in items:
    chapter = norm(parts[n - 1])
    sec = it.get("section") or "?"
    why = ["page pending (no page mapping yet)"]
    if it.get("uncertain"):
        why.append("model: " + it["uncertain"])
    if kind == "rules":
        k = it.get("kind")
        if k not in DESIGN["rule_kinds"]:
            why.append(f"kind '{k}' not in design.yaml")
            k = "UNCLEAR"
        txt = it.get("text", "")
        if norm(txt) not in chapter:
            why.append("text not found verbatim in spec text (may be paraphrased)")
        why.append("applies_to IDs pending")
        out.append({"rule_id": f"R_{len(out) + 1:03d}", "kind": k, "text": txt, "applies_to": [],
                    "source": f"sec{sec}/p?", "confidence": "unreviewed", "flag_reason": "; ".join(why)})
    else:
        term = it.get("term", "")
        if term.lower() in seen:
            continue
        seen.add(term.lower())
        d = it.get("definition", "")
        if norm(d) not in chapter:
            why.append("definition not found verbatim in spec text (may be paraphrased)")
        why.append("refers_to IDs pending")
        out.append({"term": term, "definition": d, "aliases": it.get("aliases", []), "refers_to": [],
                    "source": f"sec{sec}/p?", "confidence": "unreviewed", "flag_reason": "; ".join(why)})

header = "# DRAFT, UNREVIEWED. Not for reviewed/. Page numbers and ID references are pending.\n"
(OUT / f"{kind}.yaml").write_text(header + yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=1000),
                                  encoding="utf-8")
print(f"wrote {OUT / (kind + '.yaml')}: {len(out)} entries")
