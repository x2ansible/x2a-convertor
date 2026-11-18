from pathlib import Path

import pytest

from src.inputs.bmc.export import BladeLogicExport, ExportObject
from src.inputs.bmc.specification import InputSpecification, SectionRenderer


class TestInputSpecification:
    @pytest.fixture
    def export(self):
        depot = {"depotObjectId": "8", "depotObjectVersionId": "1"}
        job = {"jobId": "5", "jobVersionId": "2"}
        param = depot | {"nshParameterId": "1"}
        records = [
            ("Job", "SNSHScriptJob", job | {"name": "Inventory"}),
            ("D", "SDepotObject", depot | {"name": "Stored inventory script"}),
            ("L", "SDepotObjectLocation", depot | {"fileLocationId": "42"}),
            (
                "F",
                "SFileLocation",
                {"fileLocationId": "42", "relativePath": "scripts/test.nsh"},
            ),
            (
                "P10",
                "SNshParameter",
                depot
                | {
                    "nshParameterId": "2",
                    "parameterName": "format",
                    "nshIndex": "10",
                    "defaultValue": "",
                },
            ),
            (
                "P2",
                "SNshParameter",
                param
                | {
                    "parameterName": "target",
                    "nshIndex": "2",
                    "defaultValue": "secret",
                    "commandArgument": "",
                    "parameterFlags": "7",
                },
            ),
            ("R", "SJobNshParamRuntime", job | param | {"skipFlag": "false"}),
            ("V", "SJobNshParameterValue", job | param | {"value": "secret"}),
            (
                "Other",
                "SJobNshParameterValue",
                job | param | {"depotObjectVersionId": "2", "value": ""},
            ),
            (
                "J",
                "SJobOptionValue",
                job | {"optionId": "400", "optionValue": "secret"},
            ),
            ("O", "SDepotObjectOptionValue", depot | {"optionId": "400"}),
            ("Removed", "SNshParameter", param | {"deleted": "true"}),
        ]
        export = BladeLogicExport(
            Path("blexport.xml"),
            "",
            [ExportObject(i, k, f, []) for i, k, f in records],
            [Path("files/scripts/test.nsh")],
        )
        return export

    @pytest.fixture
    def spec(self, export):
        return InputSpecification.from_export(export)

    def test_definitions_are_ordered_by_index_and_show_defaults(self, spec):
        text = spec.markdown
        assert "files/scripts/test.nsh (bundled)" in text
        assert "| P2 | 1 | target | 2 | empty | 7 | `secret` |" in text
        assert "| P10 | 2 | format | 10 | absent | absent | empty |" in text
        assert text.index("| P2 |") < text.index("| P10 |")
        assert "Removed" not in text

    def test_combines_skip_and_override_evidence_for_the_same_input(self, spec):
        text = spec.markdown
        _, v1, v2 = text.split("#### Job 5 v2 (Inventory) — script depot 8 v")
        assert v1.strip() == (
            "1\n\n- **target** (parameter 1, definition P2): "
            "Skip settings: flag — not marked to skip; value — not recorded (R). "
            "Override: `secret` (V)."
        )
        assert v2.startswith(
            "2\n\n- **Parameter 1** (definition unresolved): Override: field is empty (Other)."
        )
        assert "SJobNsh" not in text

    def test_job_options_name_the_owner_and_keep_depot_options_separate(self, spec):
        text = spec.markdown.split("### Job options\n", 1)[1]
        jobs, depot = text.split("### Depot options\n")
        assert (
            "#### Inventory (job 5, version 2; Job)\n\n- Value recorded: 400 = `secret` (J)."
            in jobs
        )
        assert "|" not in jobs + depot
        assert (
            "#### Stored inventory script (depot item 8, version 1; D)\n\n- No value field in the record: 400 (O)."
            in depot
        )
        assert not spec.matches(spec.markdown.replace("400 (O)", "400"))
        assert not spec.matches(spec.markdown.replace(" (J).", "."))

    def test_job_options_group_value_states_without_merging_unrelated_records(self):
        job = {"jobId": "12", "jobVersionId": "1"}
        records = [
            ExportObject(oid, "SJobOptionValue", job | fields, [])
            for oid, fields in [
                ("O1", {"optionId": "250", "optionValue": "secret"}),
                ("O2", {"optionId": "251", "optionValue": "false"}),
                ("O3", {"optionId": "250", "optionValue": ""}),
                ("O4", {"optionId": "253"}),
                ("O5", {"jobVersionId": "2", "optionId": "250"}),
                ("O6", {"jobVersionId": "", "optionId": "251"}),
                ("O7", {"jobVersionId": "", "optionId": "251"}),
                ("O8", {"deleted": "true", "optionId": "999"}),
            ]
        ]
        export = BladeLogicExport(Path("blexport.xml"), "", records, [])
        text = InputSpecification.from_export(export).markdown
        assert (
            "#### Job 12, version 1\n\n- Value recorded: 250 = `secret` (O1), 251 = `false` (O2).\n- Value field is empty: 250 (O3).\n- No value field in the record: 253 (O4)."
            in text
        )
        assert (
            "#### Job 12, version 2\n\n- No value field in the record: 250 (O5)."
            in text
        )
        assert text.count("#### Job 12, version empty") == 2
        assert "O8" not in text

    def test_depot_settings_stay_with_their_version_even_if_the_owner_is_ambiguous(
        self,
    ):
        key = {"depotObjectId": "8", "depotObjectVersionId": "1"}
        kind = "SDepotObjectOptionValue"
        records = [
            ExportObject("D1", "SDepotObject", key | {"name": "Script A"}, []),
            ExportObject("D2", "SDepotObject", key | {"name": "Script B"}, []),
            ExportObject(
                "O1", kind, key | {"optionId": "402", "optionValue": "secret"}, []
            ),
            ExportObject("O2", kind, key | {"optionId": "400", "optionValue": ""}, []),
            ExportObject(
                "O3", kind, key | {"optionId": "402", "depotObjectVersionId": "2"}, []
            ),
            ExportObject("O4", kind, key | {"deleted": "true"}, []),
        ]
        export = BladeLogicExport(Path("blexport.xml"), "", records, [])
        text = InputSpecification.from_export(export).markdown
        assert (
            "#### Depot item 8, version 1\n\n- Value recorded: 402 = `secret` (O1).\n- Value field is empty: 400 (O2)."
            in text
        )
        assert (
            "#### Depot item 8, version 2\n\n- No value field in the record: 402 (O3)."
            in text
        )
        assert all(
            value not in text
            for value in ("Script A", "Script B", "O4", "### Job options")
        )

    def test_ambiguous_definition_is_not_chosen_by_xml_order(self):
        key = {"depotObjectId": "8", "depotObjectVersionId": "1", "nshParameterId": "2"}
        records = [ExportObject(oid, "SNshParameter", key, []) for oid in ("A", "B")]
        records.append(
            ExportObject(
                "R",
                "SJobNshParamRuntime",
                key | {"jobId": "5", "jobVersionId": "1"},
                [],
            )
        )
        export = BladeLogicExport(Path("blexport.xml"), "", records, [])
        assert (
            "- **Parameter 2** (definition unresolved): Skip settings: flag — not recorded; value — not recorded (R)."
            in InputSpecification.from_export(export).markdown
        )

    @pytest.mark.parametrize(
        ("flag", "value", "expected"),
        [
            ("false", "false", "Neither flag nor value"),
            ("true", "false", "Only the flag"),
            ("false", "true", "Only the value"),
            ("true", "true", "Both the flag and the value"),
            ("", "unknown", "flag — field is empty; value — unknown"),
        ],
    )
    def test_distinguishes_which_part_is_marked_to_skip(self, flag, value, expected):
        record = ExportObject(
            "O17", "SJobNshParamRuntime", {"skipFlag": flag, "skipValue": value}, []
        )
        graph = BladeLogicExport(Path("blexport.xml"), "", [], []).graph
        fact = SectionRenderer(graph).runtime_fact(record)
        assert expected in fact and fact.endswith("(O17).")

    def test_unresolved_or_different_job_versions_do_not_share_an_input(self):
        common = {
            "jobId": "5",
            "depotObjectId": "8",
            "depotObjectVersionId": "1",
            "nshParameterId": "1",
        }
        records = [
            ExportObject(f"V{i}", "SJobNshParameterValue", common | version, [])
            for i, version in enumerate(
                [{"jobVersionId": "1"}, {"jobVersionId": "2"}, {}, {}]
            )
        ]
        records.append(
            ExportObject(
                "Deleted", "SJobNshParameterValue", common | {"deleted": "true"}, []
            )
        )
        text = InputSpecification.from_export(
            BladeLogicExport(Path("blexport.xml"), "", records, []),
        ).markdown
        assert text.count("- **Parameter 1**") == 4 and "Deleted" not in text
        for i, version in enumerate(["1", "2", "absent", "absent"]):
            assert (
                f"#### Job 5 v{version} — script depot 8 v1\n\n- **Parameter 1** (definition unresolved): Override: field not present (V{i})."
                in text
            )

    def test_replace_model_section_and_reject_changed_facts(self, spec):
        report = spec.compose(
            "# Source Analysis\n## Parameters and Options\nBoth inputs are required.\n## Dependencies\nNSH"
        )
        assert (
            spec.matches(report)
            and "Both inputs" not in report
            and report.startswith("# Source Analysis\n## Dependencies\nNSH")
            and report.endswith(spec.markdown)
        )
        assert not spec.matches(
            report.replace("flag — not marked to skip", "flag — marked to skip")
        )
        assert not spec.matches(report.replace(" (V).", "."))
        assert not spec.matches(report + "\n" + spec.markdown)
        assert spec.compose(report) == report

    def test_recorded_values_are_always_shown(self, export):
        text = InputSpecification.from_export(export).markdown
        # "target" is not a secret-like name, so its default and override are shown.
        assert "| P2 | 1 | target | 2 | empty | 7 | `secret` |" in text
        assert "Override: `secret` (V)." in text
        assert "Override: field is empty (Other)." in text
        assert "- Value recorded: 400 = `secret` (J)." in text
        assert "- No value field in the record: 400 (O)." in text
        assert "present (withheld" not in text and "but withheld" not in text

    @pytest.mark.parametrize(
        "name", ["db_password", "API_TOKEN", "opt_credentials", "ssh_private_key"]
    )
    def test_secret_like_names_stay_withheld(self, name):
        key = {"depotObjectId": "8", "depotObjectVersionId": "1", "nshParameterId": "1"}
        job = {"jobId": "5", "jobVersionId": "1"}
        records = [
            ExportObject(
                "P",
                "SNshParameter",
                key | {"parameterName": name, "defaultValue": "s3"},
                [],
            ),
            ExportObject("V", "SJobNshParameterValue", key | job | {"value": "s3"}, []),
        ]
        export = BladeLogicExport(Path("blexport.xml"), "", records, [])
        text = InputSpecification.from_export(export).markdown
        assert "s3" not in text
        assert "| present (withheld: name suggests a secret) |" in text
        assert (
            "Override: value recorded but withheld (name suggests a secret) (V)."
            in text
        )

    def test_shown_values_cannot_break_the_markdown(self):
        key = {"depotObjectId": "8", "depotObjectVersionId": "1", "nshParameterId": "1"}
        value = "a|b `c`\nnext" + "x" * 400
        records = [
            ExportObject(
                "P",
                "SNshParameter",
                key | {"parameterName": "p", "defaultValue": value},
                [],
            )
        ]
        export = BladeLogicExport(Path("blexport.xml"), "", records, [])
        text = InputSpecification.from_export(export).markdown
        row = next(line for line in text.splitlines() if line.startswith("| P |"))
        assert row.count(" | ") == 6  # The pipe in the value is escaped.
        assert "`` a\\|b `c` next" in row and row.endswith("(+112 chars) `` |")
