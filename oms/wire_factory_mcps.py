"""Wire the factory MCPs into opencode.json, idempotently and token-aware.

Adds only what a named factory actually needs. Every entry is marked so a later
audit can tell a factory MCP from an experiment. Nothing is enabled that has no
way to authenticate on this machine.

Usage: python oms/wire_factory_mcps.py [--write]
"""
import json
import pathlib
import sys

HOME = pathlib.Path.home()
CFG = HOME / ".config" / "opencode" / "opencode.json"

# key -> (spec, reason)
WANT = {
    # Webdesign factory: prompt -> component -> code, no design file needed.
    "v0": (
        {
            "type": "remote",
            "url": "https://v0.app/api/mcp",
            "oauth": False,
            "headers": {"Authorization": "Bearer {env:V0_API_KEY}"},
        },
        "Vercel v0 UI prototyping",
    ),
    # Webdesign factory: design-source -> code handoff. No token on this
    # machine, so it stays disabled until Frank signs in once.
    "figma": (
        {
            "type": "remote",
            "url": "https://mcp.figma.com/mcp",
            "disabled": True,
            "_note": "Needs FIGMA_TOKEN or a one-time OAuth sign-in. "
                     "Set the token, then flip disabled to false.",
        },
        "Figma design handoff",
    ),
}

# entries that exist but are turned off
ENABLE = {
    "cloudflare": "real CF account ops (bindings, builds, observability); "
                  "CLOUDFLARE_API_TOKEN is present",
}

# browseros-neo is deliberately NOT managed here. It lives under the valid
# `mcp.servers` grouping and loads from there with 25 tools (verified by a live
# `tabs action="list"`). Moving it to top level is not a fix; it is how the
# harness stores it. Touching it from this script caused a wrong "mangling"
# diagnosis once already.


def main(write: bool) -> int:
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    mcp = cfg.setdefault("mcp", {})
    changes = []

    for name, (spec, why) in WANT.items():
        if name in mcp:
            changes.append(f"skip  {name}: already configured ({why})")
            continue
        mcp[name] = spec
        state = "disabled" if spec.get("disabled") else "enabled"
        changes.append(f"add   {name}: {state} ({why})")

    for name, why in ENABLE.items():
        if name not in mcp:
            changes.append(f"warn  {name}: not present, cannot enable ({why})")
            continue
        if mcp[name].get("disabled") is True:
            mcp[name]["disabled"] = False
            changes.append(f"on    {name}: disabled -> enabled ({why})")
        else:
            changes.append(f"skip  {name}: already enabled ({why})")

    for c in changes:
        print("  ", c)

    touched = [c for c in changes if not c.strip().startswith("skip")]
    if not touched:
        print("nothing to change")
        return 0

    if not write:
        print(f"\n{len(touched)} change(s) pending. Re-run with --write.")
        return 0

    backup = CFG.with_name(CFG.name + ".bak-factory-mcp")
    backup.write_text(CFG.read_text(encoding="utf-8"), encoding="utf-8")
    CFG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    print(f"\nwrote {CFG}\nbackup {backup}")
    print("\nMCP changes take effect on the next harness start, not this session.")
    return 0


if __name__ == "__main__":
    sys.exit(main("--write" in sys.argv))
