import csv, json, pathlib, sys

RAW = pathlib.Path("data/spec/drafts/raw")
OUT = pathlib.Path("data/spec/drafts")
FSMS = ["proc", "snoop"]
STATE_NAMES = {"M": "Modified", "E": "Exclusive", "S": "Shared", "I": "Invalid"}
FSM_RULE = None  # decision pending. Later e.g. {"cpu_": "proc", "bus_": "snoop", "invalidate": "snoop"}
KIND_BY_FSM = {"proc": "processor", "snoop": "snoop"}
NO_GUARD = "unconditional"

page, run = sys.argv[1], sys.argv[2]
SOURCE = f"sec2.1.2/p{page}/fig2-1"
data = json.loads((RAW / f"fig2-1_run{run}.json").read_text(encoding="utf-8"))["parsed"]

def fsm_for(event):
    if FSM_RULE:
        for prefix, fsm in FSM_RULE.items():
            if event.startswith(prefix):
                return fsm
    return "UNCLEAR"

def sid(fsm, letter):
    return f"ST_{fsm.upper()}_{letter}"

def write(name, header, rows):
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    print(f"wrote {OUT / name}: {len(rows)} rows")

# states.csv
rows = []
for fsm in FSMS:
    for L in data["states"]:
        rows.append([sid(fsm, L), fsm, STATE_NAMES.get(L, L), "", "", SOURCE,
                     f"letter={L}", "unreviewed",
                     "name wording from figure labels and sec2.1.2 text; one row per FSM per FORMATS; confirm"])
write("states.csv", ["state_id", "fsm", "name", "description", "encoding", "source",
                     "attrs", "confidence", "flag_reason"], rows)

# events.csv
rows, seen = [], []
for a in data["arrows"]:
    ev = a["event"]
    if ev in seen:
        continue
    seen.append(ev)
    fsm = fsm_for(ev)
    kind = KIND_BY_FSM.get(fsm, "UNCLEAR")
    why = ("fsm and kind not stated in the figure; assignment pending" if fsm == "UNCLEAR"
           else "fsm and kind from FSM_RULE; confirm")
    rows.append(["EV_" + ev.upper(), fsm, ev, kind, "", "", "", SOURCE, "", "unreviewed", why])
write("events.csv", ["event_id", "fsm", "name", "kind", "observes_message", "signal",
                     "description", "source", "attrs", "confidence", "flag_reason"], rows)

# transitions.csv
rows = []
for i, a in enumerate(data["arrows"], 1):
    fsm = fsm_for(a["event"])
    def state(L):
        return sid(fsm if fsm != "UNCLEAR" else "UNCLEAR", L)
    cond = a.get("condition_text", "").strip().strip("()").strip()
    why = []
    if fsm == "UNCLEAR":
        why.append("fsm unassigned (decision pending)")
    if not cond:
        cond = NO_GUARD
        why.append("no guard printed in figure; 'unconditional' is the reviewer's call")
    if a["after_slash"].strip() == "--":
        why.append("'--' meaning not defined in spec text; copied as printed")
    if a.get("uncertain"):
        why.append("model: " + a["uncertain"])
    attrs = f"style={a.get('line_style')};color={a.get('line_color')}"
    rows.append([f"TR_{i:03d}", fsm, state(a["from_state"]), "EV_" + a["event"].upper(),
                 cond, state(a["to_state"]), a["after_slash"], "", "", SOURCE,
                 attrs, "unreviewed", "; ".join(why)])
write("transitions.csv", ["transition_id", "fsm", "from", "event", "condition", "to",
                          "actions", "emits", "scenario", "source", "attrs",
                          "confidence", "flag_reason"], rows)

keys = {}
for r in rows:
    keys.setdefault((r[1], r[2], r[3], r[4]), []).append(r[0])
for k, v in keys.items():
    if len(v) > 1:
        print("WARNING same (fsm, from, event, condition):", k, v)
