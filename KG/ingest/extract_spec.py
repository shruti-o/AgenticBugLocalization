#!/usr/bin/env python3
"""Draft spec files with an LLM, following FORMATS.md. Works for any design.

Env: VLM_API_KEY; optional VLM_BASE_URL, VLM_MODEL (same as vlm_client.py)
Output goes to <spec-dir>/drafts/ only. A human reviews before reviewed/.
"""
import argparse
import base64
import csv
import datetime
import json
import os
import re
import sys
from pathlib import Path

import requests
import yaml

# Columns come from FORMATS.md v1, so they are the same for every design.
# name: (file, columns, required columns, ID column)
TARGETS = {
    "glossary": ("glossary.yaml", "term definition aliases refers_to source",
                 "term definition source", "term"),
    "states": ("states.csv", "state_id fsm name description encoding source attrs",
               "state_id fsm name source", "state_id"),
    "events": ("events.csv",
               "event_id fsm name kind observes_message signal description source attrs",
               "event_id fsm name kind source", "event_id"),
    "transitions": ("transitions.csv",
                    "transition_id fsm from event condition to actions emits scenario source attrs",
                    "transition_id fsm from event condition to source", "transition_id"),
    "clauses": ("clauses.csv", "clause_id section title page",
                "clause_id section title page", "clause_id"),
    "messages": ("messages.csv", "message_id name kind description source attrs",
                 "message_id name kind source", "message_id"),
    "signals": ("signals.csv",
                "signal_id name kind width direction description carries source attrs",
                "signal_id name source", "signal_id"),
    "blocks": ("blocks.csv",
               "block_id name parent implements description source attrs",
               "block_id name source", "block_id"),
    "scenarios": ("scenarios.yaml",
                  "scenario_id name fsm trigger condition source steps",
                  "scenario_id name source steps", "scenario_id"),
    "rules": ("rules.yaml", "rule_id kind text applies_to source",
              "rule_id kind text source", "rule_id"),
    "tables": ("tables/tables.yaml", "table inputs outputs description source rows",
               "table inputs outputs source rows", "table"),
}
PREFIX = {"state_id": "ST_", "event_id": "EV_", "transition_id": "TR_",
          "message_id": "MSG_", "signal_id": "SIG_", "block_id": "BLK_",
          "scenario_id": "SC_", "rule_id": "R_"}
KIND_KEY = {"events": "event_kinds", "messages": "message_kinds", "signals": "signal_kinds",
            "rules": "rule_kinds"}

SYSTEM = """You extract data from a hardware design specification.
Follow FORMATS.md exactly. Use only what the spec says: no textbook knowledge.
Leave a field empty if the spec is silent. Use UNCLEAR if you cannot tell.
Extract every section with the same level of detail.
Reuse IDs from the existing files when referring to the same thing.
Reply with ONLY a JSON array of objects, no prose."""


def call_llm(prompt, max_tokens, images=()):
    base = os.environ.get("VLM_BASE_URL", "https://chat-api.tamu.ai").rstrip("/")
    url = f"{base}/api/chat/completions"
    content = prompt
    if images:
        content = [{"type": "text", "text": prompt}]
        for img in images:  # a file path, or PNG bytes rendered from the PDF
            if isinstance(img, bytes):
                mime, data = "image/png", img
            else:
                mime = "image/png" if img.lower().endswith(".png") else "image/jpeg"
                data = Path(img).read_bytes()
            url_data = f"data:{mime};base64,{base64.b64encode(data).decode()}"
            content.append({"type": "image_url", "image_url": {"url": url_data}})
    r = requests.post(
        url,
        headers={"Authorization": f"Bearer {os.environ['VLM_API_KEY']}"},
        json={"model": os.environ.get("VLM_MODEL", "claude-opus-4.1"), "temperature": 0,
              "max_tokens": max_tokens, "stream": True,
              "messages": [{"role": "system", "content": SYSTEM},
                           {"role": "user", "content": content}]},
        timeout=600, stream=True,
    )
    if not r.ok:
        sys.exit(f"API error {r.status_code}: {r.text[:500]}")
    r.encoding = "utf-8"
    text, finish, other = "", None, []
    for line in r.iter_lines(decode_unicode=True):
        if not line.startswith("data:"):
            other.append(line)
            continue
        if "[DONE]" in line:
            finish = finish or "done"
            break
        for c in json.loads(line[5:]).get("choices", []):
            text += c.get("delta", {}).get("content") or ""
            finish = c.get("finish_reason") or finish
    if not text:  # gateway ignored streaming, or sent an error
        body = "\n".join(other)
        try:
            choice = json.loads(body)["choices"][0]
        except (ValueError, KeyError, IndexError):
            sys.exit(f"Unexpected reply: {body[:500]}")
        text, finish = choice["message"]["content"], choice.get("finish_reason")
    elif finish is None:
        sys.exit("Stream ended early. Rerun this target.")
    if finish == "length":
        sys.exit("Reply was cut off. Rerun with a larger --max-tokens.")
    return text


