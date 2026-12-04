"""Coordinate export loading, discovery, NSH analysis and migration planning."""

from collections.abc import Callable
from itertools import pairwise
from typing import ClassVar

from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.graph import END, START, StateGraph

from prompts.get_prompt import get_prompt
from src.inputs.bmc.blexport import BlueprintAgent
from src.inputs.bmc.nsh import NshAnalysisService
from src.inputs.bmc.state import BMCState
from src.inputs.input_agent import InputAgent
from src.model import get_runnable_config
from src.types.telemetry import AgentMetrics, Telemetry


class BLExportExpert(InputAgent[BMCState]):
    """Write the Markdown narrative from the plan template."""

    # Character normalization only: the writer's Markdown is never parsed or
    # restructured. Some models emit typographic punctuation (U+2011 hyphen,
    # U+2013/2014 dashes, U+00a0 spaces) that exact-text heading lookups such
    # as review_bmc_exports.py and the export agents' Molecule step cannot
    # match, so those code points are mapped to their ASCII equivalents.
    TYPOGRAPHY: ClassVar[dict[int, str]] = str.maketrans(
        {
            "\u2010": "-",
            "\u2011": "-",
            "\u2012": "-",
            "\u2013": "-",
            "\u2014": "--",
            "\u00a0": " ",
        }
    )

    def execute(self, state: BMCState, metrics: AgentMetrics | None) -> BMCState:
        narrative = self.invoke_llm(self.messages(state), metrics)
        if not narrative.strip():
            return state.mark_failed("No BladeLogic migration plan returned")
        return state.update(narrative=narrative.translate(self.TYPOGRAPHY))

    @staticmethod
    def messages(state: BMCState) -> list[dict[str, str]]:
        return [
            {"role": "system", "content": get_prompt("bmc_plan_system").format()},
            {
                "role": "user",
                "content": get_prompt("bmc_plan_task").format(**state.plan_evidence()),
            },
        ]


class BMCSubagent:
    """load -> blueprint -> analyze_scripts (one at a time) -> migration_plan -> render.

    Any failed step ends the workflow; `invoke` raises with the failure reason.
    """

    def __init__(self, model: BaseChatModel | None = None):
        blueprint = BlueprintAgent(model=model)
        self.model = blueprint.model
        self.blueprint = blueprint
        self.nsh_analyst = NshAnalysisService(model=self.model)
        self.plan_writer = BLExportExpert(model=self.model)
        self._workflow = self._create_workflow()

    def _create_workflow(self):
        steps = {
            "load": self._load,
            "blueprint": self.blueprint,
            "analyze_scripts": self._analyze_scripts,
            "migration_plan": self.plan_writer,
            "render": self._render,
        }
        graph = StateGraph(BMCState)
        for name, node in steps.items():
            graph.add_node(name, node)
        names = list(steps)
        graph.add_edge(START, names[0])
        for current, following in pairwise(names):
            graph.add_conditional_edges(
                current, self._next_unless_failed(following), [following, END]
            )
        graph.add_edge(names[-1], END)
        return graph.compile()

    @staticmethod
    def _next_unless_failed(node: str) -> Callable[[BMCState], str]:
        return lambda state: END if state.failed else node

    @staticmethod
    def _load(state: BMCState) -> BMCState:
        return state.load_export()

    @staticmethod
    def _render(state: BMCState) -> BMCState:
        return state.update(plan=state.render_plan())

    def _analyze_scripts(self, state: BMCState) -> BMCState:
        """Analyze each script in worklist order; the first failure stops the run."""
        analyses = {}
        for task in state.script_tasks():
            result = self.nsh_analyst(task.file_state())
            if result.failed:
                return state.mark_failed(
                    f"NSH analysis failed: {task.path}: {result.failure_reason}"
                )
            analyses[task.path] = result.result
        return state.update(analyzed_scripts=analyses)

    def invoke(
        self, path: str, user_message: str, telemetry: Telemetry | None = None
    ) -> str:
        state = BMCState(path=path, user_message=user_message, telemetry=telemetry)
        result = self._workflow.invoke(state, config=get_runnable_config())
        if result["failed"]:
            raise ValueError(result["failure_reason"])
        return result["plan"]
