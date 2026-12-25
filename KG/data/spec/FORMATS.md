# FORMATS.md: Spec File Formats (v1)


This file is the **blueprint** for every spec file we feed into the KG. It defines the shape only: which
files exist, their columns, and how to write them. The content of every row comes from the spec.


It is the contract between **Spec Extraction** (writes the files) and **Neo4j** (reads them). If both follow
it, combining is just swapping placeholder files for real ones.


**Principle:** the KG states what the spec says, in the clearest form for an agent. Nothing is added,
selected, highlighted, or worded based on knowledge of any bug.


Examples below use placeholder names (`ST_A`, `EV_X`, `SIG_REQ`) on purpose. Do not copy them as data.


---


## 1. Queries the KG must answer


Every column exists because one of these needs it.


| # | Query (kg_tools) | Answers |
|---|---|---|
| Q1 | `next_state(fsm, state, event)` | all specified outcomes with conditions, actions, messages |
| Q2 | `expected_states(accesses)` | replays an ordered list of events through Q1 |
| Q3 | `messages_for(fsm, state, event)` | which messages/requests the spec says are issued |
| Q4 | `scenario_steps(scenario)` | ordered steps and the signals set or waited on |
| Q5 | `find_scenario(event, condition)` | which procedure applies |
| Q6 | `signal_info(signal)` | spec meaning, and which steps use it |
| Q7 | `rules_for(id)` | rules on a state, signal, scenario, etc. |
| Q8 | `table_lookup(table, inputs)` | any lookup table in the spec |
| Q9 | `where_specified(function)` | which block the spec says implements it |
| Q10 | `lookup(term)`, `source_of(id)` | glossary and spec location |


---


## 2. Folder layout


```
data/spec/
├── design.yaml           design-specific settings (allowed values)
├── drafts/               VLM/MinerU output, may contain UNCLEAR, NEVER loaded
└── reviewed/             human-approved files, the only input to the KG
   ├── clauses.csv
   ├── states.csv
   ├── events.csv
   ├── transitions.csv
   ├── messages.csv
   ├── signals.csv
   ├── blocks.csv
   ├── scenarios.yaml
   ├── rules.yaml
   ├── glossary.yaml
   ├── tables/
   │   ├── tables.yaml        index of lookup tables
   │   └── <table_name>.csv
   └── manifest.yaml     who reviewed each file and when
```


- `drafts/` files use the same columns as `reviewed/`, plus `confidence` and `flag_reason`.
- A file moves to `reviewed/` only after a human approves it and signs it in `manifest.yaml`.


---


## 3. Global conventions


| Topic | Rule |
|---|---|
| Encoding | UTF-8, comma-separated, one header row, quote cells containing commas |
| IDs | Prefix + name or number, uppercase, no spaces: `ST_`, `EV_`, `MSG_`, `SIG_`, `TR_`, `R_`, `SC_`, `BLK_` |
| IDs are permanent | Never reuse or rename an ID. A removed ID stays retired. |
| References | Always by ID, never by name |
| Names | Exactly as written in the spec |
| Lists in one cell | `;` with no spaces: `SIG_A;SIG_B` |
| Empty cell | The spec does not say |
| `unspecified` | The spec explicitly says it is not specified |
| `unconditional` | The spec clearly says it always happens (only in `condition`) |
| `UNCLEAR` | Drafts only. Rejected in `reviewed/` |
| Never invent | Not in the spec = empty. No textbook knowledge, no RTL, no debug knowledge. |
| Completeness | Extract the whole spec section evenly. Do not extract some parts in more detail than others. |
| Neutral wording | Use the spec's words. No notes like "important", "often wrong", "check this". |
| `source` | Required on every row: `sec<section>/p<page>[/table<N>\|/fig<N>]`. Several: `;` |
| `attrs` | Optional last column on every CSV: `key=value;key=value` |


---


## 4. design.yaml


A new design changes only this file, not the code. Values below are for our MESI design.


