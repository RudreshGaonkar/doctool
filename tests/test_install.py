import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import install


@pytest.mark.parametrize(("client", "config_path", "key", "with_type"), [
    ("antigravity", ".agents/mcp_config.json", "mcpServers", False),
    ("claude-code", ".mcp.json", "mcpServers", True),
    ("cursor", ".cursor/mcp.json", "mcpServers", False),
    ("gemini-cli", ".gemini/settings.json", "mcpServers", False),
    ("vscode", ".vscode/mcp.json", "servers", True),
])
def test_registration_preserves_settings(tmp_path, client, config_path, key, with_type):
    workspace = tmp_path / "my documents"
    path = workspace / config_path
    path.parent.mkdir(parents=True)
    other = {"command": "another-server"}
    path.write_text(json.dumps({key: {"other": other}, "existingSetting": True}), encoding="utf-8")
    expected = install.server_entry(Path(sys.executable), workspace)
    assert install.configure(client, workspace, expected) == path
    assert install.configure(client, workspace, expected) == path
    actual = json.loads(path.read_text(encoding="utf-8"))
    record = {**expected, "type": "stdio"} if with_type else expected
    assert actual == {key: {"other": other, "doctool": record}, "existingSetting": True}


def test_codex_cli_registration(tmp_path, monkeypatch):
    workspace = tmp_path / "my documents"
    workspace.mkdir()
    entry = install.server_entry(Path(sys.executable), workspace)
    calls = []
    monkeypatch.setattr(install.subprocess, "run", lambda command, **kwargs: calls.append((command, kwargs)))
    assert install.configure("codex", workspace, entry) == "Codex user MCP configuration"
    assert calls == [([
        "codex", "mcp", "add", "doctool",
        "--env", f"DOCTOOL_ROOT={workspace}",
        "--env", f"DOCTOOL_CONFIG={workspace / 'doctool.toml'}",
        "--", sys.executable, "-m", "doctool.mcp_server",
    ], {"check": True, "cwd": workspace})]


def test_generic_registration_and_stdio(tmp_path, capsys):
    workspace = tmp_path / "my documents"
    workspace.mkdir()
    entry = install.server_entry(Path(sys.executable), workspace)
    assert install.configure("generic", workspace, entry) is None
    config = json.loads(capsys.readouterr().out)
    record = config["mcpServers"]["doctool"]
    assert record == entry
    path = install.configure("generic", workspace, entry, Path("custom.json"), "servers")
    assert json.loads(path.read_text(encoding="utf-8"))["servers"]["doctool"] == {"type": "stdio", **entry}
    messages = [
        {"method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"method": "tools/list"},
        {"method": "tools/call", "params": {"name": "end_server"}},
    ]
    wire = "".join(json.dumps({"jsonrpc": "2.0", "id": index, **request}) + "\n"
                   for index, request in enumerate(messages))
    child = subprocess.run([record["command"], *record["args"]], env={**os.environ, **record["env"]},
                           cwd=workspace, input=wire, capture_output=True, text=True, timeout=20, check=True)
    initialized, listed, ended = map(json.loads, child.stdout.splitlines())
    assert initialized["result"]["serverInfo"]["name"] == "doctool"
    assert "end_server" in {tool["name"] for tool in listed["result"]["tools"]}
    assert json.loads(ended["result"]["content"][0]["text"])["status"] == "ending"


def test_client_choice_and_unattended_default(monkeypatch):
    assert install.client_choice("Claude") == "claude-code"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert install.select_client() == "generic"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "2")
    assert install.select_client() == "claude-code"
