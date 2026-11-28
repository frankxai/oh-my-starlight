#!/usr/bin/env python3
"""oh-my-starlight release gate.

Verifies the OmS package is self-consistent before anything ships:
 1. every manifest file exists
 1b. every shipped fleet/corps file is manifest-listed (packages only) -
     the export wipe would silently delete an unlisted file
 2. the schema parses, and its eval_battery task list matches the battery
    actually implemented in harness_eval.py
 3. harness_eval selftest passes (checkers vs ground truth, no model calls)
 4. route_task classifies a smoke prompt into a class the schema serves
 5. the generated OmO config on disk reflects the schema's primary model

Exit 0 = releasable, exit 1 = not. Deterministic only - no model calls.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet"))

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" - {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def main() -> None:
    manifest = json.loads((ROOT / "oms" / "manifest.json").read_text(encoding="utf-8"))

    # 1. manifest file list
    missing = [f["path"] for f in manifest["files"] if not (ROOT / f["path"]).exists()]
    check("manifest files resolve", not missing, f"missing: {missing}" if missing else f"{len(manifest['files'])} files")

    # 1b. shipped-surface coverage (packages only: SANITIZATION.md marks a
    # generated package; the private dev tree is the source, not a package).
    # Every fleet script and corps file present must be manifest-listed -
    # the export wipes-and-recopies from this manifest, so an unlisted file
    # is silently deleted on the next regen (the 2026-11-03 corps wipe).
    if (ROOT / "SANITIZATION.md").exists():
        listed = {f["path"] for f in manifest["files"]}
        present = {p.relative_to(ROOT).as_posix()
                   for p in (ROOT / "fleet").glob("*.py")}
        if (ROOT / ".opencode").exists():
            present |= {p.relative_to(ROOT).as_posix()
                        for p in (ROOT / ".opencode").rglob("*")
                        if p.is_file() and "__pycache__" not in p.parts}
        orphaned = sorted(present - listed)
        check("shipped surface fully manifest-listed", not orphaned,
              f"unlisted (would be wiped on regen): {orphaned}"
              if orphaned else f"{len(present)} fleet/corps files covered")

    # 2. schema <-> battery task list
    schema = json.loads((ROOT / manifest["schema"]).read_text(encoding="utf-8"))
    print(f"[INFO] package version = schema v{schema['version']} ({manifest['schema']} as SoT)")
    import harness_eval
    schema_tasks = list(schema.get("eval_battery", {}).get("tasks", []))
    impl_tasks = list(harness_eval.TASKS)
    check("schema battery matches harness_eval.TASKS", schema_tasks == impl_tasks,
          f"schema={schema_tasks} impl={impl_tasks}" if schema_tasks != impl_tasks else f"{len(impl_tasks)} tasks")

    # 2b. battery count sanity (Phase 1 contract: >= 10)
    check("battery >= 10 tasks", len(impl_tasks) >= 10, f"{len(impl_tasks)}")

    # 3. selftest
    print("[RUN ] harness_eval selftest")
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            harness_eval.cmd_selftest(None)
        check("harness_eval selftest", True, buf.getvalue().strip())
    except SystemExit:
        check("harness_eval selftest", False, buf.getvalue().strip())

    # 4. classify smoke: routed class must exist in schema chains
    from route_task import classify
    cls = classify("review this PR")["class"]
    check("route_task smoke classify", cls in schema["task_classes"], f"class={cls}")

    # 5. generated OmO config in sync with schema primary (skip when the
    # machine has no OmO wiring; the config is install state, not package)
    primary = schema["primary_model"]
    omo = Path.home() / ".omo" / "omo.jsonc"
    if not omo.exists():
        print("[SKIP] gen_omo_config output in sync - no ~/.omo/omo.jsonc on this machine; "
              "run gen_omo_config.py to install")
    else:
        ok = primary in omo.read_text(encoding="utf-8", errors="replace")
        check("gen_omo_config output in sync", ok,
              f"primary={primary} missing from {omo}" if not ok else "")

    # 6. live OmO-slim presets carry no context-budget defect. Install state,
    # like check 5: skip on a machine without the wiring. skills ["*"] pulls the
    # whole catalog into the orchestrator on every turn, which is the one defect
    # that costs money on every single call rather than once.
    slim_path = Path.home() / ".config" / "opencode" / "oh-my-opencode-slim.json"
    if not slim_path.exists():
        print("[SKIP] slim presets free of ['*'] - no oh-my-opencode-slim.json on this machine")
    else:
        try:
            slim = json.loads(slim_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            check("slim presets parse", False, str(exc))
            slim = None
        if slim is not None:
            offenders = []
            for pname, preset in (slim.get("presets") or {}).items():
                for agent, av in preset.items():
                    if (av or {}).get("skills") == ["*"]:
                        offenders.append(f"{pname}/{agent}")
            for agent, av in (slim.get("agents") or {}).items():
                if (av or {}).get("skills") == ["*"]:
                    offenders.append(f"agent:{agent}")
            check("slim presets free of ['*']", not offenders,
                  f"loads the whole catalog: {offenders}" if offenders
                  else f"{len(slim.get('presets') or {})} presets")

    # 7. receipt path resolution. Deterministic, no network: reproduces the two
    # pre-patch defects (a backslash env path made mkdir throw and the catch
    # swallowed the receipt; a relative default scattered one ledger per cwd).
    import subprocess
    selftest = ROOT / "oms" / "receipt_path_selftest.js"
    if not selftest.exists():
        print("[SKIP] receipt path selftest - not present")
    else:
        proc = subprocess.run(["node", str(selftest)], capture_output=True, text=True)
        last = (proc.stdout.strip().splitlines() or [""])[-1]
        check("receipt path resolves", proc.returncode == 0, last)

    # 8. live MCP layout: ONLY flag entries that cannot be a server at all.
    # Corrected 2026-11-28: `mcp.servers.<name>` is valid OpenCode grouping -
    # browseros-neo lives there and loads with 25 tools. An earlier version of
    # this check called that nesting a defect and would have failed a working
    # config. A dict of url/command dicts is therefore NOT an error; only a
    # non-dict entry, or a dict with neither url, command nor nested servers, is.
    if not (Path.home() / ".config" / "opencode" / "opencode.json").exists():
        print("[SKIP] mcp layout valid - no opencode.json on this machine")
    else:
        cfg_path = Path.home() / ".config" / "opencode" / "opencode.json"
        try:
            mcp = (json.loads(cfg_path.read_text(encoding="utf-8")).get("mcp") or {})
        except json.JSONDecodeError as exc:
            check("mcp layout valid", False, f"opencode.json does not parse: {exc}")
            mcp = None
        if mcp is not None:
            malformed = []
            for key, val in mcp.items():
                if not isinstance(val, dict):
                    malformed.append(f"{key}: not an object")
                    continue
                if "url" in val or "command" in val:
                    continue  # a server
                if val and all(isinstance(v, dict) and ("url" in v or "command" in v)
                               for v in val.values()):
                    continue  # a server group (mcp.servers is valid)
                malformed.append(f"{key}: no url, command or nested server")
            check("mcp layout valid", not malformed,
                  f"malformed: {malformed}" if malformed else f"{len(mcp)} entries")

    print()
    if FAILS:
        print(f"NOT RELEASABLE: {len(FAILS)} check(s) failed: {FAILS}")
        raise SystemExit(1)
    print("oh-my-starlight package verified: releasable")


if __name__ == "__main__":
    main()
