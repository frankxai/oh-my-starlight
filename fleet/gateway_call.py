#!/usr/bin/env python3
"""Starlight gateway caller with live 403/5xx fallback walking.

Supports both Vercel AI Gateway (`vercel/*`) and Cloudflare Workers AI
(`cloudflare-workers-ai/*`) OpenAI-compatible endpoints, resolving `{file:...}`
or literal credentials from `~/.config/opencode/opencode.json` (with env var
fallbacks) and recording a receipt per attempt.

Set STARLIGHT_FORCE_FAIL_N=k to simulate the first k attempts failing without
spending quota on every hop.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from route_executor import route, record_receipt

SCHEMA = HERE / "routing.schema.json"
OPENCODE_JSON = Path.home() / ".config" / "opencode" / "opencode.json"
VERCEL_GATEWAY = "https://ai-gateway.vercel.sh/v1/chat/completions"
ATTEMPT_COUNTER = [0]


def _load_opencode_config() -> dict:
    if not OPENCODE_JSON.exists():
        return {}
    try:
        return json.loads(OPENCODE_JSON.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return {}


def _resolve_secret_ref(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    val = raw.strip()
    if val.startswith("{file:") and val.endswith("}"):
        fp = Path(val[6:-1])
        if fp.exists():
            lines = [ln.strip() for ln in fp.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            return lines[0] if lines else None
        return None
    if val.startswith("{env:") and val.endswith("}"):
        env_val = os.environ.get(val[5:-1], "").strip()
        return env_val or None
    return val or None


def gateway_key() -> str:
    """Resolve the Vercel AI Gateway Token Pass key without hardcoding."""
    env_key = os.environ.get("VERCEL_AI_GATEWAY_KEY", "").strip()
    if env_key:
        return env_key
    cfg = _load_opencode_config()
    for pk in ("providers", "provider"):
        v = (cfg.get(pk) or {}).get("vercel") or {}
        opts = v.get("settings") or v.get("options") or {}
        resolved = _resolve_secret_ref(opts.get("apiKey"))
        if resolved:
            return resolved
    if OPENCODE_JSON.exists():
        text = OPENCODE_JSON.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"vck_[A-Za-z0-9]+", text)
        if m:
            return m.group(0)
    raise RuntimeError("no Vercel AI Gateway key found in env or opencode.json")


def cloudflare_config() -> tuple[str, str]:
    """Resolve Cloudflare Workers AI OpenAI-compatible endpoint + API token."""
    cfg = _load_opencode_config()
    cf_cfg = {}
    for pk in ("providers", "provider"):
        if "cloudflare-workers-ai" in (cfg.get(pk) or {}):
            cf_cfg = cfg[pk]["cloudflare-workers-ai"]
            break
    opts = cf_cfg.get("settings") or cf_cfg.get("options") or {}
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip() or _resolve_secret_ref(opts.get("apiKey"))
    if not token:
        raise RuntimeError("no Cloudflare API token found in env or opencode.json")
    base_url = (opts.get("baseURL") or "").strip().rstrip("/")
    if not base_url:
        acct = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        if not acct:
            schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
            base_url = (schema.get("cloudflare_workers_ai") or {}).get("base_url", "").rstrip("/")
        else:
            base_url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/v1"
    if not base_url:
        raise RuntimeError("no Cloudflare Workers AI baseURL or CLOUDFLARE_ACCOUNT_ID configured")
    return f"{base_url}/chat/completions", token


def pricing() -> dict:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    merged = {}
    merged.update((schema.get("token_pass") or {}).get("models", {}))
    merged.update((schema.get("cloudflare_workers_ai") or {}).get("models", {}))
    return merged


def estimate_cost(model: str, usage: dict) -> float:
    p = pricing().get(model)
    if not p:
        return 0.0
    u = usage or {}
    pt = float(u.get("prompt_tokens", 0) or 0)
    ct = float(u.get("completion_tokens", 0) or 0)
    cached = float(u.get("prompt_cache_read_tokens", u.get("cache_read_input_tokens", 0)) or 0)
    uncached = max(pt - cached, 0.0)
    return uncached * p.get("input", 0.0) / 1e6 + cached * p.get("cached", 0.0) / 1e6 + ct * p.get("output", 0.0) / 1e6


def _endpoint_and_model(model: str, key: str | None = None) -> tuple[str, str, str]:
    if model.startswith("cloudflare-workers-ai/"):
        url, cf_token = cloudflare_config()
        return url, cf_token, model.removeprefix("cloudflare-workers-ai/")
    resolved_key = key or gateway_key()
    return VERCEL_GATEWAY, resolved_key, model.removeprefix("vercel/")


def attempt(model: str, key: str | None, prompt: str, timeout: int = 120, max_tokens: int = 4096) -> tuple[bool, dict]:
    """One gateway call. Returns (ok, details). Ok carries content+cost."""
    try:
        endpoint, bearer, wire_model = _endpoint_and_model(model, key)
    except RuntimeError as e:
        return False, {"model": model, "status": None, "error": str(e), "latency_ms": 0}

    body = json.dumps({
        "model": wire_model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
    }).encode("utf-8")
    req = urllib.request.Request(endpoint, data=body, method="POST", headers={
        "Authorization": f"Bearer {bearer}",
        "Content-Type": "application/json",
        "User-Agent": "oh-my-starlight/1.0",
    })
    t0 = time.time()
    try:
        n = int(os.environ.get("STARLIGHT_FORCE_FAIL_N", "0"))
        attempt_no = ATTEMPT_COUNTER[0]
        ATTEMPT_COUNTER[0] += 1
        if attempt_no < n:
            raise urllib.error.HTTPError(endpoint, 403, "forced test failure", None, None)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return False, {"model": model, "status": e.code, "error": str(e.reason),
                       "latency_ms": int((time.time() - t0) * 1000)}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return False, {"model": model, "status": None, "error": str(e),
                       "latency_ms": int((time.time() - t0) * 1000)}
    latency = int((time.time() - t0) * 1000)
    msg = (data.get("choices") or [{}])[0].get("message", {}) or {}
    content = (msg.get("content") or "").strip()
    if not content:
        reasoning_len = len((msg.get("reasoning_content") or "").strip())
        reason = (
            f"empty_content_reasoning_truncated (reasoning_chars={reasoning_len})"
            if reasoning_len
            else "empty_content"
        )
        return False, {"model": model, "status": 200, "error": reason, "latency_ms": latency}
    cost = estimate_cost(model, data.get("usage", {}))
    gw = (data.get("provider_metadata") or {}).get("gateway", {})
    provider = gw.get("finalProvider") or (gw.get("routing") or {}).get("finalProvider") or (
        "cloudflare-workers-ai" if model.startswith("cloudflare-workers-ai/") else "vercel"
    )
    return True, {"model": model, "content": content, "cost_usd": cost,
                  "latency_ms": latency, "provider": provider}


def call(task_class: str, prompt: str, max_tokens: int = 4096) -> dict:
    r = route(task_class)
    chain = [m for m in r["chain"] if m.startswith(("vercel/", "cloudflare-workers-ai/"))]
    if not chain:
        raise RuntimeError(
            f"task class '{task_class}' has no gateway-reachable models: {r['chain']}")
    primary = r["primary"]
    failed = []
    for i, model in enumerate(chain):
        ok, out = attempt(model, None, prompt, max_tokens=max_tokens)
        record_receipt(task_class, model, model != primary,
                       out.get("cost_usd", 0.0), out["latency_ms"],
                       ok, out.get("provider", ""))
        if ok:
            out["attempts"] = i + 1
            out["fallback_used"] = model != primary
            return out
        failed.append(out)
    raise RuntimeError(json.dumps({"error": "all gateway models failed",
                                   "task_class": task_class, "failed": failed}))


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Gateway call with 403/5xx fallback walking across Vercel + Cloudflare Workers AI.")
    ap.add_argument("task_class", help="scout/review/bulk/code/webdesign/hard-reasoning/vision/ultrabrain/content")
    ap.add_argument("prompt")
    ap.add_argument("--max-tokens", type=int, default=4096, help="Completion budget (default 4096 so reasoning models do not truncate)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    try:
        out = call(args.task_class, args.prompt, max_tokens=args.max_tokens)
    except (RuntimeError, ValueError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(f"model={out['model']}  attempts={out['attempts']}  "
              f"fallback={out['fallback_used']}  cost=${out['cost_usd']:.6f}  "
              f"latency={out['latency_ms']}ms")
        print(f"reply: {out['content'][:200]}")


if __name__ == "__main__":
    main()