```yaml
design: mesi_l1
spec_version: "<title / revision of the spec PDF>"
fsms: [proc, snoop]                 # FSMs defined by the spec
state_reset: {proc: <id>, snoop: <id>}
event_kinds: [processor, snoop]
message_kinds: [bus_request, l2_request, response]
signal_kinds: [control, address, data, status]
signal_directions: [input, output, inout]
rule_kinds: [invariant, transition, ordering, address_map, replacement]
step_kinds: [set, clear, wait, decide, transfer]
actors: [proc_side, snoop_side, arbiter, l2, other_l1]
```


---


## 5. CSV files


### clauses.csv


| Column | Req | Meaning |
|---|---|---|
| clause_id | yes | Same string used in `source` |
| section | yes | Section number |
| title | yes | Section title |
| page | yes | Page |


### states.csv


| Column | Req | Meaning |
|---|---|---|
| state_id | yes | Unique ID (one per FSM) |
| fsm | yes | From `design.yaml` |
| name | yes | As in the spec |
| description | no | Spec's description |
| encoding | no | Only if the spec defines it |
| source | yes | |


### events.csv


| Column | Req | Meaning |
|---|---|---|
| event_id | yes | Unique ID |
| fsm | yes | FSM that reacts to it |
| name | yes | As in the spec |
| kind | yes | From `design.yaml` |
| observes_message | no | If the event is observing a message, its ID |
| signal | no | Signal that indicates it, if the spec says |
| description | no | |
| source | yes | |


If the spec treats variants of an event differently (e.g. hit vs miss), they are separate events.


### messages.csv


| Column | Req | Meaning |
|---|---|---|
| message_id | yes | Unique ID |
| name | yes | As in the spec |
| kind | yes | From `design.yaml` |
| description | no | |
| source | yes | |


### transitions.csv


| Column | Req | Meaning |
|---|---|---|
| transition_id | yes | Unique ID |
| fsm | yes | From `design.yaml` |
| from | yes | State ID |
| event | yes | Event ID |
| condition | yes | Guard in the spec's words, `unconditional`, or `unspecified` |
| to | yes | State ID |
| actions | no | What the spec says happens, `;`-separated |
| emits | no | Message IDs |
| scenario | no | Scenario ID that details the steps |
| source | yes | |


Rules:
- **"A or B causes it" = one row per event.** Each trigger is explicit.
- **"A and B together cause it" = one row**, with both written in `condition`.
- **Several outcomes for one (fsm, from, event)** are separate rows with different conditions.
- Conditions in the spec's words, not rewritten into logic.


```
transition_id,fsm,from,event,condition,to,actions,emits,scenario,source
TR_001,fsmA,ST_A,EV_X,condition 1 as worded in spec,ST_B,,MSG_P,,figN/pN
TR_002,fsmA,ST_A,EV_X,condition 2 as worded in spec,ST_C,,MSG_P,,figN/pN
TR_003,fsmA,ST_B,EV_Y,unconditional,ST_A,action text,,SC_01,secN/pN
```


### signals.csv


| Column | Req | Meaning |
|---|---|---|
| signal_id | yes | Unique ID |
| name | yes | As in the spec |
| kind | no | From `design.yaml` |
| width | no | If the spec gives it |
| direction | no | If the spec gives it |
| description | no | Spec's description |
| carries | no | Message IDs, only if the spec says so |
| source | yes | |


Only signals the spec defines. RTL-only names go in `name_map.yaml` (separate).


### blocks.csv


| Column | Req | Meaning |
|---|---|---|
| block_id | yes | Unique ID |
| name | yes | As in the spec |
| parent | no | Block ID of the containing block |
| implements | no | IDs it implements: FSMs, tables, scenarios |
| description | no | |
| source | yes | |


Only structure the spec itself states.


---


## 6. YAML files


### scenarios.yaml (ordered procedures)