def parse_json_array(text):
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end < start:
        raise ValueError("no JSON array in reply")
    rows = json.loads(text[start:end + 1])
    if not all(isinstance(x, dict) for x in rows):
        raise ValueError("array items must be objects")
    return rows


def pdf_page_images(pdf_path):
    import pymupdf
    with pymupdf.open(pdf_path) as doc:
        return [page.get_pixmap(dpi=110).tobytes("png") for page in doc]


def load_spec(md_path, pdf_path):
    spec = ""
    if md_path:
        md = Path(md_path).read_text(encoding="utf-8")
        # drop embedded base64 images, they are huge and unreadable as text
        md = re.sub(r"data:image/[^;]+;base64,[A-Za-z0-9+/=]+", "image-removed", md)
        spec = f"<spec_markdown>\n{md}\n</spec_markdown>"
    if pdf_path:
        from pypdf import PdfReader
        pages = [f"=== PAGE {i} ===\n{p.extract_text() or ''}"
                 for i, p in enumerate(PdfReader(pdf_path).pages, 1)]
        spec += ("\n<pdf_pages>\nThis is the spec text, also useful for page numbers.\n"
                 + "\n".join(pages) + "\n</pdf_pages>")
    return spec


def existing_files(drafts, reviewed, skip):
    """Already-made files, so IDs stay consistent. Reviewed wins over draft."""
    found = {}
    for folder in (drafts, reviewed):
        for p in sorted([*folder.glob("*"), *folder.glob("tables/*.yaml")]):
            if p.suffix in (".csv", ".yaml") and p.name != skip:
                found[p.name] = p.read_text(encoding="utf-8")
    return "\n".join(f"<file name='{n}'>\n{t}\n</file>" for n, t in found.items())


def check(name, rows, design):
    fsms = design.get("fsms", [])
    _, _, required, id_col = TARGETS[name]
    problems, seen = [], set()
    for i, row in enumerate(rows, 1):
        rid = str(row.get(id_col, ""))
        where = f"row {i} ({rid or '?'})"
        if fsms and row.get("fsm") and row["fsm"] not in fsms:
            problems.append(f"{where}: fsm '{row['fsm']}' not in design.yaml")
        for col in required.split():
            if row.get(col) in (None, "", []):
                problems.append(f"{where}: missing {col}")
        if rid in seen:
            problems.append(f"{where}: duplicate ID")
        seen.add(rid)
        if id_col in PREFIX and not rid.startswith(PREFIX[id_col]):
            problems.append(f"{where}: ID should start with {PREFIX[id_col]}")
        src = str(row.get("source", ""))
        pattern = r"sec[\w.]+(/p\d+)?(/(table|fig)[\w.-]+)?"
        if name != "clauses" and not all(
                re.fullmatch(pattern, s) for s in src.split(";")):
            problems.append(f"{where}: bad source '{src}'")
        allowed = design.get(KIND_KEY.get(name, ""), [])
        if allowed and row.get("kind") and row["kind"] not in allowed:
            problems.append(f"{where}: kind '{row['kind']}' not in design.yaml")
    return problems


