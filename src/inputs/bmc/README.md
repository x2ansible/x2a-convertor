# BladeLogic input: knowledge graph

This package turns **one extracted BladeLogic export** into a migration plan. This document describes it as a graph: the entities in an export, the facts each entity can establish, and how the code and agents connect them.

The input is one export directory with a `blexport.xml`. Package descriptors (`bldeploy.xml`) are read only when bundled inside that export; a standalone `bldeploy.xml` (a package export without `blexport.xml`) is not supported yet and is rejected with a clear error. A directory containing multiple exports is not one module. `Technology.BMC` ("BladeLogic") is registered to `BMCSubagent` in `src/utils/technology_registry.py`, so the regular analyze step runs this graph.

## 1. Export domain graph

```mermaid
graph LR
    Manifest[blexport.xml] -->|source_key| Entry[Entry job or depot object]
    Entry -->|membership + sequence| Child[Batch child job]
    Child -->|jobId + jobVersionId| Entry
    Entry -->|versioned binding| Depot[Depot script]
    Depot -->|file location| File[files/scripts/*.nsh]
    Depot -->|parameter definitions| Param[Script parameters]
    Entry -->|runtime script inputs / options| Param
    Entry -->|job-linked trigger| Schedule[Schedule]
    Mapping[mapping.xml] -->|grouped object mapping| Group[Import group]
    Mapping -->|grammar mapping| Grammar[Grammar translation]
    Group -.->|name, type, group_id match| Entry
```

| Entity | Identified by | Establishes | Does not establish |
| --- | --- | --- | --- |
| Manifest | `blexport.xml` | The object inventory and the entry (`source_key`) | Anything outside this export |
| Object record | Object ID (`O...`), class, `objectTypeId` | An instance and its fields | A field listed under "other fields" has an undisclosed value |
| Stored link | `R...` (relationship declaration) : `O...` (target instance) | A reference to a target instance | A declaration alone is not a binding |
| Versioned key | `{prefix}Id` + `{prefix}VersionId` | A join to one version of an object | A key with a missing part never joins |
| Batch membership | Non-deleted membership record + sequence | Child order in a batch job | Link direction is not order |
| Member at another version | The recorded `jobVersionId` is not exported; exactly one active job has that `jobId` | The likely member, joined by `jobId` and labelled `membership names vX, export holds only vY` | That the exported version is the one the batch ran; with several exported versions nothing is joined |
| Depot binding | Job -> depot versioned key | Which script a job is configured with | That the script ran |
| File location | Depot -> bundled file path | Where the script body is in the export | Execution host or target filesystem path |
| Parameter definition | Owned by the depot version | Name, default, flags | Effective argument in a live run |
| Option record | Owned by a job or depot version | A recorded option for that owner | That a job inherits a depot option |
| Trigger | Job-linked schedule record | Cadence, timezone, enabled state | A schedule property alone is not a trigger |
| Grouped mapping row | `mapping.xml` row index | Import destination in the BladeLogic group tree | Script location or target machines |
| Grammar mapping row | `mapping.xml` row index | Translation of a grammar name | Placement or execution |

### Worked example: AutoLocate

The job and its depot script are both named `AutoLocate`, so the mapping has two rows that must be told apart by type and `group_id`:

| Question | Path through the graph | Answer |
| --- | --- | --- |
| Where would BladeLogic import the job? | job `O3995` (`SNSHScriptJob`, `NSH_SCRIPT_JOB`, `group_id=2187600`) -> `mapping.xml grouped_object_mapping[2]` | Import group `/ZipKits/AutoLocate` |
| Which script is the job configured to run? | job `O3995` -> binding `O4014` -> depot `O4015` -> locations `O4020`/`O4021` | `files/scripts/2512333.1_AutoLocate.nsh` |

The import group is not a filesystem path or a target, and the script path is a configured path, not evidence of a successful run.

### Evidence rules

- Inventory is not execution: a bundled file that no binding or location reaches is not a step of the job.
- Distinguish explicit false, inherited, withheld and not evidenced. Skip flags alone do not establish an effective argument.
- Never put recorded values in a prompt or infer a property write from a name. Prompts show a recorded value as `<recorded; shown in Parameters and Options>`: it is known (the harness prints it), not missing, so agents must not call it unknown or ask the owner for it.
- `mapping.xml` import groups and grammar names are BladeLogic placements, not local paths. The plan prompt tells the writer never to point a filesystem check at one.
- Without a job-linked trigger the schedule is unknown; never assume midnight or automatic activation.
- A missing, malformed or oversized `mapping.xml` is a gap, not a reason to discard the manifest. Only the selected manifest's sibling `mapping.xml` is used; unknown elements are counted, not interpreted.

## 2. Workflow graph

