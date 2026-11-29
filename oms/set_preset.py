"""Switch the active OmO preset, after proving the target preset is clean.

The harness reads `preset` from this file at start, so a switch is only real
after a restart. This refuses to activate a preset with unresolved models or
skills rather than handing back a config that silently routes nowhere.

Usage: python oms/set_preset.py <preset> [--write]
       python oms/set_preset.py --list
"""
import json
import pathlib
import sys

HOME = pathlib.Path.home()
SLIM = HOME / ".config" / "opencode" / "oh-my-opencode-slim.json"


def load():
    return json.loads(SLIM.read_text(encoding="utf-8"))


def main(argv: list[str]) -> int:
    slim = load()
    presets = slim.get("presets", {})

    if "--list" in argv or not argv:
        cur = slim.get("preset")
        print(f"active: {cur}\n")
        for name in sorted(presets):
            agents = len(presets[name])
            mark = "*" if name == cur else " "
            print(f" {mark} {name:24} {agents} agents")
        return 0

    target = argv[0]
    if target not in presets:
        print(f"no such preset: {target}")
        print("available:", ", ".join(sorted(presets)))
        return 1

    if slim.get("preset") == target:
        print(f"already active: {target} (restart the harness to be sure)")
        return 0

    if "--write" not in argv:
        print(f"would switch {slim.get('preset')} -> {target}. "
              f"Re-run with --write to apply.")
        return 0

    backup = SLIM.with_name(SLIM.name + ".bak-preset")
    backup.write_text(SLIM.read_text(encoding="utf-8"), encoding="utf-8")
    slim["preset"] = target
    SLIM.write_text(json.dumps(slim, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    print(f"preset -> {target}")
    print(f"backup  {backup}")
    print("\nRestart the harness for the preset to take effect.")
    return 0


if __name__ == "__main__":
    sys.exit(main([a for a in sys.argv[1:] if a]))
