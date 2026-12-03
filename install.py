"""Install doctool and register the workspace stdio server in one command."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile
import venv

JSON_CLIENTS = {
    "antigravity": (".agents/mcp_config.json", "mcpServers", False),
    "claude-code": (".mcp.json", "mcpServers", True),
    "cursor": (".cursor/mcp.json", "mcpServers", False),
    "gemini-cli": (".gemini/settings.json", "mcpServers", False),
    "vscode": (".vscode/mcp.json", "servers", True),
}
CLIENTS = {
    "antigravity": "Antigravity",
    "claude-code": "Claude Code",
    "codex": "Codex",
    "cursor": "Cursor",
    "gemini-cli": "Gemini CLI",
    "vscode": "VS Code",
    "generic": "Other local stdio MCP client",
    "none": "CLI only",
}


def register(path, key, entry):
    settings = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    if not isinstance(settings, dict) or not isinstance(settings.get(key, {}), dict):
        raise ValueError(f"{path} must contain a JSON object with an object named {key}.")
    settings.setdefault(key, {})["doctool"] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(settings, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def client_choice(value):
    return {"claude": "claude-code", "gemini": "gemini-cli"}.get(value.casefold(), value.casefold())


def select_client():
    if not sys.stdin.isatty():
        return "generic"
    print("Which MCP client do you use?")
    choices = tuple(CLIENTS)
    for index, label in enumerate(CLIENTS.values(), start=1):
        print(f"  {index}. {label}")
    while True:
        try:
            answer = input("Client number or name: ").strip()
        except EOFError:
            return "generic"
        if answer.isdecimal() and 1 <= int(answer) <= len(choices):
            return choices[int(answer) - 1]
        client = client_choice(answer)
        if client in CLIENTS:
            return client
        print("Enter one of the listed choices.")


def server_entry(executable, workspace):
    return {
        "command": str(executable),
        "args": ["-m", "doctool.mcp_server"],
        "env": {"DOCTOOL_ROOT": str(workspace), "DOCTOOL_CONFIG": str(workspace / "doctool.toml")},
    }


def configure(client, workspace, entry, config_path=None, config_key="mcpServers"):
    if client in JSON_CLIENTS:
        filename, key, include_type = JSON_CLIENTS[client]
        path = workspace / filename
        register(path, key, {"type": "stdio", **entry} if include_type else entry)
        return path
    if client == "codex":
        arguments = ["codex", "mcp", "add", "doctool"]
        for key, value in entry["env"].items():
            arguments.extend(("--env", f"{key}={value}"))
        subprocess.run([*arguments, "--", entry["command"], *entry["args"]], check=True, cwd=workspace)
        return "Codex user MCP configuration"
    if client == "generic":
        record = {"type": "stdio", **entry} if config_key == "servers" else entry
        if config_path is not None:
            path = workspace / config_path.expanduser()
            register(path, config_key, record)
            return path
        print(json.dumps({config_key: {"doctool": record}}, ensure_ascii=False, indent=2))
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=client_choice, choices=CLIENTS, help="Choose a client without prompting.")
    parser.add_argument("--workspace", type=Path, default=Path.cwd(), help="Workspace doctool may access.")
    parser.add_argument("--config", type=Path, help="For generic clients, merge into this JSON file.")
    parser.add_argument("--config-key", help="For generic clients, use this server map key (default: mcpServers).")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 11):
        parser.error("Python 3.11 or later is required.")
    source = Path(__file__).resolve().parent
    workspace = args.workspace.resolve(strict=True)
    if not workspace.is_dir():
        parser.error("--workspace must point to a directory.")
    client = args.client or ("generic" if args.config or args.config_key else select_client())
    if client != "generic" and (args.config or args.config_key):
        parser.error("--config and --config-key apply to the generic client.")
    portable_stdout = client == "generic" and args.config is None
    env = source / ".venv"
    executable = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not executable.is_file():
        venv.EnvBuilder(with_pip=True).create(env)
    subprocess.run([str(executable), "-m", "pip", "install", str(source) + "[render]"], check=True,
                   stdout=sys.stderr if portable_stdout else None)
    entry = server_entry(executable, workspace)
    path = configure(client, workspace, entry, args.config, args.config_key or "mcpServers")
    if path is not None:
        print(f"Registered doctool in {path}")
    feedback = sys.stderr if portable_stdout else sys.stdout
    print(f'CLI: "{executable}" -m doctool.cli', file=feedback)
    if client != "none":
        print("Call end_server after use. Start doctool in your client when you need it again.", file=feedback)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"doctool setup failed: {exc}")
