# Agents.md

This file provides guidance to any software agent (Claude Code, Codex) working with code in this repository.

## Project Overview

X2A Convertor is an AI-powered infrastructure migration tool that converts Chef, Puppet, PowerShell, and Salt configurations to Ansible. It uses LangGraph with LLM-powered agents for analysis and migration.

The system has two major pipelines:

- **Input pipeline** (`src/inputs/`): Technology-specific analyzers that parse source infrastructure code (Chef, Puppet, PowerShell, Salt) and produce a structured migration plan
- **Export pipeline** (`src/exporters/`): Technology-agnostic agents that consume migration plans and produce Ansible roles

## Development Commands

```bash
# Install dependencies
uv sync

# Format + lint
uv run ruff format
uv run ruff check . --fix

# Type checking
uv run pyrefly check

# Dead code detection
make check-deadcode

# Run tests (excludes evals)
uv run pytest -m "not eval"

# Run evals only
uv run pytest -m "eval"

# Full CI check
make ci-check

# Run migration workflow
make name=hello_world run-init      # Step 1: init
make name=hello_world run-analyze   # Step 2: analyze
make name=hello_world run-migrate   # Step 3: migrate
```

## Architecture

### Agent Hierarchy

All agents inherit from `BaseAgent[S: BaseState]` (`src/base_agent.py`), which provides:

- Automatic telemetry via `__call__` -> `execute()`
- Three invocation modes: `invoke_react()`, `invoke_structured()`, `invoke_llm()`
- Declarative tool configuration via `BASE_TOOLS` class variable
- State-derived tools via `extra_tools_from_state()` hook
- Middleware stack (rules injection, goal validation, conversation compaction, debug dump)

**Do not modify `src/base_agent.py`** when working on a pipeline or technology (e.g. `src/inputs/*/`). It is shared by every agent in both pipelines, so a fix for one model's or one input's quirk changes behavior everywhere. Solve the problem in the agent, its prompts, or its own models instead. Changes to `BaseAgent` need an explicit request from the maintainer.

Two intermediate base classes specialize `BaseAgent`:

| Base Class | File | Purpose |
|---|---|---|
| `InputAgent[S]` | `src/inputs/input_agent.py` | Sets `RULES_FILE = INPUT_AGENTS_FILE` for all analysis agents |
| `ExportAgent[S]` | `src/exporters/export_agent.py` | Sets `RULES_FILE = EXPORT_AGENTS_FILE` for all export agents |

### Input Pipeline (Analysis)

Each technology has a `*Subagent` orchestrator that wires analysis services into a LangGraph `StateGraph`. Services are `InputAgent` subclasses that call `invoke_structured()` with a Pydantic schema to extract structured data from source files.

Pattern (using Puppet as example):

```
PuppetSubagent (orchestrator, not a BaseAgent)
  -> ManifestAnalysisService(InputAgent)    # invoke_structured(ManifestExecutionAnalysis)
  -> HieraDataAnalysisService(InputAgent)   # invoke_structured(HieraDataAnalysis)
  -> TemplateAnalysisService(InputAgent)    # invoke_structured(PuppetTemplateAnalysis)
  -> ReportWriterAgent(InputAgent)          # invoke_react() with tools
  -> AnalysisValidationAgent(InputAgent)    # invoke_react() with tools
  -> CleanupAgent(InputAgent)              # invoke_react()
```

### Export Pipeline (Migration)

`ToAnsibleSubagent` orchestrates the export workflow:

```
ToAnsibleSubagent (orchestrator)
  -> AAPDiscoveryAgent     # Discover AAP Private Hub collections
  -> CredentialAgent       # Extract credentials for AAP
  -> PlanningAgent         # Build migration checklist (invoke_react)
  -> WriteAgent            # Write all Ansible files (invoke_react, internal retry loop)
  -> MoleculeAgent         # Generate Molecule test scaffolding
  -> ReviewAgent           # Review generated code
  -> ValidationAgent       # Lint + fix validation issues
```

### State Management

States are `@dataclass` classes inheriting from `BaseState` (`src/types/base_state.py`). They use an immutable update pattern:

```python
@dataclass
class BaseState(ABC):
    user_message: str
    path: str
    telemetry: Telemetry | None = field(default=None, kw_only=True)
    failed: bool = field(default=False, kw_only=True)
    failure_reason: str = field(default="", kw_only=True)

    def update(self, **kwargs) -> "BaseState":
        return replace(self, **kwargs)

    def mark_failed(self, reason: str) -> "BaseState":
        return self.update(failed=True, failure_reason=reason)
```

