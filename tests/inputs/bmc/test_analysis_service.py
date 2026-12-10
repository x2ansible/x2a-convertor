from unittest.mock import Mock

import pytest

from src.inputs.bmc.analysis_service import AnalysisService
from src.inputs.bmc.nsh import NshAnalysis, NshAnalysisService
from src.types.file_analysis_state import FileAnalysisState


class TestAnalysisService:
    def test_explains_source_without_running_it(self, tmp_path, monkeypatch):
        path = tmp_path / "example.sh"
        marker = tmp_path / "marker"
        path.write_text(f'touch "{marker}"\n')
        result = NshAnalysis(
            input_variables=[], purpose="Create a marker file.", steps=[]
        )
        service = AnalysisService(path, model=Mock())
        invoke = Mock(return_value=result)
        monkeypatch.setattr(service.analysis_agent, "invoke_structured", invoke)

        assert (
            service.analyze().explain()
            == "Create a marker file.\n\n**Caller inputs**\n\nNone identified.\n\n**Operations in execution order**\n\nNo executable operations identified by static analysis."
        )
        assert invoke.call_args.args[0] is NshAnalysis
        assert not marker.exists()

    def test_plain_shell_step_omits_inapplicable_fields(self):
        result = NshAnalysis.model_validate(
            {
                "input_variables": [],
                "purpose": "Print a greeting.",
                "steps": [
                    {
                        "line": 1,
                        "command_name": "echo",
                        "kind": "shell",
                        "activity": "other",
                        "effect": "Prints hello.",
                        "reads": [],
                        "writes": [],
                    }
                ],
            }
        )
        assert result.explain().endswith("- Prints hello. (`echo`, L1)")

    def test_inputs_precede_operations_and_preserve_binding(self):
        report = NshAnalysis.model_validate(
            {
                "input_variables": [
                    {
                        "source": "$@[3]",
                        "variable": "host_list",
                        "line": 8,
                        "description": "Target hosts.",
                    },
                    {
                        "source": "-o",
                        "variable": "staging_dir",
                        "line": 4,
                        "description": "Staging directory.",
                    },
                ],
                "purpose": "Stage files.",
                "steps": [],
            }
        )
        inputs = (
            report.explain()
            .partition("**Caller inputs**\n\n")[2]
            .partition("\n\n**Operations")[0]
        )
        assert inputs.splitlines() == [
            "- `$@[3]` → `host_list`: Target hosts. (L8)",
            "- `-o` → `staging_dir`: Staging directory. (L4)",
        ]

    def test_operations_keep_loop_body_and_alternatives_together(self):
        loop = "For each host in the caller's list"
        warning = "If the property is empty"
        apply = "Otherwise"
        base = {"kind": "shell", "activity": "other", "reads": [], "writes": []}
        analysis = NshAnalysis.model_validate(
            {
                "input_variables": [],
                "purpose": "Apply an inventory setting.",
                "steps": [
                    base
                    | {
                        "line": 4,
                        "command_name": "blcli_execute",
                        "kind": "blcli",
                        "operation": "Server printPropertyValue",
                        "effect": "Read the selected host's site.",
                        "within": [loop],
                        "reads": ["SITE"],
                    },
                    base
                    | {
                        "line": 6,
                        "command_name": "echo",
                        "effect": "Print a warning without changing the record.",
                        "within": [loop, warning],
                    },
                    base
                    | {
                        "line": 8,
                        "command_name": "nsh",
                        "effect": "Request the site update.",
                        "within": [loop, apply],
                        "writes": ["SITE"],
                        "script_target": "$helper",
                    },
                    base
                    | {
                        "line": 11,
                        "command_name": "echo",
                        "effect": "Report completion.",
                    },
                ],
            }
        )
        assert analysis.format_operations().splitlines() == [
            f"- **{loop}**",
            "  - Read the selected host's site. (`blcli_execute Server printPropertyValue`, L4) Reads: `SITE`.",
            f"  - **{warning}**",
            "    - Print a warning without changing the record. (`echo`, L6)",
            f"  - **{apply}**",
            "    - Request the site update. (`nsh`, L8) Writes: `SITE`. Script target: `$helper`.",
            "- Report completion. (`echo`, L11)",
        ]

    def test_reports_missing_analysis(self, tmp_path, monkeypatch):
        path = tmp_path / "empty.nsh"
        path.touch()
        service = AnalysisService(path, model=Mock())
        monkeypatch.setattr(
            service.analysis_agent, "invoke_structured", Mock(return_value=None)
        )
        with pytest.raises(ValueError, match="No structured NSH analysis"):
            service.analyze()


class TestNshAnalysisLogging:
    def test_step_without_command_cites_only_the_line(self):
        result = NshAnalysis.model_validate(
            {
                "input_variables": [],
                "purpose": "Set a variable.",
                "steps": [
                    {
                        "line": 3,
                        "command_name": None,
                        "kind": "control",
                        "activity": "other",
                        "effect": "Assign the lookup table path.",
                        "reads": [],
                        "writes": ["NETTBL"],
                    }
                ],
            }
        )
        assert result.steps[0].explain() == (
            "Assign the lookup table path. (L3) Writes: `NETTBL`."
        )

    def test_log_lines_during_analysis_name_the_file(self, tmp_path, monkeypatch):
        path = tmp_path / "job.nsh"
        path.write_text("echo hi\n")
        agent = NshAnalysisService(model=Mock())
        seen = []

        def invoke(schema, messages, metrics):
            seen.append(agent._log._context.get("file"))
            return None

        monkeypatch.setattr(agent, "invoke_structured", invoke)
        state = agent(FileAnalysisState(path=str(path), user_message=""))
        assert state.failed and seen == [str(path)]
        assert "file" not in agent._log._context
