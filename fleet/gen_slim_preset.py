"""Generate the canonical `oms-routed` preset from routing.schema.json.

This is the missing link in the OmS flywheel. Until now the schema was the
declared source of truth and the harness read a different file that nothing
regenerated, so a routing decision could never reach runtime.

It does NOT rewrite your hand-tuned presets. Those encode deliberate cost tiers
(tokenpass, frontier, lab) that a single schema mapping would flatten. Instead it
maintains exactly one preset, `oms-routed`, derived from the schema, and
`--check` fails when that preset drifts. Edit the schema, run this, and the
canonical preset follows.

Role -> task class:
    orchestrator -> primary_model
    oracle       -> hard-reasoning
    explorer     -> scout
    designer     -> design
    fixer        -> code

Usage:
    python fleet/gen_slim_preset.py            # dry run, shows the diff
    python fleet/gen_slim_preset.py --write    # apply
    python fleet/gen_slim_preset.py --check    # exit 1 if out of sync
"""
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "fleet" / "routing.schema.json"
SLIM = pathlib.Path.home() / ".config" / "opencode" / "oh-my-opencode-slim.json"
PRESET = "oms-routed"

ROLE_CLASS = {
    "orchestrator": "__primary__",
    "oracle": "hard-reasoning",
    "explorer": "scout",
    "designer": "design",
    "fixer": "code",
}


def desired(schema: dict) -> dict:
    classes = schema.get("task_classes") or {}
    out = {}
    for role, cls in ROLE_CLASS.items():
        if cls == "__primary__":
            out[role] = {"model": schema.get("primary_model")}
            continue
        spec = classes.get(cls)
        if not isinstance(spec, dict):
            raise SystemExit(f"schema has no task class '{cls}' for role '{role}'")
        entry = {"model": spec.get("primary")}
        if spec.get("variant"):
            entry["variant"] = spec["variant"]
        out[role] = entry
    return out


def build(existing: dict, want: dict) -> dict:
    """Keep anything a human set that this generator does not own."""
    preset = dict(existing or {})
    for role, spec in want.items():
        cur = dict(preset.get(role) or {})
        cur["model"] = spec["model"]
        if "variant" in spec:
            cur["variant"] = spec["variant"]
        elif "variant" in cur and cur["variant"] is None:
            cur.pop("variant")
        preset[role] = cur
    return preset


def main(argv) -> int:
    check = "--check" in argv
    write = "--write" in argv
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))

    if not SLIM.exists():
        print(f"[SKIP] no slim config at {SLIM}")
        return 0

    slim = json.loads(SLIM.read_text(encoding="utf-8"))
    presets = slim.setdefault("presets", {})
    want = desired(schema)
    current = presets.get(PRESET) or {}
    merged = build(current, want)

    drift = []
    for role, spec in want.items():
        cur = current.get(role) or {}
        if cur.get("model") != spec["model"]:
            drift.append(f"{role}: model {cur.get('model')!r} -> {spec['model']!r}")
        if "variant" in spec and cur.get("variant") != spec["variant"]:
            drift.append(f"{role}: variant {cur.get('variant')!r} -> {spec['variant']!r}")

    if check:
        if not current:
            print(f"[FAIL] {PRESET} missing; run gen_slim_preset.py --write")
            return 1
        if drift:
            print(f"[FAIL] {PRESET} out of sync with the schema:")
            for d in drift:
                print("       ", d)
            print("       fix: python fleet/gen_slim_preset.py --write")
            return 1
        print(f"[PASS] {PRESET} matches the schema ({len(want)} roles)")
        return 0

    if not drift and current:
        print(f"{PRESET} already in sync ({len(want)} roles)")
        return 0

    print(f"{PRESET}: {len(drift) or len(want)} role change(s)")
    for d in drift:
        print("  ", d)
    if not write:
        print("\ndry run. Re-run with --write, then restart the harness.")
        return 0

    presets[PRESET] = merged
    shutil.copy2(SLIM, SLIM.with_suffix(".json.bak-schema"))
    SLIM.write_text(json.dumps(slim, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    print(f"\nwrote {SLIM}")
    print(f"activate with: python oms/set_preset.py {PRESET} --write, then restart")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