Key concrete states:
- `InitState` (`src/init/init_state.py`) -- init workflow
- `ExportState` (`src/exporters/state.py`) -- export workflow
- `FileAnalysisState` (`src/types/file_analysis_state.py`) -- per-file analysis
- `PuppetState`, `ChefState`, etc. -- technology-specific analysis

### Workflow Pattern (LangGraph)

All multi-agent workflows follow the same pattern:

```python
class SomeSubagent:
    def __init__(self):
        self.agent_a = AgentA(model=self.model)
        self.agent_b = AgentB(model=self.model)
        self._workflow = self._create_workflow()

    def _create_workflow(self):
        workflow = StateGraph(SomeState)
        workflow.add_node("step_a", self.agent_a)
        workflow.add_node("step_b", self.agent_b)
        workflow.add_edge(START, "step_a")
        workflow.add_conditional_edges("step_a", self._check_failure_after_agent)
        workflow.add_edge("step_b", END)
        return workflow.compile()

    def _check_failure_after_agent(self, state) -> Literal["step_b", "finalize"]:
        if state.failed:
            return "finalize"
        return "step_b"
```

Agents are callable (`__call__` on `BaseAgent`) and used directly as graph nodes.

## Prompt System

### File Organization

Prompts live in `prompts/` as either Markdown (`.md`) or Jinja2 (`.j2`) files. Loaded via `get_prompt()` from `prompts/get_prompt.py`:

```python
from prompts.get_prompt import get_prompt

# Returns JinjaTemplate for .j2, raw string for .md
prompt = get_prompt("puppet_manifest_analysis_system")
rendered = prompt.format(document=document.to_document())
```

### Naming Convention

Prompts follow a strict naming pattern: `{pipeline}_{phase}_{role}.{md|j2}`

- **pipeline**: `init_`, `chef_`, `puppet_`, `powershell_`, `ansible_`, `export_`
- **phase**: what the agent does (e.g., `manifest_analysis`, `ansible_write`, `planning`)
- **role**: `system` or `task`

Every agent has a **system** prompt (persona + rules) and a **task** prompt (specific work with template variables). Examples:

```
puppet_manifest_analysis_system.j2   # System: "You are a Puppet analysis expert..."
puppet_manifest_analysis_task.j2     # Task: "Analyze this manifest: {{ document }}"
export_ansible_write_system.j2       # System: conversion rules, tool docs
export_ansible_write_task.j2         # Task: module context, checklist, plans
```

### Writing Prompts

When writing or modifying prompts:

1. **Use Jinja2 (`.j2`)** for prompts that need template variables. Markdown (`.md`) is not recommended anymore
2. **Never hardcode** file content, paths, module names, or technology-specific details in prompts -- pass them as template variables
3. **Use `DocumentFile.to_document()`** to embed file content in prompts instead of raw text with code fences:
   ```python
   from src.types.document import DocumentFile

   doc = DocumentFile.from_path(file_path)
   prompt.format(document=doc.to_document())
   # Produces: <document><source>path</source><document_content>...</document_content></document>
   ```
4. **System prompts** define the agent's role, available tools, rules and boundaries. They should be technology-aware but not module-specific
5. **Task prompts** provide the specific context: which module, which files, what checklist state. They receive all dynamic data via Jinja2 variables
6. **Conditional includes** for technology-specific sections:
   ```jinja2
   {% if source_technology == 'Puppet' %}
   {% include 'write_from_puppet.md' %}
   {% endif %}
   ```
7. **Wrap literal Ansible/Jinja syntax in `{% raw %}...{% endraw %}`** whenever a `.j2` prompt embeds example YAML containing `{{ ... }}` expressions (e.g. `{{ item }}`, `loop_var` examples). Since prompts are themselves rendered as Jinja2 templates, unescaped `{{ }}` in embedded examples will be interpreted as template variables instead of shown literally:
   ```jinja2
   ```yaml {% raw %}
   - name: Install packages
     ansible.builtin.package:
       name: "{{ item_pkg }}"
   {% endraw %}
   ```
   ```

### Trust the Agent's Markdown Output

When an agent returns Markdown (a migration plan, a report, a handoff), use it as written. Do not parse, split, reorder, re-head or filter LLM Markdown in Python (no regex over headings, no section dictionaries, no "drop the writer's copy of section X").

