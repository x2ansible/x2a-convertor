from pathlib import Path
from typing import ClassVar

import pytest

from src.inputs.bmc.export import BladeLogicExport, ExportObject
from src.inputs.bmc.specification import InputSpecification


class TestJobTree:
    """Daily -> (RedHat -> RHEL6..9, Suse -> SLES12, SLES13).

    RHEL8 is bound to a script and owns option 400; SLES12 is bound to a template.
    """

    LEAVES: ClassVar[dict[int, list[str]]] = {
        2: ["RHEL6", "RHEL7", "RHEL8", "RHEL9"],
        3: ["SLES12", "SLES13"],
    }

    @staticmethod
    def job(oid: str, kind: str, job_id: int, name: str) -> ExportObject:
        fields = {"jobId": str(job_id), "jobVersionId": "1", "name": name}
        return ExportObject(oid, kind, fields, [])

    @staticmethod
    def member(parent: int, child: int, seq: int, **extra: str) -> ExportObject:
        fields = {
            "batchJobId": str(parent),
            "batchJobVersionId": "1",
            "jobId": str(child),
            "jobVersionId": "1",
            "sequenceId": str(seq),
        }
        return ExportObject(f"M{child}", "SBatchJobJob", fields | extra, [])

    def records(self, source_key: str = "DBKey:SJobKeyImpl:1-1") -> BladeLogicExport:
        objects = [
            self.job("B1", "SBatchJob", 1, "Daily"),
            self.job("B2", "SBatchJob", 2, "RedHat"),
            self.job("B3", "SBatchJob", 3, "Suse"),
            # Exported out of order: sequence, not XML order, decides.
            self.member(1, 3, 2),
            self.member(1, 2, 1),
        ]
        for batch, names in self.LEAVES.items():
            for seq, name in enumerate(names, start=1):
                job_id = batch * 10 + seq
                objects.append(self.job(f"J{job_id}", "SNSHScriptJob", job_id, name))
                objects.append(self.member(batch, job_id, seq))
        depot = {"depotObjectId": "7", "depotObjectVersionId": "2"}
        rhel8 = {"jobId": "23", "jobVersionId": "1"}
        objects.append(
            ExportObject("D7", "SDepotObject", depot | {"objectTypeId": "1"}, [])
        )
        objects.append(ExportObject("JD", "SJobDepotObject", rhel8 | depot, []))
        objects.append(
            ExportObject(
                "V",
                "SJobOptionValue",
                {
                    "jobId": "23",
                    "jobVersionId": "1",
                    "optionId": "400",
                    "optionValue": "x",
                },
                [],
            )
        )
        template = {"templateId": "9", "templateVersionId": "3"}
        sles12 = {"jobId": "31", "jobVersionId": "1"}
        objects.append(ExportObject("T9", "STemplate", template | {"name": "CIS"}, []))
        objects.append(ExportObject("JT", "SJobTemplate", sles12 | template, []))
        return BladeLogicExport(Path("blexport.xml"), source_key, objects, [])

    def test_tree_nests_members_in_sequence_order(self):
        lines = self.records().graph.job_tree.format_lines()
        assert lines[:3] == [
            "- SBatchJob Daily (B1)",
            "  - SBatchJob RedHat (B2) — step 1 via M2",
            "    - SNSHScriptJob RHEL6 (J21) — step 1 via M21",
        ]
        assert "  - SBatchJob Suse (B3) — step 2 via M3" in lines
        assert (
            "    - SNSHScriptJob RHEL8 (J23) — step 3 via M23; "
            "depot object 7 v2 (D7, NSHSCRIPT) via JD; job options 400 (V)" in lines
        )
        assert (
            "    - SNSHScriptJob SLES12 (J31) — step 1 via M31; "
            "template CIS 9 v3 (T9) via JT" in lines
        )
        assert lines[-1] == "    - SNSHScriptJob SLES13 (J32) — step 2 via M32"
        assert not any("`x`" in line or "= x" in line for line in lines)
        assert len(lines) == 9

    @pytest.mark.parametrize(
        ("type_field", "label"),
        [
            ({"objectTypeId": "28"}, "BLPACKAGE"),
            ({"objectTypeId": "99999"}, "objectTypeId 99999"),
            ({}, "type not recorded"),
        ],
    )
    def test_depot_binding_names_the_depot_object_type(self, type_field, label):
        base = self.records()
        depot = {"depotObjectId": "8", "depotObjectVersionId": "1"}
        rhel9 = {"jobId": "24", "jobVersionId": "1"}
        export = BladeLogicExport(
            base.path,
            base.source_key,
            [
                *base.objects,
                ExportObject("D8", "SDepotObject", depot | type_field, []),
                ExportObject("JD8", "SJobDepotObject", rhel9 | depot, []),
            ],
            [],
        )
        lines = export.graph.job_tree.format_lines()
        assert (
            f"    - SNSHScriptJob RHEL9 (J24) — step 4 via M24; "
            f"depot object 8 v1 (D8, {label}) via JD8" in lines
        )
        assert not any("script depot" in line for line in lines)

    def test_position_names_every_ancestor_up_to_the_entry(self):
        tree = self.records().graph.job_tree
        assert tree.positions("J23") == [
            "`Daily` (B1) → `RedHat` (B2, step 1 via M2) → `RHEL8` (J23, step 3 via M23)"
        ]
        assert tree.positions("B1") == ["`Daily` (B1) (the entry)"]

    def test_member_entry_marks_other_batches_as_detached(self):
        tree = self.records("DBKey:SJobKeyImpl:2-1").graph.job_tree
        assert [n.oid for n in tree.roots] == ["B2"]
        assert [n.oid for n in tree.detached] == ["B1"]
        assert tree.positions("J23")[0].startswith("`RedHat` (B2) → `RHEL8`")
        assert tree.positions("J31")[0].endswith(
            "(batch tree not reached from the entry)"
        )

    def test_cycles_and_unresolved_members_are_shown_not_followed(self):
        base = self.records()
        export = BladeLogicExport(
            base.path,
            base.source_key,
            [*base.objects, self.member(2, 1, 9), self.member(3, 99, 9)],
            [],
        )
        lines = export.graph.job_tree.format_lines()
        assert (
            "    - SBatchJob Daily (B1) — step 9 via M1; "
            "cycle: already an ancestor, not expanded" in lines
        )
        assert "    - unresolved job 99 v1 — step 9 via M99" in lines

    def test_parameters_reference_the_job_position(self):
        text = InputSpecification.from_export(self.records()).markdown
        assert (
            "Position in the job tree: `Daily` (B1) → `RedHat` (B2, step 1 via M2) "
            "→ `RHEL8` (J23, step 3 via M23)." in text
        )

    @pytest.mark.parametrize("source_key", ["", "DBKey:SJobKeyImpl:21-1"])
    def test_section_without_entry_or_members(self, source_key):
        export = BladeLogicExport(
            Path("blexport.xml"),
            source_key,
            [self.job("J21", "SNSHScriptJob", 21, "RHEL6")],
            [],
        )
        tree = export.graph.job_tree
        assert not tree.has_members
        expected = (
            "Entry job unresolved" if not source_key else "The entry is not a batch job"
        )
        assert tree.format_section().startswith(expected)
        assert (
            "Position in the job tree"
            not in InputSpecification.from_export(export).markdown
        )


