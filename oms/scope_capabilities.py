"""Scope MCP servers per agent, so a role sees only what its job needs.

The `mcps` array is valid on `agents.<name>` and on `presets.<preset>.agents.<name>`
(verified against oh-my-opencode-slim.schema.json). An agent with `mcps` set can
only reach the named servers, even though every server stays configured and
reachable through codemode.

Deliberate omission: the orchestrator is NOT scoped. The orchestrator is the
main session; scoping it would strip tools from the primary agent. It inherits
everything, which is correct.

Every name is checked against mcp.servers before writing, so a rename cannot
leave a role silently blind.

Usage: python oms/scope_capabilities.py [--write]
"""
import json
import pathlib
import shutil
import sys

SLIM = pathlib.Path.home() / ".config" / "opencode" / "oh-my-opencode-slim.json"
CFG = pathlib.Path.home() / ".config" / "opencode" / "opencode.json"

# read-only: docs, estate registries. No mutation, no secrets.
# gh_grep is deliberately absent: it is not a configured server in
# opencode.json, and the CLI-first rule says use `gh` for code search anyway.
READ = ["context7", "starlight-fleet-v4"]
READ_PLANE = ["context7", "starlight-fleet-v4", "starlight-tool-plane"]
DESIGN = ["refero", "context7", "figma", "browseros-neo", "v0"]
BUILD = ["context7", "cloudflare-docs", "cloudflare-agents"]

# Top-level agent overrides: standalone roles live under every preset.
AGENT_SCOPE = {
    "verifier": READ_PLANE,        # an adversarial checker must not mutate
    "scout": READ_PLANE,           # mechanical scans only
    "design-critic": ["refero", "context7"],
    "copy": [],                    # writes strings, needs no server
    "content-editor": [],
    "prd": [],
    "slicer": [],
}

# The five preset roles. The orchestrator is intentionally absent.
ROLE_SCOPE = {
    "oracle": READ,
    "explorer": READ_PLANE,
    "designer": DESIGN,
    "fixer": BUILD,
}


def servers():
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    mcp = cfg.get("mcp") or {}
    s = mcp.get("servers")
    if isinstance(s, dict) and s and all(isinstance(v, dict) for v in s.values()):
        return set(s)
    return {k for k, v in mcp.items() if isinstance(v, dict)}


def apply_block(agents_block, scope, known, where, changes, dropped):
    """agents_block maps agent name -> that agent's config object.
    scope maps agent name -> the server names it may use."""
    for agent, wanted in scope.items():
        entry = agents_block.get(agent)
        if not isinstance(entry, dict):
            dropped.append(f"{where}/{agent}: agent not present in config")
            continue
        ok = []
        for name in wanted:
            if name in known:
                ok.append(name)
            else:
                dropped.append(f"{where}/{agent}: '{name}' is not a configured server")
        current = entry.get("mcps")
        if current == ok:
            continue
        entry["mcps"] = ok
        changes.append(f"{where}/{agent}: "
                       f"{(str(current) if current is not None else 'inherit-all')} -> {ok}")


def main(write):
    known = servers()
    slim = json.loads(SLIM.read_text(encoding="utf-8"))
    changes, dropped = [], []

    agents = slim.get("agents") or {}
    apply_block(agents, AGENT_SCOPE, known, "agents", changes, dropped)

    # Preset roles get ROLE_SCOPE. The orchestrator is deliberately absent:
    # it is the main session, and scoping it would strip the primary agent.
    for pname, preset in (slim.get("presets") or {}).items():
        if not isinstance(preset, dict):
            continue
        agent_map = preset.get("agents") if isinstance(preset.get("agents"), dict) else preset
        apply_block(agent_map, ROLE_SCOPE, known, pname, changes, dropped)

    for d in sorted(set(dropped)):
        print("  DROP", d)
    print(f"\n{len(changes)} scope change(s)")
    for c in changes[:12]:
        print("  ", c)
    if len(changes) > 12:
        print(f"   ... and {len(changes) - 12} more")

    if not changes:
        print("nothing to change")
        return 0
    if not write:
        print("\ndry run. Re-run with --write to apply.")
        return 0

    shutil.copy2(SLIM, SLIM.with_suffix(".json.bak-scope"))
    SLIM.write_text(json.dumps(slim, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nwrote {SLIM}")
    print("restart the harness for scopes to take effect")
    return 0


if __name__ == "__main__":
    sys.exit(main("--write" in sys.argv))
