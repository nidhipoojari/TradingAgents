"""provider_names mirrors the OpenAI-compatible registry so the CLI can start without langchain_openai."""

from __future__ import annotations

import subprocess
import sys

import pytest

from tradingagents.llm_clients import openai_client, provider_names


@pytest.mark.unit
def test_the_light_names_equal_the_registry():
    assert set(openai_client.OPENAI_COMPATIBLE_PROVIDERS) == provider_names.OPENAI_COMPATIBLE_NAMES
    assert provider_names.SIGNED_IN_PROVIDERS == openai_client.SIGNED_IN_PROVIDERS
    for name in ("google", "anthropic", "azure", "bedrock", "GOOGLE", "", None):
        assert provider_names.in_openai_family(name) is False
    assert provider_names.in_openai_family("OpenAI") and provider_names.in_openai_family("chatgpt")


@pytest.mark.unit
def test_the_cli_imports_no_openai_sdk_until_an_openai_provider_is_used():
    """Start-up cost: importing the CLI must not load langchain_openai / openai (measured ~1.5 s)."""
    code = ("import sys, cli.main; "
            "print(sorted(m for m in ('langchain_openai', 'openai') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"


@pytest.mark.unit
def test_looking_up_a_retry_policy_loads_no_openai_sdk():
    """service.describe_for calls policy_for at the start of every run; it once imported langchain_openai
    there, which stalled a worker's parent past its 3 s heartbeat limit."""
    code = ("import sys; from tradingagents.llm_clients.retry_policy import policy_for, OPENAI, UNKNOWN; "
            "assert policy_for('xai') is OPENAI and policy_for('nobody') is UNKNOWN; "
            "print(sorted(m for m in ('langchain_openai', 'openai') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"