class TestVersionMismatch:
    """Daily -> SLES12 (recorded v3, exported v5) -> SP0 (recorded v4, exported v5).

    The shape of a real export: jobs edited after they joined a batch are exported
    only at their later version, so an exact join would cut the branch off.
    """

    @staticmethod
    def job(oid: str, kind: str, job_id: int, version: int, name: str) -> ExportObject:
        fields = {"jobId": str(job_id), "jobVersionId": str(version), "name": name}
        return ExportObject(oid, kind, fields, [])

    @staticmethod
    def member(
        oid: str, parent: int, child: int, version: int, seq: int
    ) -> ExportObject:
        fields = {
            "batchJobId": str(parent),
            "batchJobVersionId": "1",
            "jobId": str(child),
            "jobVersionId": str(version),
            "sequenceId": str(seq),
        }
        return ExportObject(oid, "SBatchJobJob", fields, [])

    def export(self, *extra: ExportObject) -> BladeLogicExport:
        objects = [
            self.job("B1", "SBatchJob", 1, 1, "Daily"),
            self.job("B2", "SBatchJob", 2, 5, "SLES12"),
            self.job("J3", "SNSHScriptJob", 3, 5, "SP0"),
            self.job("J4", "SNSHScriptJob", 4, 1, "SP3"),
            self.member("M2", 1, 2, 3, 0),
            # The SLES12 batch's own memberships name its exported version.
            ExportObject(
                "M3",
                "SBatchJobJob",
                {
                    "batchJobId": "2",
                    "batchJobVersionId": "5",
                    "jobId": "3",
                    "jobVersionId": "4",
                    "sequenceId": "0",
                },
                [],
            ),
            ExportObject(
                "M4",
                "SBatchJobJob",
                {
                    "batchJobId": "2",
                    "batchJobVersionId": "5",
                    "jobId": "4",
                    "jobVersionId": "1",
                    "sequenceId": "1",
                },
                [],
            ),
            *extra,
        ]
        return BladeLogicExport(
            Path("blexport.xml"), "DBKey:SJobKeyImpl:1-1", objects, []
        )

    def test_member_exported_at_another_version_is_joined_and_labelled(self):
        tree = self.export().graph.job_tree
        assert tree.format_lines() == [
            "- SBatchJob Daily (B1)",
            "  - SBatchJob SLES12 (B2) — step 0 via M2; "
            "membership names v3, export holds only v5: joined by jobId",
            "    - SNSHScriptJob SP0 (J3) — step 0 via M3; "
            "membership names v4, export holds only v5: joined by jobId",
            "    - SNSHScriptJob SP3 (J4) — step 1 via M4",
        ]
        assert tree.detached == ()

    def test_position_reaches_the_entry_and_keeps_the_note(self):
        export = self.export()
        assert export.graph.job_tree.positions("J4") == [
            "`Daily` (B1) → `SLES12` (B2, step 0 via M2, membership names v3, "
            "export holds only v5: joined by jobId) → `SP3` (J4, step 1 via M4)"
        ]
        assert "not reached through batch membership" not in (
            InputSpecification.from_export(export).markdown
        )

    def test_several_exported_versions_are_named_but_not_joined(self):
        other = self.job("B2b", "SBatchJob", 2, 6, "SLES12")
        lines = self.export(other).graph.job_tree.format_lines()
        assert (
            "  - unresolved job 2 v3 — step 0 via M2; membership names v3, "
            "export holds v5 (B2), v6 (B2b): ambiguous, not joined" in lines
        )
        assert "Batch trees in the export that the entry does not reach:" in lines

    def test_absent_job_stays_unresolved_without_a_note(self):
        lines = self.export(
            self.member("M9", 1, 99, 1, 1)
        ).graph.job_tree.format_lines()
        assert "  - unresolved job 99 v1 — step 1 via M9" in lines

    def test_exact_match_wins_even_when_it_is_ambiguous(self):
        twin = self.job("B2c", "SBatchJob", 2, 3, "SLES12 copy")
        twin_again = self.job("B2d", "SBatchJob", 2, 3, "SLES12 copy")
        membership = self.export(twin, twin_again).graph.memberships[0]
        assert membership.child is None and membership.other_versions == ()
