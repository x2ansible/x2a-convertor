from typing import ClassVar

from src.inputs.bmc.index import ObjectIndex
from src.inputs.bmc.keys import SourceKey, VersionKey
from src.inputs.bmc.objects import ExportObject


class TestObjectIndex:
    DEPOT: ClassVar[dict[str, str]] = {
        "depotObjectId": "7",
        "depotObjectVersionId": "1",
    }

    def index(self, *objects: ExportObject) -> ObjectIndex:
        return ObjectIndex.from_objects(list(objects))

    def test_joins_skip_deleted_records_but_inventory_keeps_them(self):
        removed = ExportObject(
            "D2", "SDepotObject", self.DEPOT | {"deleted": "true"}, []
        )
        index = self.index(ExportObject("D1", "SDepotObject", self.DEPOT, []), removed)
        assert [d.oid for d in index.depots(VersionKey("7", "1"))] == ["D1"]
        assert index.of_kind("SDepotObject") == [index.get("D1")]
        assert removed in index.objects and index.get("D2") is removed

    def test_owned_merges_kinds_in_export_order(self):
        index = self.index(
            ExportObject("O1", "SDepotObjectOptionValue", self.DEPOT, []),
            ExportObject("P1", "SNshParameter", self.DEPOT, []),
            ExportObject("O2", "SDepotObjectOptionValue", self.DEPOT, []),
        )
        owned = index.owned(
            VersionKey("7", "1"),
            "depotObject",
            "SNshParameter",
            "SDepotObjectOptionValue",
        )
        assert [o.oid for o in owned] == ["O1", "P1", "O2"]
        assert index.owned(None, "depotObject", "SNshParameter") == []

    def test_jobs_cover_every_job_class_but_not_batch_membership(self):
        key = {"jobId": "3", "jobVersionId": "1"}
        index = self.index(
            ExportObject("J", "SNSHScriptJob", key, []),
            ExportObject("B", "SBatchJob", key, []),
            ExportObject("M", "SBatchJobJob", key, []),
        )
        assert [j.oid for j in index.jobs(VersionKey("3", "1"))] == ["J", "B"]

    def test_other_versions_share_the_job_id_but_skip_the_named_version(self):
        def job(oid: str, version: str, **extra: str) -> ExportObject:
            fields = {"jobId": "5", "jobVersionId": version}
            return ExportObject(oid, "SNSHScriptJob", fields | extra, [])

        index = self.index(
            job("V3", "3"),
            job("V5", "5"),
            job("V6", "6", deleted="true"),
            ExportObject(
                "X", "SNSHScriptJob", {"jobId": "50", "jobVersionId": "3"}, []
            ),
        )
        assert [j.oid for j in index.other_versions(VersionKey("5", "3"))] == ["V5"]
        assert [j.oid for j in index.other_versions(VersionKey("5", "4"))] == [
            "V3",
            "V5",
        ]
        assert index.other_versions(VersionKey("9", "1")) == []

    def test_incoming_links_record_reference_and_source(self):
        index = self.index(
            ExportObject("O1", "SBatchJob", {}, ["R1:O2", "R2:O2"]),
            ExportObject("O2", "SBatchJobJob", {}, []),
        )
        assert [(src.oid, ref) for src, ref in index.incoming["O2"]] == [
            ("O1", "R1"),
            ("O1", "R2"),
        ]

    def test_extended_class_source_key_matches_its_single_id(self):
        index = self.index(
            ExportObject(
                "X", "SExtendedObjectClass", {"extendedObjectClassId": "42"}, []
            )
        )
        key = SourceKey("SExtendedObjectClassKeyImpl", ("42",))
        assert [o.oid for o in index.source_candidates(key)] == ["X"]
        assert index.source_candidates(SourceKey("SJobKeyImpl", ("42",))) == []

    def test_unique_never_picks_by_order(self):
        a, b = (ExportObject(i, "SDepotObject", {}, []) for i in "AB")
        assert ObjectIndex.unique([a]) is a
        assert ObjectIndex.unique([a, b]) is None
        assert ObjectIndex.unique([]) is None
