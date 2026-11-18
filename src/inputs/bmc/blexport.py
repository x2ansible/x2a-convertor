"""Discover the job and hand a bounded list of local scripts to the NSH analyst."""

from collections.abc import Callable
from typing import ClassVar

from langchain_core.tools import BaseTool

from prompts.get_prompt import get_prompt
from src.inputs.bmc.doc_tool import BLExportDocTool
from src.inputs.bmc.evidence import BlueprintEvidence
from src.inputs.bmc.inspect_tool import InspectExportTool
from src.inputs.bmc.mapping_tool import InspectMappingTool
from src.inputs.bmc.script_tool import RequestNshAnalysisTool
from src.inputs.bmc.specification import InputSpecification
from src.inputs.bmc.state import BMCState
from src.inputs.input_agent import InputAgent
from src.types.document import DocumentFile
from src.types.telemetry import AgentMetrics


class BlueprintAgent(InputAgent[BMCState]):
    BASE_TOOLS: ClassVar[list[Callable[[], BaseTool]]] = [BLExportDocTool]
    GOAL = (
        "A migration engineer can explain the entry and its evidenced relationships in plain language, "
        "trace each participating file to a source locator, distinguish import placement from execution, "
        "identify the end states the entry evidently leaves on its targets, and list material unknowns. Do not infer live values."
    )

    def get_goal_tools(self, state: BMCState) -> list[BaseTool]:
        return []

    def extra_tools_from_state(self, state: BMCState) -> list[BaseTool]:
        export = state.require_export()
        return [
            InspectExportTool(export=export),
            InspectMappingTool(export=export, evidence=state.evidence),
            RequestNshAnalysisTool(export=export, evidence=state.evidence),
        ]

    def execute(self, state: BMCState, metrics: AgentMetrics | None) -> BMCState:
        export = state.require_export()
        # Fresh per run: tools record what they establish here, independent of message history.
        state = state.update(evidence=BlueprintEvidence())
        result = self.invoke_react(
            state, self._messages(state), metrics, tools=self._get_tools(state)
        )
        last = (result.get("messages") or [None])[-1]
        handoff = last.text.strip() if last is not None and last.type == "ai" else ""
        if not handoff:
            return state.mark_failed("No discovery blueprint returned")
        return state.update(
            blueprint=handoff,
            requested_scripts=state.evidence.requested_scripts(state.script_paths),
            mapping_evidence=state.evidence.mapping_evidence(export.mapping.lookup()),
        )

    def _messages(self, state: BMCState) -> list[dict[str, str]]:
        export = state.require_export()
        task = get_prompt("bmc_blueprint_task").format(
            goal=self.GOAL,
            entry=export.entry_object(),
            document=DocumentFile(
                export.path, export.format_discovery_brief()
            ).to_document(),
            script_paths=state.script_paths,
        )
        system = get_prompt("bmc_blueprint_system").format(
            catalog=BLExportDocTool.format_catalog()
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": task},
        ]

    @staticmethod
    def report(state: BMCState) -> str:
        return InputSpecification.from_export(state.require_export()).compose(
            state.blueprint
        )
