"""Audit OmO slim presets against what actually resolves on this machine.

Checks, for every preset:
  - model ref resolves to an enabled provider/model in opencode.json
  - every skill name exists in ~/.config/opencode/skills or skills-library
  - flags skills: ["*"] as a context-budget defect
Exit 0 = all presets clean, 1 = defects found.
"""
import json
import pathlib
import sys

HOME = pathlib.Path.home()
CFG = HOME / ".config" / "opencode" / "opencode.json"
SLIM = HOME / ".config" / "opencode" / "oh-my-opencode-slim.json"

# A skill can live in five places. Hardcoding two of them produced a false
# "not found" for every skill a plugin ships (codemap, clonedeps, tdd-workflow),
# which would have sent us rewriting presets around names that work fine.
SKILL_DIRS = [
    HOME / ".config" / "opencode" / "skills",
    HOME / ".config" / "opencode" / "skills-library",
    HOME / ".agents" / "skills",
    # Projected from the Claude estate via multi-agent-skill-surface-ops; the
    # live Turn-0 catalog contains these, so a preset may reference them.
    HOME / ".claude" / "skills",
]
NPM_CACHE = HOME / ".cache" / "opencode" / "npm"
# npm cache nests as <pkg>/<version>/node_modules/<name>/..., so the version
# segment is required. Both are tried so a flat layout still resolves.
for pattern in (
    "*/*/node_modules/*/src/skills",
    "*/*/node_modules/*/skills",
    "*/node_modules/*/src/skills",
    "*/node_modules/*/skills",
):
    SKILL_DIRS.extend(p for p in NPM_CACHE.glob(pattern) if p.is_dir())

cfg = json.loads(CFG.read_text(encoding="utf-8"))
slim = json.loads(SLIM.read_text(encoding="utf-8"))

# --- build the set of enabled model refs -------------------------------
enabled: set[str] = set()
providers = cfg.get("providers", {})
for prov, pv in providers.items():
    for mid, mv in (pv.get("models") or {}).items():
        if isinstance(mv, dict) and mv.get("disabled") is True:
            continue
        enabled.add(f"{prov}/{mid}")
# built-in providers (no providers block) are assumed available by name
BUILTIN = {"opencode", "opencode-go", "anthropic", "openai", "google", "vercel"}

# --- build the set of known skill names --------------------------------
# A skill is any directory holding a SKILL.md, at any depth. Indexing only the
# top level of each root missed every skill nested inside a pack
# (~/.claude/skills/ecc-upstream/tdd-workflow) and produced false negatives.
skills: set[str] = set()
for d in SKILL_DIRS:
    if not d.is_dir():
        continue
    for md in d.rglob("SKILL.md"):
        skills.add(md.parent.name)

def model_ok(ref: str) -> bool:
    if not ref:
        return False
    if ref in enabled:
        return True
    prov = ref.split("/", 1)[0]
    # a builtin provider is acceptable only if it is not explicitly disabled
    if prov in BUILTIN and prov in providers:
        return ref in enabled
    if prov in BUILTIN and prov not in providers:
        return prov not in cfg.get("disabled_providers", [])
    return False

def skill_ok(name: str) -> bool:
    if name == "*":
        return True
    if name in skills:
        return True
    # tolerate the "*"-suffixed alias forms some packs use
    return any(s.startswith(name + "-") for s in skills)

defect_count = 0
print("enabled model refs:", len(enabled), "| known skills:", len(skills))
print()

for pname, preset in slim.get("presets", {}).items():
    problems = []
    for agent, av in preset.items():
        ref = av.get("model")
        if ref and not model_ok(ref):
            problems.append(f"{agent}: model '{ref}' does not resolve")
        sk = av.get("skills")
        if sk == ["*"]:
            problems.append(f"{agent}: skills ['*'] loads the whole catalog (context budget)")
        elif isinstance(sk, list):
            for s in sk:
                if not skill_ok(s):
                    problems.append(f"{agent}: skill '{s}' not found")
    mark = "OK  " if not problems else "FAIL"
    if problems:
        defect_count += len(problems)
    print(f"[{mark}] {pname}")
    for p in problems:
        print("        -", p)

# top-level override agents are live regardless of preset
print()
for agent, av in (slim.get("agents") or {}).items():
    problems = []
    ref = av.get("model")
    if ref and not model_ok(ref):
        problems.append(f"model '{ref}' does not resolve")
    sk = av.get("skills")
    if sk == ["*"]:
        problems.append("skills ['*']")
    elif isinstance(sk, list):
        for s in sk:
            if not skill_ok(s):
                problems.append(f"skill '{s}' not found")
    if problems:
        defect_count += len(problems)
        print(f"[FAIL] agent override: {agent}")
        for p in problems:
            print("        -", p)
    else:
        print(f"[OK  ] agent override: {agent}")

print()
print("DEFECTS:", defect_count)
sys.exit(0 if defect_count == 0 else 1)