def check_refs(drafts, rows):
    """Transitions must point at IDs that exist, in the same FSM."""
    def load(filename, key):
        path = drafts / filename
        if not path.exists():
            return {}
        with path.open(newline="", encoding="utf-8") as f:
            return {r[key]: r for r in csv.DictReader(f)}

    states = load("states.csv", "state_id")
    events = load("events.csv", "event_id")
    messages = load("messages.csv", "message_id")
    problems, seen = [], set()
    for r in rows:
        rid = r.get("transition_id")
        for col, table in (("from", states), ("to", states), ("event", events)):
            ref = table.get(r.get(col))
            if ref is None:
                problems.append(f"{rid}: {col} '{r.get(col)}' does not exist")
            elif ref.get("fsm") != r.get("fsm"):
                problems.append(f"{rid}: {col} '{r.get(col)}' is in another FSM")
        emits = r.get("emits") or []
        for m in emits.split(";") if isinstance(emits, str) else emits:
            if m not in messages:
                problems.append(f"{rid}: emits unknown message '{m}'")
        key = tuple(str(r.get(c)) for c in ("fsm", "from", "event", "condition"))
        if key in seen:
            problems.append(f"{rid}: same fsm, from, event and condition as another row")
        seen.add(key)
    return problems


def write_tables(path, rows):
    """One CSV per lookup table plus the tables.yaml index. Returns problems."""
    index, problems = [], []
    for t in rows:
        name = str(t.get("table", ""))
        if not re.fullmatch(r"\w+", name):
            problems.append(f"skipped table with unusable name '{name}'")
            continue
        cols = list(t.get("inputs") or []) + list(t.get("outputs") or [])
        data = t.get("rows") or []
        for i, row in enumerate(data, 1):
            if set(row) - {"source"} != set(cols):
                problems.append(f"{name} row {i}: columns differ from inputs/outputs")
        with (path.parent / f"{name}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols + ["source", "confidence", "flag_reason"],
                               extrasaction="ignore")
            w.writeheader()
            for row in data:
                w.writerow({"source": t.get("source", ""), **row})
        index.append({k: v for k, v in t.items() if k != "rows"})
    path.write_text(yaml.safe_dump(index, sort_keys=False, allow_unicode=True),
                    encoding="utf-8")
    return problems


