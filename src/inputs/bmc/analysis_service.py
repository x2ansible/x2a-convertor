"""Explain an NSH script using structured model output."""

from pathlib import Path

from langchain_core.language_models.chat_models import BaseChatModel

from src.inputs.bmc.nsh import AnalyzedScript, NshAnalysis, NshAnalysisService
from src.types.file_analysis_state import FileAnalysisState
from src.types.telemetry import Telemetry


class AnalysisService:
    def __init__(self, path: str | Path, model: BaseChatModel | None = None):
        self.path = Path(path)
        self.analysis_agent = NshAnalysisService(model=model)

    def analyze(
        self, telemetry: Telemetry | None = None, focus: str = ""
    ) -> NshAnalysis:
        return self.analyze_with_source(telemetry, focus).analysis

    def analyze_with_source(
        self, telemetry: Telemetry | None = None, focus: str = ""
    ) -> AnalyzedScript:
        state = self.analysis_agent(
            FileAnalysisState(
                path=str(self.path), user_message=focus, telemetry=telemetry
            )
        )
        if state.failed:
            raise ValueError(state.failure_reason)
        return state.result
