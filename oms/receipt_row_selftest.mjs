// Unit test for the receipt row mapping. No harness, no network, no model.
//
// This exists because the receipts path failed twice silently. Asserting the
// mapping against real payload shapes is the only thing that would have caught
// the second failure (event names that never fire) before a restart.
//
// Run: node oms/receipt_row_selftest.mjs   -> exit 0 pass, 1 fail

import { rowFrom, isFinal, makeSeen } from "./opencode-plugin/receipt_row.mjs"

const fails = []
const ok = (cond, name) => {
  if (!cond) fails.push(name)
}

// 1. A user message is not a model step.
ok(rowFrom({ role: "user", id: "m1" }, "s1") === null, "user-message-ignored")
ok(rowFrom(null, "s1") === null, "null-payload-ignored")
ok(rowFrom({}, "s1") === null, "empty-payload-ignored")

// 2. A finished assistant message maps every field.
const fin = {
  role: "assistant",
  id: "msg_abc",
  sessionID: "ses_1",
  providerID: "cloudflare-workers-ai",
  modelID: "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
  mode: "orchestrator",
  finish: "stop",
  cost: 0.00123,
  tokens: { input: 1200, output: 340, reasoning: 60, cache: { read: 900, write: 100 } },
  time: { created: 1000, completed: 2500 },
}
const r = rowFrom(fin, "ses_1", 5000)
ok(r !== null, "assistant-mapped")
ok(r.sessionID === "ses_1", "sessionID")
ok(r.messageID === "msg_abc", "messageID")
ok(r.providerID === "cloudflare-workers-ai", "providerID")
ok(r.modelID.includes("deepseek"), "modelID")
ok(r.agent === "orchestrator", "agent-from-mode")
ok(r.finish === "stop", "finish")
ok(r.tokens.input === 1200, "tokens.input")
ok(r.tokens.output === 340, "tokens.output")
ok(r.tokens.reasoning === 60, "tokens.reasoning")
ok(r.tokens.cache_read === 900, "tokens.cache_read")
ok(r.tokens.cache_write === 100, "tokens.cache_write")
ok(r.cost_usd === 0.00123, "cost")
ok(r.latency_ms === 1500, "latency from created/completed")
ok(r.source === "opencode-plugin", "source tag")

// 3. Metadata only: a prompt body must never survive into the row.
const leaky = rowFrom({ ...fin, content: "SECRET PROMPT BODY", text: "SECRET" }, "ses_1")
ok(JSON.stringify(leaky).indexOf("SECRET") === -1, "no-prompt-body-in-row")

// 4. Defensive on a thin payload: no throw, no invented numbers.
const thin = rowFrom({ role: "assistant", id: "m2" }, "s2")
ok(thin !== null, "thin-payload-mapped")
ok(thin.tokens.input === 0 && thin.tokens.output === 0, "missing-tokens-are-zero")
ok(thin.cost_usd === 0, "missing-cost-is-zero")
ok(thin.latency_ms === null, "missing-time-is-null-not-zero")
ok(thin.providerID === null && thin.modelID === null, "missing-model-is-null")

// 5. isFinal decides write-now versus hold-for-idle.
ok(isFinal(fin) === true, "final-with-tokens-and-time")
ok(isFinal({ role: "assistant", id: "x", time: { completed: 10 } }) === true, "final-on-completed-only")
ok(isFinal({ role: "assistant", id: "x", tokens: { output: 5 } }) === true, "final-on-tokens-only")
ok(isFinal({ role: "assistant", id: "x" }) === false, "not-final-with-nothing")
ok(isFinal({ role: "user", id: "x", tokens: { output: 5 } }) === false, "user-never-final")

// 6. Dedupe is bounded, so a long session cannot grow memory without limit.
const seen = makeSeen()
for (let i = 0; i < 5000; i++) seen.add("k" + i)
ok(seen.size <= 4096, `dedupe-bounded (size ${seen.size})`)
ok(seen.has("k4999") === true, "dedupe-keeps-recent")

// 7. One row per message: the same messageID maps identically twice.
const a = rowFrom(fin, "ses_1", 5000)
const b = rowFrom(fin, "ses_1", 6000)
ok(a.messageID === b.messageID, "stable-messageID")

if (fails.length) {
  console.log("RECEIPT ROW SELFTEST FAIL:", fails)
  process.exit(1)
}
console.log("receipt row selftest OK: mapping, defence, finality and dedupe all hold")
process.exit(0)
