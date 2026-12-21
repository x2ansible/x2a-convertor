"""Tests for Chef analyzer scoping of custom code analysis."""

from src.inputs.chef.analyzer import ChefSubagent
from src.inputs.chef.models import CustomCodeAnalysis
from src.inputs.chef.state import ChefState
from src.utils.logging import get_logger


class TestAnalyzeCustomCodeScoping:
    def test_scans_only_selected_cookbook(self, tmp_path):
        cookbook = tmp_path / "nginx-multisite"
        resources = cookbook / "resources"
        resources.mkdir(parents=True)
        (resources / "fetch_token.rb").write_text("provides :fetch_token")

        dependency = tmp_path / "deps" / "other-cookbook"
        dep_libraries = dependency / "libraries"
        dep_libraries.mkdir(parents=True)
        (dep_libraries / "helper.rb").write_text("module Helper; end")

        subagent = object.__new__(ChefSubagent)

        def fake_service(file_state):
            return file_state.update(
                result=CustomCodeAnalysis(component_type="library", name="stub")
            )

        subagent._custom_code_service = fake_service  # pyrefly: ignore
        state = ChefState(
            path=str(cookbook),
            user_message="",
            specification="",
            dependency_paths=[str(dependency)],
            export_path=None,
        )
        results = subagent._analyze_custom_code(state, get_logger("test"))

        assert len(results) == 1
        assert "fetch_token.rb" in results[0].file_path
        assert "helper.rb" not in results[0].file_path
