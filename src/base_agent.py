"""Generic base agent for all migration workflow phases.

Provides a reusable foundation with:
- Automatic telemetry wrapping via __call__ -> execute()
- Declarative tool configuration via BASE_TOOLS
- State-derived tool hook via extra_tools_from_state()
- LLM invocation helpers (react, structured, direct)
"""

import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, ClassVar

from langchain.agents import create_agent
from langchain.agents.middleware.types import AgentMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import ValidationError

from src.config import get_settings
from src.config.settings import SummaryContextSize
from src.const import X2A_ORIGINAL_MESSAGE
from src.middleware.agent_dump import (
    AgentDumpCallbackHandler,
    AgentDumpMiddleware,
    SnapshotWriter,
)
from src.middleware.goal_validation import GoalValidationMiddleware
from src.middleware.rules import RulesMiddleware
from src.middleware.telemetry import TelemetryMiddleware
from src.middleware.tool_call_logging import ToolCallLoggingMiddleware
from src.middleware.x2a_summarize import X2ASummarizationMiddleware
from src.model import (
    get_context_window,
    get_model,
    get_runnable_config,
)
from src.types.base_state import BaseState
from src.types.telemetry import AgentMetrics, AgentRuntimeContext, telemetry_context
from src.utils.logging import get_logger
from tools.base_tool import X2ATool