```yaml
- scenario_id: SC_01
 name: "<scenario title as in the spec>"
 fsm: fsmA
 trigger: EV_X
 condition: "<spec's condition>"
 source: secN/pN
 steps:
   - {n: 1, actor: actor1, kind: set,  signals: [SIG_REQ], text: "<spec's words>"}
   - {n: 2, actor: actor1, kind: wait, signals: [SIG_GNT], text: "<spec's words>"}
   - {n: 3, actor: actor1, kind: set,  signals: [SIG_A, SIG_B], when: "<optional condition>", text: "<spec's words>"}
```


Step fields: `n` (order), `actor`, `kind`, `signals` (IDs), `tables` (lookup tables used),
`when` (optional condition), `text` (spec's words). List every step the spec lists, in its order.


### rules.yaml


```yaml
- rule_id: R_001
 kind: invariant
 text: "<spec's sentence>"
 applies_to: [<IDs>]
 source: secN/pN
```


### glossary.yaml


```yaml
- term: <term>
 definition: "<spec's definition>"
 aliases: [<other names in the spec>]
 refers_to: [<IDs>]
 source: secN/pN
```


### tables/tables.yaml + tables/*.csv


```yaml
- table: <table_name>
 inputs: [<column>]
 outputs: [<column>]
 description: "<spec's caption>"
 source: secN/pN/tableN
```


Each CSV has the input columns, output columns and `source`. Copy values exactly as in the spec,
including don't-cares (`x`).


### manifest.yaml (human sign-off, checked by Gate 3)


```yaml
- file: transitions.csv
 reviewed_by: <name>
 reviewed_on: <YYYY-MM-DD>
 spec_version: "<same as design.yaml>"
 rows: <count>
 notes: "<what was changed from the draft>"
```


---


## 7. How files become the graph


| File | Nodes | Edges |
|---|---|---|
| clauses.csv | `Clause` | |
| states.csv | `State` | |
| events.csv | `Event` | `OBSERVES` → Message, `INDICATED_BY` → Signal |
| messages.csv | `Message` | |
| transitions.csv | `Transition` | `FROM`, `TO` → State; `TRIGGERS` from Event; `EMITS` → Message; `DETAILED_BY` → Scenario; `TRANSITION` State → State (drawing) |
| signals.csv | `Signal` | `CARRIES` → Message (only if filled) |
| blocks.csv | `Block` | `PART_OF` → Block; `IMPLEMENTS` → Scenario, Table |
| scenarios.yaml | `Scenario`, `Step` | `TRIGGERED_BY` → Event; `HAS_STEP` → Step; `NEXT` Step → Step; `SETS` / `WAITS_FOR` → Signal; `USES` → Table |
| rules.yaml | `Rule` | `CONSTRAINS` → each ID in `applies_to` |
| glossary.yaml | `Term` | `REFERS_TO` → any |
| tables/ | `Table`, `TableRow` | `ROW_OF` → Table |
| every row | | `DEFINED_IN` → Clause |


---


## 8. Validator checks (Gate 3)


- Required columns present and non-empty; IDs unique and correctly prefixed.
- Every reference points to an existing ID of the right type.
- Every `fsm`, `kind`, `actor`, `direction` value is in `design.yaml`.
- Every row has a valid `source`; no `UNCLEAR` in `reviewed/`.
- Same `(fsm, from, event)` rows have different conditions.
- Scenario steps numbered 1..n with no gaps.
- Table rows use only the inputs and outputs in `tables.yaml`.
- Every file in `reviewed/` has a `manifest.yaml` entry.


---


## 9. Changing this format


1. Add optional columns only. Never rename or delete one.
2. Both of us agree before any change.
3. Bump the version and add a changelog line.
4. Update `schema.py` and the validator, fill the new field from the spec, review, wipe and reload.


## 10. Open items


- Does the spec define state encodings? If not, `encoding` stays empty.
- Exact section, page, table and figure numbering of our spec.
- Which lookup tables the spec gives explicitly vs only in prose.


## Changelog


- v0: initial proposal.
- v1: added FSM sides, one-row-per-trigger rule, event variants, scenarios, blocks, lookup tables, query list.

