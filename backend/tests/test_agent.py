"""The ticket-comment budget is instruction, not enforcement — verify
the configured limit actually reaches the text the model reads
(system prompt + tool description)."""
import importlib
import os

import app.agent.prompts as prompts
import app.agent.tools as tools


def test_comment_limit_default_in_prompt():
    assert str(prompts.COMMENT_LIMIT) in prompts.SYSTEM_PROMPT
    assert prompts.COMMENT_LIMIT == 280


def test_comment_limit_in_tool_description():
    assert str(tools._COMMENT_LIMIT) in tools.commit_estimate.description
    assert "character" in tools.commit_estimate.description


def test_comment_limit_env_override():
    """JIRA_COMMENT_LIMIT changes what the model is told."""
    os.environ["JIRA_COMMENT_LIMIT"] = "120"
    try:
        importlib.reload(prompts)
        importlib.reload(tools)
        assert prompts.COMMENT_LIMIT == 120
        assert "120" in prompts.SYSTEM_PROMPT
        assert "120" in tools.commit_estimate.description
    finally:
        del os.environ["JIRA_COMMENT_LIMIT"]
        importlib.reload(prompts)
        importlib.reload(tools)
