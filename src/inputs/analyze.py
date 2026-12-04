"""Migration analysis workflow.

This module implements the MigrationAnalysisWorkflow that orchestrates
module selection, technology-specific analysis, and plan generation.
"""

from pathlib import Path

from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.const import MIGRATION_PLAN_FILE
from src.inputs.analyze_state import MigrationState
from src.inputs.module_selection_agent import ModuleSelectionAgent
from src.inputs.plan_header import MigrationPlanHeader
from src.model import get_model, get_runnable_config
from src.types import Telemetry, telemetry_context
from src.utils.logging import get_logger
from src.utils.technology_registry import TechnologyRegistry

logger = get_logger(__name__)


class MigrationAnalysisWorkflow:
    def __init__(self, model=None) -> None:
        self.model = model or get_model()
        self.module_selection_agent = ModuleSelectionAgent(model=self.model)
        self.graph = self._build_graph()
        logger.debug(self.graph.get_graph().draw_mermaid())

    def _build_graph(self) -> CompiledStateGraph:
        workflow = StateGraph(MigrationState)

        workflow.add_node(
            "read_migration_plan", lambda state: self.read_migration_plan(state)
        )
        workflow.add_node("select_module", self.module_selection_agent)
        workflow.add_node("choose_subagent", lambda state: self.choose_subagent(state))
        workflow.add_node(
            "write_migration_file", lambda state: self.write_migration_file(state)
        )

        workflow.set_entry_point("read_migration_plan")
        workflow.add_edge("read_migration_plan", "select_module")
        workflow.add_edge("select_module", "choose_subagent")
        workflow.add_edge("choose_subagent", "write_migration_file")
        workflow.add_edge("write_migration_file", END)

        return workflow.compile()

    def read_migration_plan(self, state: MigrationState) -> MigrationState:
        """Read the migration_plan.md file."""
        migration_plan_path = Path(MIGRATION_PLAN_FILE)

        if not migration_plan_path.exists():
            logger.warning("No existing migration plan found, starting fresh")
            return state.update(
                migration_plan_content=(
                    "# Migration Plan\n\nNo existing migration plan found."
                )
            )

        logger.info(f"Read migration plan from {migration_plan_path}")
        return state.update(migration_plan_content=migration_plan_path.read_text())

    def choose_subagent(self, state: MigrationState) -> MigrationState:
        """Choose and execute the appropriate subagent based on technology."""
        if state.failed:
            return state

        technology = state.technology

        if technology is None:
            logger.error("No technology detected, cannot choose subagent")
            return state.update(
                module_migration_plan="Technology detection failed, analysis not available"
            )

        with telemetry_context(state.telemetry, "Choose provider agent") as metrics:
            try:
                analyzer = TechnologyRegistry.get_analyzer(technology, self.model)
            except ValueError:
                logger.error(f"No analyzer registered for technology: {technology}")
                if metrics:
                    metrics.record_metric("subagent", f"{technology} (not registered)")
                return state.update(
                    module_migration_plan=f"{technology.value} analysis not available"
                )

            if metrics:
                metrics.record_metric("subagent", analyzer.__class__.__name__)

        module_plan = analyzer.invoke(
            state.path, state.user_message, telemetry=state.telemetry
        )
        return state.update(module_migration_plan=module_plan)

    def _prepend_frontmatter(self, path: str, content: str) -> str:
        """Prepend YAML frontmatter with source-path to migration plan content."""
        return MigrationPlanHeader.prepend(path, content)

    @staticmethod
    def _strip_wrapping_code_fence(content: str) -> str:
        """Strip code fence if LLM wrapped the entire output in one."""
        stripped = content.strip()
        if stripped.startswith("```") and stripped.endswith("```"):
            first_newline = stripped.index("\n") if "\n" in stripped else len(stripped)
            stripped = stripped[first_newline + 1 :]
            stripped = stripped[:-3].strip()
            return stripped
        return content

    def write_migration_file(self, state: MigrationState) -> MigrationState:
        """Write the migration plan to a file."""
        if state.failed:
            return state

        migration_content = state.module_migration_plan
        if not migration_content:
            logger.error("Migration failed, no plan generated")
            return state

        migration_content = self._strip_wrapping_code_fence(migration_content)
        migration_content = self._prepend_frontmatter(state.path, migration_content)

        filename = state.get_migration_plan_path()
        Path(filename).write_text(migration_content)
        logger.info(f"Migration plan written to {filename}")

        if state.telemetry:
            state.telemetry.with_summary(f"Migration plan written to {filename}")

        return state.update(module_plan_path=filename)


def analyze_project(user_requirements: str, source_dir: str = "."):
    """Create dependency graph and granular migration tasks."""
    logger.info("Starting migration analysis workflow...")

    workflow = MigrationAnalysisWorkflow()
    telemetry = Telemetry(phase="analyze")
    initial_state = MigrationState(
        user_message=user_requirements,
        path="/",
        name="",
        technology=None,
        migration_plan_content="",
        module_migration_plan="",
        module_plan_path="",
        telemetry=telemetry,
    )

    result = workflow.graph.invoke(initial_state, config=get_runnable_config())

    # Stop telemetry and save
    telemetry.stop().save()
    logger.info(f"Telemetry summary:\n{telemetry.to_summary()}")

    if result.get("failed"):
        raise RuntimeError(result.get("failure_reason", "Analysis failed"))

    logger.info("Migration analysis completed successfully!")
    return result
