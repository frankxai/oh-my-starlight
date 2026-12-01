#!/usr/bin/env python3
"""Slim-preset audit: the gate /factory and /factory-switch already call.

Checks the live OpenCode config, not the repo:
  1. opencode.json and oh-my-opencode-slim.json parse, and the active preset exists.
  2. Every seat in every preset names a model that the provider actually enables
     (unknown provider, unknown model id, or disabled: true are all defects).
  3. Every agent in the `agents` block does the same.
  4. Every skill name referenced by a preset or agent is mounted on disk, and no
     seat carries the ['*'] wildcard, which blows up turn-0 context.
  5. An agent cannot be both enabled in `agents` and listed in `disabled_agents`.

Deterministic only: no model calls, no network.
Exit 0 = DEFECTS: 0, exit 1 = defects found, exit 2 = config unreadable.

    python oms/audit_slim_presets.py
"""
import json
import os
import sys

HOME = os.path.expanduser("~")
OC = os.path.join(HOME, ".config", "opencode", "opencode.json")
SLIM = os.path.join(HOME, ".config", "opencode", "oh-my-opencode-slim.json")
SKILLS = os.path.join(HOME, ".config", "opencode", "skills")
SEATS = ("orchestrator", "oracle", "explorer", "designer", "fixer")


def load(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def enabled_models(oc):
    """provider -> set of enabled model ids (a bare provider with no models map is unknown)."""
    out = {}
    for name, cfg in (oc.get("providers") or {}).items():
        models = (cfg or {}).get("models") or {}
        out[name] = {m for m, v in models.items() if not (isinstance(v, dict) and v.get("disabled") is True)}
    return out


def resolve(model, enabled):
    """Return None when the model resolves to an enabled id, else the reason."""
    if not model or not isinstance(model, str):
        return "empty model"
    if "/" not in model:
        return f"{model!r} has no provider prefix"
    provider, model_id = model.split("/", 1)
    if provider not in enabled:
        return f"{model} -> provider {provider!r} is not configured"
    if not enabled[provider]:
        return f"{model} -> provider {provider!r} has no models map"
    if model_id not in enabled[provider]:
        return f"{model} -> not in {provider}.models"
    return None


def skill_defects(entry, label, mounted):
    out = []
    # Check the raw value before defaulting: `or []` would turn an empty dict,
    # string or number into "no skills" and hide the defect.
    raw = entry.get("skills")
    if raw is None:
        skills = []
    elif isinstance(raw, list):
        skills = raw
    else:
        return [f"{label}: skills is not a list ({type(raw).__name__})"]
    if "*" in skills:
        out.append(f"{label}: '*' wildcard loads the whole catalog")
    for name in skills:
        if name == "*":
            continue
        if not isinstance(name, str):
            out.append(f"{label}: non-string skill entry {name!r}")
        elif name not in mounted:
            out.append(f"{label}: skill {name!r} is not mounted")
        elif not os.path.isfile(os.path.join(SKILLS, name, "SKILL.md")):
            out.append(f"{label}: skill {name!r} is mounted but has no SKILL.md")
    return out


def main():
    try:
        oc = load(OC)
        slim = load(SLIM)
    except (OSError, ValueError) as exc:
        print(f"config unreadable: {exc}")
        return 2

    mounted = {d for d in os.listdir(SKILLS) if os.path.isdir(os.path.join(SKILLS, d))} \
        if os.path.isdir(SKILLS) else set()
    valid_skills = {d for d in mounted if os.path.isfile(os.path.join(SKILLS, d, "SKILL.md"))}
    enabled = enabled_models(oc)
    defects = []

    active = slim.get("preset")
    presets = slim.get("presets") or {}
    if not isinstance(presets, dict):
        print("DEFECTS: 1\n - presets: not an object")
        return 1
    if active not in presets:
        defects.append(f"active preset {active!r} is not defined")

    for pname, preset in presets.items():
        if not isinstance(preset, dict):
            defects.append(f"{pname}: preset is not an object")
            continue
        seats = [s for s in SEATS if s in preset]
        if not seats:
            defects.append(f"{pname}: no known seat defined")
        unknown = sorted(set(preset) - set(SEATS))
        for key in unknown:
            defects.append(f"{pname}: unknown seat {key!r} (known seats: {', '.join(SEATS)})")
        for seat in seats:
            entry = preset[seat]
            if not isinstance(entry, dict):
                defects.append(f"{pname}.{seat}: seat is {type(entry).__name__}, not an object")
                continue
            why = resolve(entry.get("model"), enabled)
            if why:
                defects.append(f"{pname}.{seat}: {why}")
            defects.extend(skill_defects(entry, f"{pname}.{seat}", mounted))

    agents = slim.get("agents") or {}
    if not isinstance(agents, dict):
        defects.append("agents: not an object")
        agents = {}
    disabled = set()
    raw_disabled = slim.get("disabled_agents")
    if raw_disabled is None:
        pass
    elif not isinstance(raw_disabled, list):
        defects.append(f"disabled_agents: is {type(raw_disabled).__name__}, not a list")
    else:
        for item in raw_disabled:
            if isinstance(item, str):
                disabled.add(item)
            else:
                defects.append(f"disabled_agents: entry {item!r} is not a string")
    for name, entry in agents.items():
        if not isinstance(entry, dict):
            defects.append(f"agent:{name}: not an object")
            continue
        why = resolve(entry.get("model"), enabled)
        if why:
            defects.append(f"agent:{name}: {why}")
        defects.extend(skill_defects(entry, f"agent:{name}", mounted))
        if name in disabled:
            defects.append(f"agent:{name}: enabled in agents and listed in disabled_agents")
    for name in sorted(disabled - set(agents)):
        print(f"note: disabled_agents lists {name!r}, which is not in agents (harmless)")

    for pname, preset in presets.items():
        if isinstance(preset, dict) and preset:
            print(f"{pname:<22} seats={len([s for s in SEATS if s in preset])} active={'yes' if pname == active else 'no'}")

    print(f"presets={len(presets)} agents={len(agents)} skills_valid={len(valid_skills)} of {len(mounted)} mounted")
    if defects:
        print(f"DEFECTS: {len(defects)}")
        for item in defects:
            print(" - " + item)
        return 1
    print("DEFECTS: 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