- Get the shape right in the prompt: give the agent the full output template, the heading order and any harness-rendered text it must include (pass it as a template variable and ask for it verbatim)
- Harness-owned deterministic content (tables rendered from source data, walkthroughs from structured output) is appended before or after the agent's Markdown, never spliced into it
- If you need data out of an LLM answer, ask for it with `invoke_structured()` and a Pydantic schema instead of scraping Markdown
- If the output is wrong, fix the prompt, not the text after the fact

The one narrow exception: character-level normalization of typographic punctuation (non-breaking hyphens/dashes, non-breaking spaces) to ASCII equivalents is allowed when downstream lookups match headings by exact text. It maps code points only; it must never add, remove, split or reorder content.

## Structured Output

For extracting structured data from LLM responses, use `invoke_structured()` with a Pydantic `BaseModel` schema:

```python
from pydantic import BaseModel

class ManifestAnalysis(BaseModel):
    class_name: str | None = None
    resources: list[ResourceInfo] = []
    dependencies: list[str] = []

# In agent.execute():
result = self.invoke_structured(ManifestAnalysis, messages, metrics)
```

`invoke_structured()` handles:
- Automatic retry on validation failure (up to `max_retries`, default 3)
- Schema instruction injection (tells the LLM to use structured output)
- Token metric recording
- Returns `None` if all retries fail

Structured output models live in technology-specific `models.py` files:
- `src/inputs/puppet/models.py`
- `src/inputs/chef/models.py`
- `src/inputs/ansible/models.py`
- `src/types/metadata.py`, `src/types/credential.py`, `src/types/rules.py`

### Keep Logic on the Class That Owns the Data

When a class holds data that other components need to transform, format, or summarize, put that logic on the owning class — not on the caller. This applies to formatting for prompts, building summaries, computing derived values, and any operation that walks a class's internal fields.

```python
# Good: the model knows how to present itself
class StructuredAnalysis(BaseModel):
    items: list[AnalysisResult] = Field(default_factory=list)

    def format_summary(self) -> str: ...


# Caller delegates
summary = state.structured_analysis.format_summary()

# Bad: caller reaches into model internals
lines = []
for item in state.structured_analysis.items:
    lines.append(f"### {item.level} (`{item.file_path}`)")
    for var in item.analysis.variables:
        lines.append(f"- `{var.key}` (type: {var.value_type})")
```

Guidelines:
- **Models** expose `format_*()` methods for any data they own that other components need as text
- **Agents stay thin** — they call the model method, never iterate over model internals to build strings
- **States and dataclasses** follow the same rule — if a state holds structured data, add a method rather than letting every consumer reimplement the traversal
- **Test the logic where it lives** — edge cases for formatting and computation belong in the model's test file, not the caller's

### Construct Instances Through Classmethods, Not Caller-Side Assembly

