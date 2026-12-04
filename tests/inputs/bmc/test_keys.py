import pytest

from src.inputs.bmc.keys import SourceKey, VersionKey


class TestVersionKey:
    def test_reads_prefixed_id_and_version(self):
        fields = {"batchJobId": "5", "batchJobVersionId": "2", "jobId": "9"}
        assert VersionKey.read(fields, "batchJob") == VersionKey("5", "2")

    @pytest.mark.parametrize(
        "fields",
        [
            {"jobId": "5"},
            {"jobVersionId": "1"},
            {"jobId": "", "jobVersionId": "1"},
            {"jobId": "5", "jobVersionId": "null"},
        ],
    )
    def test_missing_part_never_joins(self, fields):
        assert VersionKey.read(fields, "job") is None


class TestSourceKey:
    def test_parses_family_and_ids(self):
        key = SourceKey.parse("DBKey:SJobKeyImpl:11-2")
        assert key == SourceKey("SJobKeyImpl", ("11", "2"))
        assert key is not None and key.version_key() == VersionKey("11", "2")

    @pytest.mark.parametrize("text", ["", "not exported", "Key:SJobKeyImpl:1-2"])
    def test_rejects_other_shapes(self, text):
        assert SourceKey.parse(text) is None

    def test_single_id_has_no_version(self):
        key = SourceKey.parse("DBKey:SExtendedObjectClassKeyImpl:42")
        assert key is not None and key.version_key() is None
