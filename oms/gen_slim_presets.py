#!/usr/bin/env python3
"""Sync and validate OpenCode Slim factory presets from fleet/routing.schema.json.

Closes the OmS -> OpenCode flywheel cleanly:
1. Maps factory presets (cf-software-factory, webdesign-factory, content-factory)
   role models from fleet/routing.schema.json task_classes.
2. Audits ALL presets & top-level specialist agents in oh-my-opencode-slim.json
   for wildcard ['*'] permissions and ghost skills missing from ~/.config/opencode/skills.
3. Defaults to --dry-run (safe inspect); pass --write to update the live config
   with a .bak backup when model drift exists.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "fleet" / "routing.schema.json"
DEFAULT_SLIM = Path.home() / ".config" / "opencode" / "oh-my-opencode-slim.json"
DEFAULT_SKILLS = Path.home() / ".config" / "opencode" / "skills"


def _installed_skills(skills_dir: Path) -> set[str]:
    if not skills_dir.exists():
        return set()
    return {p.name for p in skills_dir.iterdir() if p.is_dir()}


def compute_desired_models(schema: dict) -> dict[str, dict[str, str]]:
    classes = schema["task_classes"]
    cf_models = set((schema.get("cloudflare_workers_ai") or {}).get("models", {}).keys())

    def _cf_first_model(cls: str, preferred_suffix: str | None = None) -> str:
        chain = [classes[cls]["primary"]] + list(classes[cls].get("fallbacks", []))
        if preferred_suffix:
            for m in chain:
                if preferred_suffix in m:
                    return m
        return chain[0]

    def _pick_cf(suffix: str, fallback: str) -> str:
        for m in cf_models:
            if suffix in m:
                return m
        return fallback

    return {
        "cf-software-factory": {
            "orchestrator": classes["code"]["primary"],
            "designer": classes["webdesign"]["primary"],
            "fixer": classes["code"]["primary"],
            "explorer": _pick_cf("qwen3.8-27b", "cloudflare-workers-ai/@cf/qwen/qwen3.8-27b"),
        },
        "webdesign-factory": {
            "designer": _cf_first_model("webdesign", "vercel/zai/glm-5.3")
            if any("vercel/zai/glm-5.3" in m for m in [classes["webdesign"]["primary"]] + classes["webdesign"]["fallbacks"])
            else classes["webdesign"]["primary"],
            "fixer": classes["code"]["primary"],
            "explorer": _pick_cf("qwen3.8-27b", "cloudflare-workers-ai/@cf/qwen/qwen3.8-27b"),
        },
        "content-factory": {
            "designer": classes["content"]["primary"],
            "fixer": classes["bulk"]["primary"],
            "explorer": _pick_cf("gemma-4-26b-a4b-it", "cloudflare-workers-ai/@cf/google/gemma-4-26b-a4b-it"),
        },
    }


def audit_slim(slim: dict, installed: set[str]) -> tuple[list[str], list[str]]:
    wildcards: list[str] = []
    ghosts: list[str] = []

    def _scan_slot(label: str, slot: dict) -> None:
        skills = slot.get("skills") or []
        if "*" in skills:
            wildcards.append(label)
        if installed:
            for s in skills:
                if s != "*" and s not in installed:
                    ghosts.append(f"{label}:{s}")

    for preset_name, roles in (slim.get("presets") or {}).items():
        if isinstance(roles, dict):
            for role, slot in roles.items():
                if isinstance(slot, dict):
                    _scan_slot(f"preset:{preset_name}.{role}", slot)

    for agent_name, slot in (slim.get("agents") or {}).items():
        if isinstance(slot, dict):
            _scan_slot(f"agent:{agent_name}", slot)

    return wildcards, ghosts


def main() -> int:
    ap = argparse.ArgumentParser(description="Sync/audit oh-my-opencode-slim.json against routing.schema.json.")
    ap.add_argument("--slim", type=Path, default=DEFAULT_SLIM)
    ap.add_argument("--skills-dir", type=Path, default=DEFAULT_SKILLS)
    ap.add_argument("--write", action="store_true", help="Write synchronized model updates to --slim (default: dry-run)")
    args = ap.parse_args()

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    if not args.slim.exists():
        print(f"[SKIP] {args.slim} not present on this machine")
        return 0

    slim = json.loads(args.slim.read_text(encoding="utf-8"))
    installed = _installed_skills(args.skills_dir)
    wildcards, ghosts = audit_slim(slim, installed)

    desired = compute_desired_models(schema)
    changes: list[str] = []
    presets = slim.get("presets") or {}
    for preset_name, role_map in desired.items():
        if preset_name not in presets:
            continue
        for role, target_model in role_map.items():
            slot = presets[preset_name].get(role)
            if not isinstance(slot, dict):
                continue
            cur = slot.get("model")
            if cur != target_model:
                changes.append(f"{preset_name}.{role}: {cur} -> {target_model}")
                if args.write:
                    slot["model"] = target_model

    print(f"schema=v{schema['version']} installed_skills={len(installed)} wildcards={len(wildcards)} ghosts={len(ghosts)} model_diffs={len(changes)}")
    for c in changes:
        print(f"  DIFF: {c}")
    if wildcards:
        print(f"  FAIL wildcards: {wildcards}", file=sys.stderr)
    if ghosts:
        print(f"  FAIL ghost_skills: {ghosts}", file=sys.stderr)

    if args.write and changes and not wildcards and not ghosts:
        bak = args.slim.with_name(args.slim.name + ".bak-oms-sync")
        shutil.copy2(args.slim, bak)
        args.slim.write_text(json.dumps(slim, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote updated slim config ({len(changes)} model updates; backup={bak})")

    return 1 if (wildcards or ghosts) else 0


if __name__ == "__main__":
    raise SystemExit(main())
