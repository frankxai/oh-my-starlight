#!/usr/bin/env python3
"""Starlight gateway caller with live 403-catch fallback walking.

Makes a real chat-completions call through the Vercel AI Gateway for a task
class, walking the route chain on 403/quota errors and recording a receipt per
attempt (success or fail). Non-gateway models (opencode/*, omniroute/*) are
skipped here - those live behind the OpenCode harness, not the gateway.

Set STARLIGHT_FORCE_FAIL=1 to simulate a failure on every attempt (tests the
walker without spending beyond the first request).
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
GATEWAY = "https://ai-gateway.vercel.sh/v1/chat/completions"
ATTEMPT_COUNTER = [0]


def _resolve_ref(ref: str, where: str) -> str:
    """Follow one {file:<path>} or {env:<NAME>} ref. Raise naming what it tried."""
    m = re.fullmatch(r"\s*\{(file|env):([^}]*)\}\s*", ref)
    if not m:
        return ref.strip()  # a literal key written straight into the provider field
    kind, target = m.group(1), m.group(2).strip()
    if kind == "file":
        path = Path(target)
        if not path.is_file():
            raise RuntimeError(f"gateway key: {where} points at {path}, which does not exist")
        key = path.read_text(encoding="utf-8", errors="replace").strip()
        if not key:
            raise RuntimeError(f"gateway key: {where} points at {path}, which is empty")
        return key
    key = os.environ.get(target, "").strip()
    if not key:
        raise RuntimeError(f"gateway key: {where} points at env var {target}, which is unset or empty")
    return key


def gateway_key() -> str:
    """Read the Vercel provider's own key from opencode.json.

    Resolves providers.vercel.settings.apiKey ({file:<path>} or {env:<NAME>});
    a missing or empty key raises with the path it tried. Only when that field
    is absent does it fall back to the legacy flat vck_ scan, so an unrelated
    provider's earlier {file:...} can never supply the gateway credential.
    """
    # utf-8-sig, not utf-8: opencode.json is written by several tools on this
    # machine and some emit a BOM, which makes json.loads fail and would drop the
    # provider key path entirely.
    text = OPENCODE_JSON.read_text(encoding="utf-8-sig", errors="replace")
    try:
        cfg = json.loads(text)
    except json.JSONDecodeError:
        cfg = None
    providers = cfg.get("providers") if isinstance(cfg, dict) else None
    vercel = providers.get("vercel") if isinstance(providers, dict) else None
    settings = vercel.get("settings") if isinstance(vercel, dict) else None
    if isinstance(settings, dict) and "apiKey" in settings:
        where = f"providers.vercel.settings.apiKey in {OPENCODE_JSON}"
        ref = settings["apiKey"]
        if not isinstance(ref, str) or not ref.strip():
            raise RuntimeError(
                f"gateway key: {where} is empty; expected {{file:<path>}} or {{env:<NAME>}}")
        key = _resolve_ref(ref, where)
        if not key:
            raise RuntimeError(f"gateway key: {where} resolved to an empty key")
        return key
    m = re.search(r"vck_[A-Za-z0-9]+", text)
    if not m:
        raise RuntimeError(
            f"no gateway key found: {OPENCODE_JSON} has no providers.vercel.settings.apiKey "
            f"and no vck_ token")
    return m.group(0)


def pricing() -> dict:
    return json.loads(SCHEMA.read_text(encoding="utf-8"))["token_pass"]["models"]


def estimate_cost(model: str, usage: dict) -> float:
    p = pricing().get(model)
    if not p:
        # No price is not zero spend. Callers must refuse the model, not bill it as free.
        raise KeyError(f"no price for {model} in token_pass.models")
    u = usage or {}
    pt = float(u.get("prompt_tokens", 0) or 0)
    ct = float(u.get("completion_tokens", 0) or 0)
    cached = float(u.get("prompt_cache_read_tokens", u.get("cache_read_input_tokens", 0)) or 0)
    uncached = max(pt - cached, 0.0)
    return uncached * p["input"] / 1e6 + cached * p["cached"] / 1e6 + ct * p["output"] / 1e6


def priced_ids() -> set[str]:
    """Every model with a declared price: Token Pass rails plus the free tier.

    A free-tier rail is legitimately 0, but it still has to be declared: an id
    outside both maps is unpriced, not free.
    """
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    known = set((schema.get("token_pass") or {}).get("models") or {})
    known |= set((schema.get("free_tier") or {}).get("models") or {})
    return known


def unpriced(chain: list[str]) -> list[str]:
    known = priced_ids()
    return [m for m in chain if m not in known]


def attempt(model: str, key: str, prompt: str, timeout: int = 120) -> tuple[bool, dict]:
    """One gateway call. Returns (ok, details). Ok carries content+cost."""
    body = json.dumps({
        "model": model.removeprefix("vercel/"),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 512,
    }).encode("utf-8")
    req = urllib.request.Request(GATEWAY, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    })
    t0 = time.time()
    try:
        # STARLIGHT_FORCE_FAIL_N=k: simulate the first k attempts failing
        # (for testing the walker without burning quota on every hop).
        n = int(os.environ.get("STARLIGHT_FORCE_FAIL_N", "0"))
        attempt_no = ATTEMPT_COUNTER[0]
        ATTEMPT_COUNTER[0] += 1
        if attempt_no < n:
            raise urllib.error.HTTPError(GATEWAY, 403, "forced test failure", None, None)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        data = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        return False, {"model": model, "status": e.code, "error": str(e.reason),
                       "latency_ms": int((time.time() - t0) * 1000)}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return False, {"model": model, "status": None, "error": str(e),
                       "latency_ms": int((time.time() - t0) * 1000)}
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        # A 200 with a body we cannot parse is a failure, not an answer: record
        # it and let the chain advance instead of exploding out of attempt().
        return False, {"model": model, "status": 200,
                       "error": f"unparseable response body: {e}",
                       "latency_ms": int((time.time() - t0) * 1000)}
    latency = int((time.time() - t0) * 1000)
    content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "") or ""
    cost = estimate_cost(model, data.get("usage", {}))
    gw = (data.get("provider_metadata") or {}).get("gateway", {})
    provider = gw.get("finalProvider") or (gw.get("routing") or {}).get("finalProvider", "")
    if not str(content).strip():
        # An HTTP 200 with no content is a failure, not an answer: the chain must advance.
        return False, {"model": model, "content": "", "cost_usd": cost,
                       "latency_ms": latency, "provider": provider,
                       "error": "empty response body", "status": None}
    return True, {"model": model, "content": content, "cost_usd": cost,
                  "latency_ms": latency, "provider": provider}


def call(task_class: str, prompt: str) -> dict:
    r = route(task_class)
    if r.get("gateway_unsupported"):
        raise RuntimeError(
            f"task class '{task_class}' is not reachable through the gateway: {r['chain']} "
            f"(no multimodal model on the Token Pass plan; use the OpenCode rail)")
    chain = [m for m in r["chain"] if m.startswith("vercel/")]
    if not chain:
        raise RuntimeError(
            f"task class '{task_class}' has no gateway-reachable models: {r['chain']}")
    # Price-check the WHOLE chain, not just the gateway subset: a free rail on
    # the chain is still a model this caller may dispatch to via another path.
    missing = unpriced(r["chain"])
    if missing:
        raise RuntimeError(
            f"task class '{task_class}' names unpriced models {missing}; add them to "
            f"token_pass.models or free_tier.models rather than estimating zero")
    key = gateway_key()
    primary = r["primary"]
    failed = []
    for i, model in enumerate(chain):
        ok, out = attempt(model, key, prompt)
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
    ap = argparse.ArgumentParser(description="Gateway call with 403 fallback walking.")
    ap.add_argument("task_class", help="scout/review/bulk/code/hard-reasoning/vision/ultrabrain")
    ap.add_argument("prompt")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    try:
        out = call(args.task_class, args.prompt)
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
