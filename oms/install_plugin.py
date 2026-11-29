"""Install the receipts plugin to a stable location and point OpenCode at it.

Why this exists. opencode.json pointed at
`repos/oh-my-starlight/oms/opencode-plugin`, a branch-specific checkout. The fix
lived on an unmerged branch, so the running copy still had the broken path
resolver and wrote no receipts at all - discovered 2026-11-29 after a restart
that produced an empty ledger.

A plugin path must not depend on which branch a checkout happens to be on. This
copies the plugin from wherever the repo lives into `~/.starlight/oms-receipts-plugin`
and rewrites the plugins entry, so the install is stable and reproducible rather
than a manual copy.

The repo remains the source of truth. Re-run after changing the plugin.

Usage:
    python oms/install_plugin.py --from <repo-root>            # dry run
    python oms/install_plugin.py --from <repo-root> --write    # install
"""
import json
import pathlib
import shutil
import sys

CFG = pathlib.Path.home() / ".config" / "opencode" / "opencode.json"
INSTALL = pathlib.Path.home() / ".starlight" / "oms-receipts-plugin"
MARKER = ".installed-from"


def main(argv) -> int:
    src_root = None
    for i, a in enumerate(argv):
        if a == "--from" and i + 1 < len(argv):
            src_root = pathlib.Path(argv[i + 1])
    write = "--write" in argv

    if not src_root:
        print(__doc__)
        return 2
    src = src_root / "oms" / "opencode-plugin"
    if not (src / "index.ts").exists():
        print(f"no plugin at {src}")
        return 1

    body = (src / "index.ts").read_text(encoding="utf-8")
    code = "\n".join(ln for ln in body.splitlines()
                     if not ln.strip().startswith("//") and not ln.strip().startswith("*"))
    fixed = "dirname(" in code
    # Check executable code, not comments: the header deliberately names the old
    # events it replaced, and a substring test over the whole file matched that.
    events_ok = 'type === "message.updated"' in code and "session.step.ended" not in code
    print(f"source        : {src}")
    print(f"install to    : {INSTALL}")
    print(f"has dirname   : {fixed}")
    print(f"real events   : {events_ok}")
    if not fixed:
        print("  WARNING: this copy still uses the broken path expression")
    if not events_ok:
        print("  WARNING: this copy still listens for session.step.*, which never fires")

    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    plugins = cfg.get("plugins") or []
    target = INSTALL.as_posix()
    old = [p for p in plugins if "oh-my-starlight" in p and "opencode-plugin" in p]
    print(f"current cfg : {old or 'not referenced'}")
    print(f"new cfg     : {target}")

    if not write:
        print("\ndry run. Re-run with --write.")
        return 0

    INSTALL.mkdir(parents=True, exist_ok=True)
    # Copy every file in the plugin dir, not just index.ts: index.ts imports
    # ./receipt_row.mjs, and installing only the entry point left that import
    # dangling - the plugin would fail to load and write nothing.
    copied = []
    for f in sorted(src.iterdir()):
        if f.is_file():
            shutil.copy2(f, INSTALL / f.name)
            copied.append(f.name)
    (INSTALL / MARKER).write_text(str(src_root), encoding="utf-8")
    print(f"copied: {copied}")

    # Idempotent: drop any prior repo-path reference, and never append the
    # install path twice. A duplicate entry loads the plugin twice.
    new_plugins, seen_target = [], False
    for p in plugins:
        if "oh-my-starlight" in p and "opencode-plugin" in p:
            continue
        if p == target:
            if seen_target:
                continue
            seen_target = True
        new_plugins.append(p)
    if not seen_target:
        new_plugins.append(target)
    cfg["plugins"] = new_plugins
    shutil.copy2(CFG, CFG.with_suffix(".json.bak-plugin"))
    CFG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"\ninstalled to {INSTALL}")
    print(f"updated   {CFG}")
    print("restart the harness; receipts appear in ~/.starlight/receipts/opencode.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