```mermaid
graph LR
    START --> load
    load -->|ok| blueprint[BlueprintAgent]
    blueprint -->|ok| analyze_scripts[NshAnalysisService per script]
    analyze_scripts -->|ok| migration_plan[BLExportExpert]
    migration_plan -->|ok| render
    render --> END
    load -->|failed| END
    blueprint -->|failed| END
    analyze_scripts -->|failed| END
```

| Node | Reads from `BMCState` | Writes to `BMCState` | Uses a model |
| --- | --- | --- | --- |
| `load` | `path` | `export`, `script_paths` | No |
| `blueprint` | `export`, `script_paths` | `blueprint`, `evidence`, `requested_scripts`, `mapping_evidence` | Yes |
| `analyze_scripts` | `script_worklist()` (`script_paths` + `requested_scripts`) | `analyzed_scripts` | Yes, one script at a time |
| `migration_plan` | `blueprint`, `mapping_evidence`, `export`, `analyzed_scripts` | `narrative` | Yes |
| `render` | `narrative`, `export`, `analyzed_scripts` | `plan` | No |

Any failed node ends the graph and `BMCSubagent.invoke` raises with the failure reason.

- **load** reads the export with `defusedxml` and resolves the scripts the entry configures (entry, versioned batch memberships, job/depot bindings, file locations). An unreadable export fails the run before any agent starts.
- **BlueprintAgent** starts from `source_key` and an index of class counts, input owners, bindings, batch sequence and bundled files. Individual records are not pasted into its prompt; an omitted detail is not evidence of absence. It has no raw filesystem or shell tool.
- **NshAnalysisService** analyzes each worklist script statically, never executes it, and records caller inputs, conditions, reads, writes and effects with line references (`NshAnalysis`, `NshStep`, `NshInputVariable`).
- **BLExportExpert** (`invoke_llm`, `bmc_plan_*`) fills in the migration-plan template shared with the Chef and Puppet inputs, given in the task prompt: TLDR, Service Type and Instances (with Configured Instances), File Structure (harness list copied verbatim), the entry-file walkthrough, Dependencies, Credentials, Checks for the Migration (Files to verify, Service endpoints to check, Templates rendered, Behavior parity) and `## Pre-flight checks:` (one read-only Bash block with a named, cited check and an `# Expected:` comment per evidenced end state on the target, such as a package installed, a service active, a file with its mode or a compliance rule's property; one sentence when the job leaves no observable end state). The Markdown is used as is, never parsed; an empty answer fails the step.
- **render** (`BMCState.render_plan`) fills the document template `bmc_plan_document.j2`: the narrative as written, followed by the job tree, the template content (when a job is bound to a template), one walkthrough per analyzed script under Script Walkthroughs. Python appends the canonical [Parameters and Options](SPECIFICATION.md) section.

## 3. Agent and tool graph

| Agent | Prompts | Tools | Output |
| --- | --- | --- | --- |
| `BlueprintAgent` (`blexport.py`) | `bmc_blueprint_system`, `bmc_blueprint_task`, `bmc_graph_evidence` | `inspect_export`, `inspect_mapping`, `blexport_doc`, `request_nsh_analysis` | Markdown discovery handoff |
| `NshAnalysisService` (`nsh.py`) | `bmc_nsh_analysis_system`, `bmc_nsh_analysis_task` | None | `NshAnalysis` (structured) |
| `BLExportExpert` (`analyzer.py`) | `bmc_plan_system`, `bmc_plan_task` | None | Markdown summary (from the template) |

| Tool | Class | Reads | Records into `BlueprintEvidence` |
| --- | --- | --- | --- |
| `inspect_export` | `InspectExportTool` | Redacted object records by ID or class (`ExportInventory`) | No |
| `inspect_mapping` | `InspectMappingTool` | `mapping.xml` rows by object ID, name, group, type or grammar, paged | Yes, mapping lookups |
| `blexport_doc` | `BLExportDocTool` | `blexport_docs.json` catalog of `objectTypeId` / `operatorId` meanings | No |
| `request_nsh_analysis` | `RequestNshAnalysisTool` | An exact inventoried path, object ID and question | Yes, candidate scripts |

Tool results the plan writer needs are recorded in `BlueprintEvidence` as the tools run, so they survive conversation summarization. Requested scripts are labeled as inspected candidates, not as steps the job executes. Paths in model prose are never opened.

## 4. Plan content graph

| Plan section | Produced by | Grounded in |
| --- | --- | --- |
| TL;DR, Service Type and Instances, Module Explanation (entry walkthrough) | `BLExportExpert` | Manifest object IDs, mapping rows |
| File Structure | `BLExportExpert`, verbatim from `BMCState.file_structure` | Export manifest, mapping, analyzed scripts, package descriptors |
| Template Content (only when a job is bound to a template) | Harness, from `TemplateCatalog` | `STemplate`, `SExtendedObjectClass`, `STemplatePart`, `SComplianceRuleGroupRule` / `SComplianceRule` records |
| Job Tree | Harness, from `JobTree` | Batch membership records and sequence, job/depot and job/template bindings, job option records |
| Per-script walkthroughs | Harness, from `AnalyzedScript` | Script path and line ranges |
| Dependencies, Credentials | `BLExportExpert` | Evidenced files, programs, credential references |
| Migration checks | `BLExportExpert` | Evidenced outputs, side effects and branches |
| Pre-flight checks | `BLExportExpert` | Read-only Bash checks of the outcome on the target (traced to a script step, template rule or package action) with the expected observation |
| Parameters and Options | `InputSpecification` / `SectionRenderer` | `ScriptParameters`, values via `RecordedValue`; each job heading cites its `JobTree` position when the export has batch membership |

The plan distinguishes three things: what the source defines (with file and row, object ID or line), what the migration must preserve (with an observable parity check), and what an operator should verify before enabling it.

Values are never put in analysis prompts. The Python-rendered Parameters and Options section shows defaults, overrides and option values as code spans, except for parameters whose names suggest a secret (password, token, credential, ...). The plan file, and any migrate step that reads it, therefore contains those values.

## 5. Code graph

```mermaid
graph TD
    analyzer[analyzer.py BMCSubagent] --> state[state.py BMCState]
    analyzer --> blexport[blexport.py BlueprintAgent]
    analyzer --> nsh[nsh.py NshAnalysisService]
    state --> export[export.py BladeLogicExport]
    state --> evidence[evidence.py BlueprintEvidence]
    export --> index[index.py ObjectIndex]
    export --> graph_[graph.py ExecutionGraph]
    graph_ --> jobs[jobs.py JobTree]
    graph_ --> templates[templates.py TemplateCatalog]
    export --> params[parameters.py ScriptParameters]
    export --> inventory[inventory.py ExportInventory]
    export --> mapping[mapping.py ImportMapping]
    index --> objects[objects.py ExportObject]
    index --> keys[keys.py VersionKey / SourceKey]
    state --> spec[specification.py InputSpecification]
    spec --> values[values.py RecordedValue]
    blexport --> tools[inspect_tool / mapping_tool / doc_tool / script_tool]
```

| Module | Responsibility |
| --- | --- |
| `consts.py` | Export vocabulary as `StrEnum`s: `ExportFile`, `ObjectClass`, `KeyPrefix`, `ExportField`, `FieldValue`, `SourceKeyFamily`, `MappingElement`. Every module uses these instead of literal names. |
| `export.py` | `BladeLogicExport`: load `blexport.xml` (defusedxml), artifacts, bundled package descriptors and mapping. Data only; joins and views are built on first use. |
| `objects.py` | `ExportObject` and its redaction policy (`describe()`). |
| `keys.py` | `VersionKey` (`{prefix}Id` + `{prefix}VersionId`) and `SourceKey`. A missing part never joins. |
| `index.py` | `ObjectIndex`: lookups by ID, class, versioned owner and incoming link, built once. Joins ignore deleted records. |
| `graph.py` | `ExecutionGraph`, `Membership`, `DepotBinding`, `FileLocation`: entry, batch memberships, job/depot bindings, file locations, referenced scripts. |
| `templates.py` | `TemplateCatalog`, `TemplateContent`, `RuleMember`: for each template bound to a job, its extended object commands, parts (asset paths) and compliance rules in group sequence, for the inventory and the `## Template Content` plan section. Template-bound jobs run no depot script. |
| `jobs.py` | `JobTree`, `JobNode`, `JobFacts`: nested batch membership from the entry in sequence order (cycle-safe, detached batch trees listed separately), each job's depot object (with its `objectTypeId` type name), template and job option IDs (never values), each job's path from the entry, and the `## Job Tree` plan section. |
| `parameters.py` | `ScriptParameters`: definitions, job script inputs, job and depot options, resolved once. |
| `mapping.py` | `ImportMapping`, `MappingRow`: parse and query `mapping.xml`. |
| `inventory.py` | `ExportInventory`: redacted text views for prompts and `inspect_export`. |
| `specification.py` | `InputSpecification` / `SectionRenderer`: render the canonical Parameters and Options section. |
| `values.py` | `RecordedValue`: how recorded values are shown, and which parameter names keep them withheld. |
| `state.py`, `evidence.py` | `BMCState`, `ScriptTask` and the per-run `BlueprintEvidence` collector. |
| `analyzer.py`, `blexport.py`, `nsh.py`, `plan.py` | Workflow, agents and the plan model. |
| `analysis_service.py` | `AnalysisService`: standalone NSH script analysis outside the workflow. |
| `*_tool.py`, `blexport_docs.json` | Blueprint agent tools and the type/operator catalog. |

Tests live in `tests/inputs/bmc/`.