When code builds a new instance of a class from some other shape of data (a dict, a different object, a raw value, another instance's fields), that construction belongs on the target class as a classmethod — not assembled field-by-field at the call site. This is the same "logic lives on the owning class" principle applied to construction instead of formatting.

```python
# Good: the class knows how to build itself from other shapes of data
@dataclass
class AgentMetrics:
    name: str
    input_tokens: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentMetrics":
        return cls(name=data.get("name", ""), input_tokens=data.get("input_tokens", 0))


# Caller delegates
metrics = AgentMetrics.from_dict(raw)

# Bad: caller reaches in and assembles the object itself
metrics = AgentMetrics(
    name=raw.get("name", ""), input_tokens=raw.get("input_tokens", 0)
)
```

This also applies to defensive extraction, not just deserialization: if a function reads a value off some carrier object (a runtime, a context, a response payload) with `getattr`/fallback handling in order to hand it to (or construct) another type, that extraction belongs on the type it produces or the type it reads from — e.g. `AgentRuntimeContext.metrics_from(runtime)` rather than a private helper on every middleware that needs it.

Guidelines:
- Name constructors by what they build from: `from_dict`, `from_json`, `from_settings`, `from_path`, `from_results`
- Use plain classmethods for semantic constructors even without alternate input shapes, e.g. `AAPDiscoveryResult.success(...)` / `AAPDiscoveryResult.failed(...)` instead of callers setting flags/fields directly
- If the same field-by-field construction (or the same defensive `getattr` chain) appears at more than one call site, that is the signal to move it onto the class as a classmethod
- **Test the constructor where it lives** — edge cases for parsing/defaulting belong in the class's own test file

## Tools

Custom tools extend `X2ATool` (`tools/base_tool.py`), which provides structured logging bound to the agent that invokes the tool:

```python
from tools.base_tool import X2ATool


class MyTool(X2ATool):
    name: str = "my_tool"
    description: str = "Does something"
    args_schema: type[BaseModel] = MyToolInput

    def _run(self, **kwargs) -> str:
        self.log.info("Running tool")  # Logs with agent= and tool= bindings
        ...
```

Tools are declared on agents as factory callables in `BASE_TOOLS`:

```python
class WriteAgent(ExportAgent[ExportState]):
    BASE_TOOLS: ClassVar[list[Callable[[], BaseTool]]] = [
        lambda: ReadFileTool(),
        lambda: AnsibleWriteTool(),
        lambda: AnsibleLintTool(),
    ]
```

For state-dependent tools (like checklist operations), override `extra_tools_from_state()`.

Every tool must declare `DEBUG_LOG_ARGS`, the list of arg names that `ToolCallLoggingMiddleware` (always active via `BaseAgent.middleware()`) is allowed to log on each tool call. Use `[]` when no arg is safe/useful to log (e.g. large content bodies):

```python
class MyTool(X2ATool):
    name: str = "my_tool"
    args_schema: type[BaseModel] = MyToolInput
    DEBUG_LOG_ARGS: ClassVar[list[str]] = ["file_path"]
```

If a tool omits `DEBUG_LOG_ARGS`, the middleware falls back to logging only the first arg to avoid leaking large payloads.

## Configuration

Settings use Pydantic `BaseSettings` with environment variable binding (`src/config/settings.py`):

```python
from src.config import get_settings

settings = get_settings()
model_name = settings.llm.model
max_tokens = settings.llm.max_tokens
```

Key environment variables:

| Variable | Purpose | Default |
|---|---|---|
| `LLM_MODEL` | LLM model identifier | `openai/gpt-oss-120b-maas` |
| `MAX_TOKENS` | Max tokens per response | `8192` |
| `TEMPERATURE` | Model temperature | None |
| `LOG_LEVEL` | Logging level | `INFO` |
| `JSON_LINES` | Path for agent message dumps | None |
| `MAX_WRITE_ATTEMPTS` | Max file writing retries | `10` |
| `MAX_VALIDATION_ATTEMPTS` | Max validation retries | `5` |

## Middleware

Agents use a middleware stack configured in `BaseAgent.middleware()`:

| Middleware | Purpose |
|---|---|
| `ToolCallLoggingMiddleware` | Logs tool name, duration, and args for every tool call |
| `GoalValidationMiddleware` | Validates agent achieved its `GOAL`; retries if not |
| `RulesMiddleware` | Injects rules from `RULES_FILE` as a message at startup |
| `AgentDumpMiddleware` | Dumps messages to JSON Lines for debugging (when `JSON_LINES` is set); registered before `X2ASummarizationMiddleware` so it always sees each turn's messages before summarization can evict them |
| `X2ASummarizationMiddleware` | Compacts conversation when token count exceeds threshold |
| `TelemetryMiddleware` | Records token usage (via `wrap_model_call`) and tool call counts (via `wrap_tool_call`) into `AgentMetrics`; must stay last in the stack |

### Telemetry Through Middleware

Middleware instances are cached on the agent (see `BaseAgent.middleware()`) and outlive any single `execute()` call, so they cannot receive `metrics` as a normal Python argument the way agent code does.

`TelemetryMiddleware` (always last in the stack) records both token usage and tool call counts incrementally as each model call and tool call happens, via `wrap_model_call` and `wrap_tool_call`. This means telemetry survives `X2ASummarizationMiddleware` removing messages mid-conversation -- counts are never derived from the final message list.

`GoalValidationMiddleware` runs its own `invoke_react()` (explore phase) and `invoke_structured()` (classify phase) calls, including retries, and these must also be counted in the agent's token telemetry.

LangGraph provides a purpose-built channel for all of this: per-invocation **runtime context**. `BaseAgent.invoke_react()` builds the graph with `create_agent(..., context_schema=AgentRuntimeContext)` and calls `agent.invoke(..., context=AgentRuntimeContext(metrics=metrics))`. LangGraph surfaces that object back to every middleware hook as `runtime.context` -- e.g. `TelemetryMiddleware.wrap_tool_call` and `GoalValidationMiddleware.after_agent` both read `runtime.context.metrics`. See `AgentRuntimeContext` in `src/types/telemetry.py`.

This is preferred over stashing call-scoped data on `self` (e.g. `self._current_metrics`): the context is scoped to the single `agent.invoke()` call instead of mutable shared instance state, so it stays correct even if an agent instance is ever invoked concurrently or re-entrantly.

**Rule:** any call to `invoke_react()`, `invoke_structured()`, or `invoke_llm()` must be given a `metrics` value (the `metrics` parameter passed into `execute()`, or -- from middleware/helpers that don't receive it directly -- `metrics` read off `runtime.context`). Omitting `metrics` silently drops that call's token usage and tool calls from telemetry -- it will not raise or fail tests unless a telemetry test specifically covers it. There is no automated lint for this yet; review call sites manually when adding or modifying `invoke_react`/`invoke_structured`/`invoke_llm` calls.

## Python Standards

- Python 3.13+ required
- Use modern type hints: `str | None`, `list[str]`, `dict[str, int]`, `BaseAgent[S: BaseState]`
- Never use `Optional`, `Union`, `List`, `Dict`, `Tuple` from `typing` -- use built-in generics and `|` syntax
- All code must be class-based (see class hierarchy above)
- Keep functions under 40 lines
- Skip else clauses -- use early returns and guard clauses
- Use functional programming for filtering/mapping: list comprehensions, `filter()`, `map()`
- When passing file content to LLM prompts, use `DocumentFile` from `src/types/document.py` and its `to_document()` XML format
- Never use emojis

## Testing

```bash
uv run pytest -m "not eval"   # Unit/integration tests
uv run pytest -m "eval"       # LLM evaluation tests
```

Always put test modules under `tests/`, never alongside implementation files in `src/`. Mirror the source package path, creating the test directory if needed: tests for `src/inputs/bmc/analysis_service.py` belong in `tests/inputs/bmc/test_analysis_service.py`.

Evals are marked with `@pytest.mark.eval` and test actual LLM output quality.

## Dead Code Detection

`make check-deadcode` runs `vulture` against `src/` and `app.py` to find unused functions, classes, methods, and variables.

- `vulture_whitelist.py` (project root) suppresses known false positives -- framework hooks that look unused to static analysis but are invoked dynamically (Pydantic `model_config`, Click CLI entry points, `__exit__` signature params, LangChain/LangGraph callback and middleware overrides). Whitelist entries match by bare name across the whole codebase, so only add unambiguous framework-required names there
- Remaining findings default to 60% confidence and need manual review -- some are genuinely dead code, others are Pydantic model fields populated/read dynamically (e.g. via serialization) that vulture can't trace

## Jira Tracking

Work for this project is tracked in the Red Hat Jira instance under the **FlightPath** project, tagged with the `x2a` label.

- **Instance:** `https://redhat.atlassian.net` (cloudId `2b9e35e3-6bd3-4cec-b838-f4249ee02432`)
- **Project:** `FLPATH`
- **Label:** `x2a`
- **Base filter (JQL):** `project = FLPATH AND labels = x2a ORDER BY Rank ASC`
- **Web view:** https://redhat.atlassian.net/issues?jql=project%20%3D%20FLPATH%20AND%20labels%20%3D%20x2a%20ORDER%20BY%20Rank%20ASC

### Status Buckets

Issues are grouped into two working buckets by status:

| Bucket | Statuses |
|---|---|
| **TO DO** | `Refinement`, `Backlog`, `New` |
| **In Progress** | `In Progress`, `Code Review` |

Ready-JQL for each bucket (append `ORDER BY Rank ASC`):

```
# TO DO
project = FLPATH AND labels = x2a AND status IN (Refinement, Backlog, New)

# In Progress
project = FLPATH AND labels = x2a AND status IN ("In Progress", "Code Review")
```

To scope any query to the current user's assigned work, add `AND assignee = currentUser()`.

## File Organization

- `input/` or `examples/` -- Source repositories to analyze
- `prompts/` -- All LLM prompt templates (system + task pairs)
- `src/init/` -- Init workflow (migration plan generation)
- `src/inputs/` -- Technology-specific analyzers (Chef, Puppet, PowerShell, Salt, Ansible)
- `src/exporters/` -- Export pipeline (technology-agnostic Ansible generation)
- `src/types/` -- Core data structures (states, metadata, telemetry, documents)
- `src/middleware/` -- Agent middleware (rules, summarization, goal validation)
- `src/config/` -- Settings management
- `tools/` -- Custom LangChain tools
- `tests/` -- Test suite (mirrors src/ structure)
