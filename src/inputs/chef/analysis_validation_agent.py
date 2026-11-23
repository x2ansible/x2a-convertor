"""Analysis validation agent for Chef analysis workflow.

This module contains the agent that validates the migration plan
against the structured analysis from recipes, providers, and attributes.
"""

from prompts.get_prompt import get_prompt
from src.inputs.chef.state import ChefState
from src.inputs.input_agent import InputAgent
from src.types.telemetry import AgentMetrics


class AnalysisValidationAgent(InputAgent[ChefState]):
    """Agent that validates migration plan against structured analysis.

    Uses direct LLM invocation (no tools) to check consistency
    between the migration specification and the structured analysis.
    """

    _NAME = "Chef Analysis Validator"

    SYSTEM_PROMPT_NAME = "chef_analysis_validation_system"
    USER_PROMPT_NAME = "chef_analysis_validation_task"

    def execute(self, state: ChefState, metrics: AgentMetrics | None) -> ChefState:
        """Validate migration plan against structured analysis.

        Args:
            state: Current chef state with specification and execution_tree_summary
            metrics: Telemetry metrics collector

        Returns:
            Updated state with validation notes appended if issues found
        """
        self._log.info("Validating migration plan against structured analysis")

        if not state.structured_analysis:
            self._log.warning("No structured analysis available, skipping validation")
            return state

        configuration_analysis = state.structured_analysis.model_dump_json(
            include={"attributes"}
        )
        messages = self._build_messages(state, configuration_analysis)
        validation_response = self.invoke_llm(messages, metrics)

        if validation_response.startswith("VALIDATED:"):
            self._log.info("Specification validated successfully")
            return state

        self._log.info("Validation found issues, updating specification")
        updated_spec = (
            f"{state.specification}\n\n## VALIDATION NOTES ##\n{validation_response}"
        )
        return state.update(specification=updated_spec)

    def _build_messages(
        self, state: ChefState, configuration_analysis: str
    ) -> list[dict[str, str]]:
        """Build LLM messages for validation."""
        system_message = get_prompt(self.SYSTEM_PROMPT_NAME).format()
        user_prompt = get_prompt(self.USER_PROMPT_NAME).format(
            specification=state.specification,
            analysis_summary=state.execution_tree_summary,
            configuration_analysis=configuration_analysis,
        )
        return [
            {"role": "system", "content": system_message},
            {"role": "user", "content": user_prompt},
        ]
