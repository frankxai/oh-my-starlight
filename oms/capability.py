"""Capability switchboard for OpenCode MCP servers.

The harness migrated its config to `mcp.servers.<name>` and gave every server a
`codemode` flag. That flag is the whole answer to "keep it available without
paying for it": under codemode a server's tools are reachable through `search`
but its schemas are NOT resident in the prompt. A 3053-tool server therefore
costs roughly one line, not 3053 schemas.

So nothing needs to be deleted to stay lean. Three independent switches:

  codemode=true   configured and reachable, near-zero resident cost  (the default)
  disabled=true   not loaded at all                                   (the parking brake)
  agents.*.mcps   which servers a given agent may see                 (the scope)

Usage:
  python oms/capability.py list                # every server, its switches
  python oms/capability.py on <name> [<name>]  # clear disabled
  python oms/capability.py off <name> [<name>] # set disabled
  python oms/capability.py audit               # find avoidable resident cost

Every write takes a backup and is skipped with --dry-run.
"""
import json
import pathlib
import shutil
import sys

CFG = pathlib.Path.home() / ".config" / "opencode" / "opencode.json"


def load():
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    mcp = cfg.get("mcp") or {}
    # tolerate both the current nested layout and a flat one
    servers = mcp.get("servers")
    if isinstance(servers, dict) and all(isinstance(v, dict) for v in servers.values()):
        return cfg, servers
    flat = {k: v for k, v in mcp.items() if isinstance(v, dict)}
    return cfg, flat


def save(cfg):
    shutil.copy2(CFG, CFG.with_suffix(".json.bak-capability"))
    CFG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def cmd_list(servers):
    print(f"{'server':26} {'state':10} {'codemode':10}")
    print("-" * 50)
    for name in sorted(servers):
        v = servers[name]
        state = "disabled" if v.get("disabled") is True else "live"
        cm = v.get("codemode")
        cm = "on" if cm is True else ("off" if cm is False else "UNSET")
        print(f"{name:26} {state:10} {cm:10}")
    live = sum(1 for v in servers.values() if v.get("disabled") is not True)
    print(f"\n{len(servers)} servers, {live} live")


def cmd_audit(servers):
    """Only two things are worth flagging here."""
    resident, parked = [], []
    for name, v in servers.items():
        if v.get("disabled") is True:
            parked.append(name)
            continue
        if v.get("codemode") is not True:
            resident.append(name)
    rc = 0
    if resident:
        rc = 1
        print("[FAIL] live without codemode (schemas resident in every prompt):")
        for n in sorted(resident):
            print("        -", n)
        print("       fix: python oms/capability.py codemode", *sorted(resident))
    else:
        print("[PASS] every live server runs under codemode")
    if parked:
        print(f"[INFO] parked ({len(parked)}): {', '.join(sorted(parked))}")
        print("       parked is not a problem; it is the brake. Turn on when needed.")
    return rc


def cmd_toggle(servers, names, disabled, dry):
    changed = []
    for n in names:
        if n not in servers:
            print(f"  no such server: {n}")
            continue
        cur = servers[n].get("disabled") is True
        if cur == disabled:
            print(f"  {n}: already {'off' if disabled else 'on'}")
            continue
        if not dry:
            servers[n]["disabled"] = disabled
        changed.append(f"{n}: {'off' if disabled else 'on'}")
    for c in changed:
        print("  ", c)
    return changed


def cmd_codemode(servers, names, dry):
    changed = []
    for n in names:
        if n not in servers:
            print(f"  no such server: {n}")
            continue
        if servers[n].get("codemode") is True:
            print(f"  {n}: codemode already on")
            continue
        if not dry:
            servers[n]["codemode"] = True
        changed.append(f"{n}: codemode on")
    for c in changed:
        print("  ", c)
    return changed


def main(argv):
    if not argv:
        print(__doc__)
        return 0
    dry = "--dry-run" in argv
    argv = [a for a in argv if a != "--dry-run"]
    if not CFG.exists():
        print("no opencode.json on this machine")
        return 1
    cfg, servers = load()
    verb, rest = argv[0], argv[1:]

    if verb == "list":
        cmd_list(servers)
        return 0
    if verb == "audit":
        return cmd_audit(servers)
    if verb in ("on", "off"):
        if not rest:
            print(f"usage: capability.py {verb} <name> [name...]")
            return 2
        changed = cmd_toggle(servers, rest, disabled=(verb == "off"), dry=dry)
    elif verb == "codemode":
        if not rest:
            print("usage: capability.py codemode <name> [name...]")
            return 2
        changed = cmd_codemode(servers, rest, dry=dry)
    else:
        print(__doc__)
        return 2

    if not changed:
        print("nothing to change")
        return 0
    if dry:
        print(f"\n{len(changed)} change(s) pending. Re-run without --dry-run to apply.")
        return 0
    save(cfg)
    print(f"\nwrote {CFG}\nrestart the harness for servers to load or unload")
    return 0


if __name__ == "__main__":
    sys.exit(main([a for a in sys.argv[1:] if a]))
