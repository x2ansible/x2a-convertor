"""Tests for Chef analysis services."""

from src.inputs.chef.models import CustomCodeAnalysis
from src.inputs.chef.services import CustomCodeAnalysisService
from src.types.file_analysis_state import FileAnalysisState


def _make_file_state(path: str) -> FileAnalysisState:
    return FileAnalysisState(user_message="", path=path)


class TestCustomCodeAnalysisService:
    def test_success_returns_analysis(self, tmp_path):
        service = CustomCodeAnalysisService(model=None)
        rb_file = tmp_path / "fetch_token.rb"
        rb_file.write_text("provides :fetch_token")
        state = _make_file_state(str(rb_file))
        expected = CustomCodeAnalysis(
            component_type="custom_resource", name="fetch_token"
        )
        service.invoke_structured = lambda *args, **kwargs: expected
        assert service(state).result is expected

    def test_missing_file_flags_not_convertible(self, tmp_path):
        service = CustomCodeAnalysisService(model=None)
        state = _make_file_state(str(tmp_path / "nonexistent.rb"))
        result = service(state).result
        assert result.conversion_outcome == "not_convertible"
        assert result.flag_reason

    def test_none_result_flags_not_convertible(self, tmp_path):
        service = CustomCodeAnalysisService(model=None)
        rb_file = tmp_path / "helper.rb"
        rb_file.write_text("module Helper; end")
        state = _make_file_state(str(rb_file))
        service.invoke_structured = lambda *args, **kwargs: None
        result = service(state).result
        assert result.conversion_outcome == "not_convertible"
        assert result.flag_reason

    def test_analysis_failure_flags_not_convertible(self, tmp_path):
        service = CustomCodeAnalysisService(model=None)
        rb_file = tmp_path / "helper.rb"
        rb_file.write_text("module Helper; end")
        state = _make_file_state(str(rb_file))

        def raise_error(*args, **kwargs):
            raise RuntimeError("llm unavailable")

        service.invoke_structured = raise_error
        result = service(state).result
        assert result.conversion_outcome == "not_convertible"
        assert result.flag_reason
