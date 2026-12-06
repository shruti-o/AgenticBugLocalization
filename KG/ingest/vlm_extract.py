import datetime, json, pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import vlm_client

IMG = "data/spec/derived/mesi_spec_images/img_02.jpg"
MD = "data/spec/mineru_out/mesi_spec.md"
OUT = pathlib.Path("data/spec/drafts/raw")
PROMPT_VERSION = "fig2-1-v1"

def spec_context():
    text = pathlib.Path(MD).read_text(encoding="utf-8")
    line = next(l for l in text.splitlines()
                if l.startswith("The two components of the transition arrows"))
    # prompt-only cleanup of MinerU escapes; the .md file itself is untouched
    return line.replace("\\_", "_").replace("&lt;", "<").replace("&gt;", ">")

PROMPT = """You are extracting a state-transition diagram from a hardware specification.
The image is Figure 2-1. Surrounding spec text:

{context}

Rules:
- Use ONLY the image and the text above. Do not use any knowledge of how MESI normally works.
- Copy every label exactly as printed, including punctuation and underscores.
- Every label on an arrow is its own item. An arrow with two labels gives two items.
- Include self-loops (is_self_loop true, from_state = to_state).
- Do not add arrows that are not drawn. If something is unreadable, write UNCLEAR and say why.

Return ONLY a JSON object with these keys:
"states": list of state names/letters exactly as printed in the circles,
"arrows": list of objects with keys:
  "from_state", "to_state": state letter as printed, or UNCLEAR
  "event": the label text before the "/", exactly as printed
  "after_slash": the label text after the "/", exactly as printed ("--" if that is what is printed)
  "condition_text": any parenthetical such as (shared), exactly as printed, else ""
  "is_self_loop": true or false
  "line_style": "solid" or "dashed" (what you see; no interpretation)
  "line_color": the arrow/label color you see (no interpretation)
  "uncertain": "" or a short reason you are unsure
"""

run = sys.argv[1] if len(sys.argv) > 1 else "1"
prompt = PROMPT.format(context=spec_context())
raw = vlm_client.ask(prompt, IMG, max_tokens=6000)

OUT.mkdir(parents=True, exist_ok=True)
path = OUT / f"fig2-1_run{run}.json"
rec = {"meta": {"prompt_version": PROMPT_VERSION, "model": vlm_client.MODEL,
                "image": IMG, "when": datetime.datetime.now().isoformat()},
       "prompt": prompt, "raw_text": raw, "parsed": None}
m = re.search(r"\{.*\}", raw, re.S)
try:
    rec["parsed"] = json.loads(m.group(0))
except Exception as e:
    print("Could not parse JSON:", e)
path.write_text(json.dumps(rec, indent=2), encoding="utf-8")
print("saved", path)
if rec["parsed"]:
    d = rec["parsed"]
    print("states:", d.get("states"))
    for i, a in enumerate(d.get("arrows", []), 1):
        print(f"{i:2d}. {a['from_state']}->{a['to_state']}  {a['event']} / {a['after_slash']}"
              f"  [{a.get('condition_text','')}]  {a.get('line_style')}/{a.get('line_color')}"
              f"  loop={a.get('is_self_loop')}  ?={a.get('uncertain','')}")
