from pathlib import Path
from runpy import run_path
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from src.types.base_state import BaseState


class ProbeModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        assert len(tools) == 1 and tool_choice == "required"
        return self


class TestFileProbe:
    @pytest.mark.parametrize("mode", ["ok", "skipped", "guess"])
    def test_requires_model_calls_and_correct_answer(self, tmp_path, mode):
        path = tmp_path / "probe.txt"
        path.write_text("PROBE_START\nabc123\n")
        calls = [
            ("grep_file", {"path": str(path), "pattern": "^PROBE_START$"}),
            ("read_file", {"file_path": str(path), "start_line": 2}),
        ]
        replies = [
            AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])
            for name, args in calls
        ]
        if mode == "skipped":
            replies = []
        replies.append(AIMessage(content="wrong" if mode == "guess" else "abc123"))
        agent = run_path(
            str(Path(__file__).resolve().parents[1] / "eloy-test-agent.py")
        )["FileProbeAgent"]
        with patch(
            "src.base_agent.get_model", return_value=ProbeModel(responses=replies)
        ):
            result = agent(path)(BaseState(path=str(path), user_message="probe"))
        assert result.failed == (mode != "ok")
