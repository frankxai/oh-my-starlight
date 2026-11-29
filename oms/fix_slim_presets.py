"""Fix the OmO slim presets: kill skills ["*"], repair invalid skill names.

Wrapper skills ["*"] put all 827 skill descriptions into the orchestrator window
on every turn. Each preset gets a small explicit orchestrator set (routing and
judgement only) while specialists keep 1-3 focused skills.

Any skill name that does not resolve is dropped and reported, never silently
kept, so the config cannot drift back into referencing fiction.

Usage: python oms/fix_slim_presets.py [--write]
"""
import json
import pathlib
import sys

HOME = pathlib.Path.home()
CFG = HOME / ".config" / "opencode" / "opencode.json"
SLIM = HOME / ".config" / "opencode" / "oh-my-opencode-slim.json"

SKILL_DIRS = [
    HOME / ".config" / "opencode" / "skills",
    HOME / ".config" / "opencode" / "skills-library",
    HOME / ".agents" / "skills",
    HOME / ".claude" / "skills",
]
NPM_CACHE = HOME / ".cache" / "opencode" / "npm"
for pattern in ("*/*/node_modules/*/src/skills", "*/*/node_modules/*/skills",
                "*/node_modules/*/src/skills", "*/node_modules/*/skills"):
    SKILL_DIRS.extend(p for p in NPM_CACHE.glob(pattern) if p.is_dir())

known: set[str] = set()
for d in SKILL_DIRS:
    if d.is_dir():
        for md in d.rglob("SKILL.md"):
            known.add(md.parent.name)

# Orchestrator: decide, route, decompose, verify. Never implement.
ORCH = [
    "skill-router",
    "writing-plans",
    "dispatching-parallel-agents",
    "verification-planning",
    "pstack-principles",
    "todo-discipline",
]

# Repairs for names that never resolved.
RENAME = {
    "ui-ux-pro-max": "ui-ux-design-expert",
    "tdd-workflow": "test-driven-development",
}

dropped: list[str] = []


def clean(names: list[str]) -> list[str]:
    out = []
    for n in names:
        n = RENAME.get(n, n)
        if n in known:
            out.append(n)
        else:
            dropped.append(n)
    return out


def main(write: bool) -> int:
    slim = json.loads(SLIM.read_text(encoding="utf-8"))
    orch = clean(ORCH)
    changed = []

    for pname, preset in slim.get("presets", {}).items():
        for agent, av in preset.items():
            sk = av.get("skills")
            if sk == ["*"]:
                av["skills"] = orch
                changed.append(f"{pname}/{agent}: ['*'] -> {len(orch)} skills")
            elif isinstance(sk, list):
                new = clean(sk)
                if new != sk:
                    av["skills"] = new
                    changed.append(f"{pname}/{agent}: repaired {sk} -> {new}")

    for agent, av in (slim.get("agents") or {}).items():
        sk = av.get("skills")
        if isinstance(sk, list) and sk:
            new = clean(sk)
            if new != sk:
                av["skills"] = new
                changed.append(f"agent {agent}: repaired {sk} -> {new}")

    for line in changed:
        print("  ", line)
    if dropped:
        print("DROPPED unresolved skill names:", sorted(set(dropped)))

    if not changed:
        print("nothing to change")
        return 0

    if not write:
        print(f"\n{len(changed)} change(s) pending. Re-run with --write.")
        return 0

    backup = SLIM.with_name(SLIM.name + ".bak-skillfix")
    backup.write_text(SLIM.read_text(encoding="utf-8"), encoding="utf-8")
    SLIM.write_text(json.dumps(slim, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    print(f"\nwrote {SLIM}\nbackup {backup}")
    return 0


if __name__ == "__main__":
    sys.exit(main("--write" in sys.argv))