class BaseAgent[S: BaseState](ABC):
    """Generic base class for all migration agents.

    Subclasses should:
    - Define BASE_TOOLS as a list of tool factory callables
    - Implement execute(state, metrics) with core logic
    - Optionally override extra_tools_from_state() for state-derived tools
    - Optionally override middleware() to customise conversation compaction
    """

    BASE_TOOLS: ClassVar[list[Callable[[], BaseTool]]] = []
    GOAL_TOOLS: ClassVar[list[Callable[[], BaseTool]]] = []
    _NAME: ClassVar[str | None] = None
    RULES_FILE: ClassVar[str | None] = None
    GOAL: ClassVar[str | None] = None
    SUMMARY_CONTEXT_RATIO: ClassVar[SummaryContextSize | None] = None
    MESSAGES_TO_KEEP: ClassVar[int] = 6

    STRUCTURED_OUTPUT_INSTRUCTION = """CRITICAL INSTRUCTION - STRUCTURED OUTPUT REQUIRED:

You MUST use the structured output tool that has been provided to you. This is NOT optional.

DO NOT write a text response. DO NOT write explanatory text. DO NOT write conversational output.

REQUIRED ACTION:
1. Analyze the input according to the instructions
2. IMMEDIATELY call the structured output tool with your analysis
3. Ensure the tool call includes ALL required fields from the schema

The structured output tool is the ONLY way to respond. Any text response will be rejected.

If you are uncertain about any field, make your best analysis and include it in the tool call.
If a field is optional and you have no data, you may omit it or use null.
But you MUST call the tool - there is no alternative response format."""

    STRUCTURED_ERROR = """You failed to generate a valid structured output. The validation error was:
```
{validation_error}
```
Schema required: {schema_name}

Your response content was:
```
{ai_message_content}
```

Common issues:
1. You returned a simple value (string, number, boolean) instead of a JSON object
2. You're missing required fields defined in the schema
3. Field types don't match the schema (e.g., string instead of list)
4. Field names don't match exactly (check spelling and case)

Please provide a complete response that:
- Returns a valid JSON object (not a primitive value)
- Includes ALL required fields from the {schema_name} schema
- Uses correct data types for each field
- Follows the exact field names specified in the schema
- Corrects the reported errors while preserving other valid fields and their meaning

Retry your response now, ensuring it matches the schema structure exactly."""

    def __init__(self, model: BaseChatModel | None = None):
        self.model = model or get_model()
        self.agent_id = str(uuid.uuid4())
        self._log = get_logger(self.__class__.__module__).bind(
            agent=self.agent_name, agent_id=self.agent_id
        )
        self._middleware_cache: list[AgentMiddleware] | None = None
        self._snapshot_writer: SnapshotWriter | None = None

    @property
    def agent_name(self) -> str:
        if self._NAME:
            return self._NAME
        return self.__class__.__name__

    def extra_tools_from_state(self, state: S) -> list[BaseTool]:
        """Hook for state-derived tools (e.g., checklist tools).

        Override in subclasses that need dynamic tools based on state.
        """
        return []

    def middleware(self) -> list:
        """Return middleware list for conversation compaction.

        ToolCallLoggingMiddleware is always first to log every tool call.
        When GOAL is set, GoalValidationMiddleware is added next
        to validate goal achievement and retry if necessary.
        When RULES_FILE is set, RulesMiddleware is included
        to inject rules as a message at agent startup.
        When JSON_LINES is configured, AgentDumpMiddleware is included
        to dump messages for debugging. It is placed before
        X2ASummarizationMiddleware so it always sees each turn's messages
        before summarization can evict them.
        TelemetryMiddleware stays last (see comment below).

        Middleware instances are cached to preserve state across invocations
        (e.g., retry_count in GoalValidationMiddleware).

        Token usage and tool call counts are recorded by TelemetryMiddleware
        via wrap_model_call and wrap_tool_call respectively.
        """
        # Return cached middleware if available
        if self._middleware_cache is not None:
            return self._middleware_cache

        # Build middleware stack once
        stack: list[AgentMiddleware] = [ToolCallLoggingMiddleware()]
        if self.GOAL:
            stack.append(GoalValidationMiddleware(self.GOAL, agent=self))
        if self.RULES_FILE:
            stack.append(RulesMiddleware(self.RULES_FILE))
        # AgentDumpMiddleware must be registered before X2ASummarizationMiddleware:
        # before_model hooks run in registration order, so this guarantees the
        # dump sees each turn's messages before summarization can evict them,
        # rather than relying on the incremental cache having already captured
        # them on an earlier, not-yet-compacted turn (see AgentDumpMiddleware
        # docstring).
        settings = get_settings()
        if settings.logging.json_lines:
            stack.append(AgentDumpMiddleware(self._get_snapshot_writer()))

        effective_max_tokens = self._effective_summary_threshold()
        stack.append(
            X2ASummarizationMiddleware(
                model=self.model,
                max_tokens=effective_max_tokens,
                messages_to_keep=self.MESSAGES_TO_KEEP,
            ),
        )

        # TelemetryMiddleware must stay last: it wraps the actual model call
        # (wrap_model_call composes outermost-first), so placing it last keeps
        # it innermost -- it always measures the real call and never
        # intercepts/short-circuits control flow owned by other middleware.
        stack.append(TelemetryMiddleware())

        # Cache for reuse
        self._middleware_cache = stack
        return stack

    def _effective_summary_threshold(self) -> int:
        """Compute the effective max_tokens for summarization.

        Uses SUMMARY_CONTEXT_RATIO if set on the agent class, otherwise falls back
        to the global SUMMARY_CONTEXT_SIZE setting. Both are fractions of the model's
        context window.
        """
        context_size = (
            self.SUMMARY_CONTEXT_RATIO or get_settings().llm.summary_context_size
        )
        ratio = context_size.ratio
        context_window = get_context_window()
        effective = int(context_window * ratio)
        if ratio != SummaryContextSize.COMPACT.ratio:
            self._log.info(
                "Summary threshold computed",
                context_window=context_window,
                ratio=ratio,
                effective=effective,
            )
        return effective

    def __call__(self, state: S) -> S:
        """Entry point. Wraps execute() with automatic telemetry + logging."""
        self._log.info("Starting execution")
        with telemetry_context(state.telemetry, self.agent_name) as metrics:
            result = self.execute(state, metrics)
        self._log.info("Execution completed")
        return result

    @abstractmethod
    def execute(self, state: S, metrics: AgentMetrics | None) -> S:
        """Core logic. Subclasses implement this instead of __call__."""
        ...

    # --- Invocation Helpers ---

    def _build_tools(
        self, factories: list[Callable[[], BaseTool]], state: S
    ) -> list[BaseTool]:
        """Build tools from the given factories and state, binding agent name on X2ATool instances."""
        tools = [factory() for factory in factories]
        tools.extend(self.extra_tools_from_state(state))
        return [
            tool.with_agent(self.agent_name) if isinstance(tool, X2ATool) else tool
            for tool in tools
        ]

    def _get_tools(self, state: S) -> list[BaseTool]:
        """Build tools from BASE_TOOLS and state, binding agent name on X2ATool instances."""
        return self._build_tools(self.BASE_TOOLS, state)

    def get_goal_tools(self, state: S) -> list[BaseTool] | None:
        """Build tools from GOAL_TOOLS for goal validation.

        Returns None when GOAL_TOOLS is empty so callers fall back to
        the full BASE_TOOLS set via invoke_react's default behaviour.
        """
        if not self.GOAL_TOOLS:
            return None
        return self._build_tools(self.GOAL_TOOLS, state)

    def _get_snapshot_writer(self) -> SnapshotWriter:
        if self._snapshot_writer is None:
            self._snapshot_writer = SnapshotWriter(self.agent_name, self.agent_id)
        return self._snapshot_writer

    def _get_runnable_config(self) -> RunnableConfig:
        config = get_runnable_config()
        settings = get_settings()
        if not settings.logging.json_lines:
            return config

        handler = AgentDumpCallbackHandler(self._get_snapshot_writer())
        existing = config.get("callbacks")
        if isinstance(existing, list):
            config["callbacks"] = [*existing, handler]
        else:
            config["callbacks"] = [handler]
        return config

    def invoke_react(
        self,
        state: S,
        messages: list[dict[str, str]],
        metrics: AgentMetrics | None = None,
        tools: list[BaseTool] | None = None,
    ) -> dict:
        """Build tools, create ReAct agent, invoke, and report tool calls.

        If ``tools`` is not provided, tools are built from BASE_TOOLS and state.

        Returns the raw result dict from the agent.
        """
        if tools is None:
            tools = self._get_tools(state)
        tagged_messages = self._tag_original_messages(messages)

        agent = create_agent(
            model=self.model,
            middleware=self.middleware(),
            tools=tools,
            context_schema=AgentRuntimeContext,
        )

        # `context` is LangGraph's per-invocation runtime context, surfaced to
        # middleware hooks as `runtime.context` (see AgentRuntimeContext).
        # This is how middleware such as GoalValidationMiddleware learns
        # which AgentMetrics belongs to this invocation, since the
        # middleware instance itself is cached across invocations.
        result = agent.invoke(
            {"messages": tagged_messages},
            get_runnable_config(),
            context=AgentRuntimeContext(metrics=metrics),
        )

        if metrics and metrics.tool_calls:
            calls_summary = ", ".join(
                f"{t}: {c}" for t, c in metrics.tool_calls.items()
            )
            self._log.info(f"Tool calls: {calls_summary}")

        return result

    def invoke_structured(
        self,
        schema: type,
        messages: Any,
        metrics: AgentMetrics | None = None,
        max_retries: int = 3,
        **kwargs,
    ) -> Any:
        """Invoke model with structured output schema.

        Returns the parsed schema instance, or None if validation fails after max_retries.
        """
        max_retries = max(1, max_retries)
        schema_name = getattr(schema, "__name__", str(schema))

        current_messages = [
            {"role": "system", "content": self.STRUCTURED_OUTPUT_INSTRUCTION},
            *messages,
        ]

        structured_model = self.model.with_structured_output(
            schema, method="function_calling", include_raw=True
        )

        for attempt in range(max_retries):
            result = structured_model.invoke(
                current_messages, self._get_runnable_config()
            )

            # Record token metrics
            if metrics and isinstance(result, dict):
                raw = result.get("raw")
                if (
                    isinstance(raw, AIMessage)
                    and hasattr(raw, "usage_metadata")
                    and raw.usage_metadata
                ):
                    metrics.record_tokens(
                        raw.usage_metadata.get("input_tokens", 0),
                        raw.usage_metadata.get("output_tokens", 0),
                    )

            # LangChain with include_raw=True returns dict with keys: parsed, raw, parsing_error
            if not isinstance(result, dict):
                self._log.error(
                    f"Invalid result type from structured model: {type(result)}"
                )
                return None

            if not {"parsed", "raw"}.issubset(result.keys()):
                self._log.error(
                    f"Missing required keys in result. Got: {list(result.keys())}"
                )
                return None

            parsed_result = result["parsed"]
            if parsed_result:
                return parsed_result

            # Extract error details from failed parsing
            raw_message = result.get("raw")
            ai_content = (
                str(raw_message.content)
                if raw_message and raw_message.content
                else "No content available"
            )
            if isinstance(raw_message, AIMessage) and (
                raw_message.tool_calls or raw_message.invalid_tool_calls
            ):
                ai_content = raw_message.model_dump_json(
                    include={"content", "tool_calls", "invalid_tool_calls"}
                )
            parsing_error = result.get(
                "parsing_error",
                f"Model returned None instead of calling {schema_name} tool",
            )
            validation_error_count, validation_error_details = (
                self._validation_error_details(parsing_error)
            )
            self._log.error(
                f"Structured output validation failed for schema '{schema_name}' (attempt {attempt + 1}/{max_retries})",
                error_type=type(parsing_error).__name__,
                validation_error_count=validation_error_count,
                validation_errors=validation_error_details,
            )

            if attempt == max_retries - 1:
                return None

            error_message = self.STRUCTURED_ERROR.format(
                validation_error=parsing_error,
                schema_name=schema_name,
                ai_message_content=ai_content,
            )
            current_messages.append({"role": "user", "content": error_message})

        return None

    @staticmethod
    def _validation_error_details(
        error: Any,
    ) -> tuple[int, list[dict[str, str]]]:
        """Return validation locations and types without rejected input values."""
        if not isinstance(error, ValidationError):
            return 0, []
        errors = error.errors(include_input=False)
        details = [
            {
                "location": ".".join(str(part) for part in item["loc"]),
                "type": item["type"],
            }
            for item in errors[:10]
        ]
        return len(errors), details

    def invoke_llm(
        self,
        messages: list[dict[str, str]],
        metrics: AgentMetrics | None = None,
    ) -> str:
        """Direct model invocation, returns content string."""
        result = self.model.invoke(messages, config=self._get_runnable_config())

        if (
            metrics
            and isinstance(result, AIMessage)
            and hasattr(result, "usage_metadata")
            and result.usage_metadata
        ):
            input_tokens = result.usage_metadata.get("input_tokens", 0)
            output_tokens = result.usage_metadata.get("output_tokens", 0)
            metrics.record_tokens(input_tokens, output_tokens)

        if isinstance(result, AIMessage) and hasattr(result, "text"):
            return result.text
        if isinstance(result.content, str):
            return result.content
        return str(result.content)

    @staticmethod
    def _tag_original_messages(
        messages: list[dict[str, str]],
    ) -> list[HumanMessage | SystemMessage]:
        """Convert raw message dicts into tagged LangChain message objects."""
        tag = {X2A_ORIGINAL_MESSAGE: True}
        tagged: list[HumanMessage | SystemMessage] = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                tagged.append(
                    SystemMessage(content=content, additional_kwargs=tag.copy())
                )
            else:
                tagged.append(
                    HumanMessage(content=content, additional_kwargs=tag.copy())
                )
        return tagged

    @staticmethod
    def get_last_ai_message(result: dict) -> AIMessage | None:
        """Extract last AI message from agent result dict."""
        messages = result.get("messages", [])
        return next(
            filter(lambda msg: isinstance(msg, AIMessage), reversed(messages)),
            None,
        )