def write(path, name, rows):
    cols = TARGETS[name][1].split() + ["confidence", "flag_reason"]
    if path.suffix == ".yaml":
        path.write_text(yaml.safe_dump(rows, sort_keys=False, allow_unicode=True),
                        encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({k: ";".join(map(str, v)) if isinstance(v, list) else v
                        for k, v in row.items()})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("targets", nargs="*", metavar="target",
                    help="default: all. " + ", ".join(TARGETS))
    ap.add_argument("--md", help="optional markdown of the spec")
    ap.add_argument("--pdf", help="spec PDF, used for page numbers")
    ap.add_argument("--formats", help="default: <spec-dir>/FORMATS.md")
    ap.add_argument("--spec-dir", default="data/spec")
    ap.add_argument("--max-tokens", type=int, default=16000)
    ap.add_argument("--force", action="store_true", help="overwrite drafts")
    ap.add_argument("--refine", action="store_true",
                    help="revise the current draft (old one is backed up)")
    ap.add_argument("--image", action="append", default=[],
                    help="figure to send with the prompt, repeatable")
    args = ap.parse_args()
    if not (args.md or args.pdf):
        ap.error("give --pdf (or --md)")
    unknown = [t for t in args.targets if t not in TARGETS]
    if unknown:
        ap.error(f"unknown target: {', '.join(unknown)}")
    if args.refine and not args.targets:
        ap.error("--refine needs a target")
    # in dependency order: later files refer to IDs in earlier ones
    args.targets = args.targets or (
        "clauses states events messages signals transitions tables "
        "scenarios blocks rules glossary").split()
    if args.refine and "tables" in args.targets:
        sys.exit("--refine does not support tables")

    root = Path(args.spec_dir)
    drafts, reviewed = root / "drafts", root / "reviewed"
    drafts.mkdir(parents=True, exist_ok=True)
    formats = Path(args.formats or root / "FORMATS.md").read_text(encoding="utf-8")
    design_text = (root / "design.yaml").read_text(encoding="utf-8")
    design = yaml.safe_load(design_text)
    spec = load_spec(args.md, args.pdf)
    pages = []
    if args.pdf and (not args.md or "tables" in args.targets):
        pages = pdf_page_images(args.pdf)

    for name in args.targets:
        filename, cols, _, _ = TARGETS[name]
        out = drafts / filename
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists() and not (args.force or args.refine):
            print(f"skip {out}: exists (use --force)")
            continue
        prompt = (
            f"<formats>\n{formats}\n</formats>\n"
            f"<design>\n{design_text}\n</design>\n"
            f"{spec}\n"
            f"<existing>\n{existing_files(drafts, reviewed, filename)}\n</existing>\n"
            f"Produce every row of {filename}. Keys: {cols.replace(' ', ', ')}, "
            "confidence (high/medium/low), flag_reason."
        )
        if name == "tables":
            prompt += (" One object per lookup table the spec gives, including "
                       "tables that map an index to a storage location or layout "
                       "(not plain lists of signals or terms). Two separate "
                       "tables under one caption are two objects. Keep only "
                       "rows that are printed; do not expand '...'. inputs and "
                       "outputs are lists of column names; rows is a list of objects "
                       "keyed by exactly those names, values copied as written "
                       "including x. table is a name using letters, digits and _. "
                       "Return [] if the spec has no lookup tables.")
        if args.refine:
            if not out.exists():
                sys.exit(f"nothing to refine: {out}")
            old = out.read_text(encoding="utf-8")
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            (drafts / f"{filename}.{stamp}.bak").write_text(old, encoding="utf-8")
            if name == "glossary":
                prompt += (
                    f"\n<current_draft>\n{old}\n</current_draft>\n"
                    "Return every entry of this draft. Where definition is empty "
                    "or unclear, write a short one from the spec, including how "
                    "the term is used in transitions, signal descriptions, "
                    "figures, tables and procedures, even if no sentence defines "
                    "it outright. For these, put 'definition inferred by model "
                    "from spec usage' in flag_reason and cite the sections used "
                    "in source. Leave it empty only if the usage does not show "
                    "the meaning. No outside knowledge."
                )
            else:
                prompt += (
                f"\n<current_draft>\n{old}\n</current_draft>\n"
                "Revise this draft against the whole spec, including implementation "
                "sections. Assign each fsm from what the spec says triggers the "
                "event. Each FSM has its own state IDs, ST_<FSM>_<NAME>. Fill "
                "conditions and actions the spec states, and put messages in emits "
                "by ID. Cite every section used in source. Do not drop rows or "
                "change from/to to match textbook behavior. If the text and a "
                "figure disagree, keep the figure value and say so in flag_reason."
                )
        prompt += (" Page numbers are optional: in source, write only the section "
                   "(sec2.1) if the page is unknown. Never write p?.")
        images = list(args.image)
        if pages and not images and (name == "tables" or not args.md):
            images = pages
            prompt += (" The attached images are the PDF pages in order. Read figures "
                       "and tables from the images, not the extracted text.")
        if name == "states":
            prompt += (" Give each FSM its own row per state, with ID "
                       "ST_<FSM>_<NAME>.")
        print(f"{name}: calling model ({len(prompt):,} characters)...")
        reply = call_llm(prompt, args.max_tokens, images)
        (drafts / f"{name}.raw.txt").write_text(reply, encoding="utf-8")
        try:
            rows = parse_json_array(reply)
        except ValueError as e:
            sys.exit(f"Could not parse reply ({e}). See {drafts}/{name}.raw.txt")
        for row in rows:  # drop page placeholders carried over from old drafts
            if isinstance(row.get("source"), str):
                row["source"] = row["source"].replace("/p?", "")
        extra = []
        if name == "tables":
            extra = write_tables(out, rows)
        else:
            write(out, name, rows)
        problems = check(name, rows, design) + extra
        if name == "transitions":
            problems += check_refs(drafts, rows)
        print(f"wrote {out}: {len(rows)} rows, {len(problems)} problems")
        for p in problems:
            print("  -", p)


if __name__ == "__main__":
    main()

