import { test } from "node:test"
import assert from "node:assert/strict"
import { makeCollector, makeRowWriter, sharedCollector, stepKey } from "./receipt_row.mjs"

// Real payload shapes captured from OpenCode v2.2.5 on 2026-12-01:
//   session.step.started  {sessionID, assistantMessageID, agent, model:{id,providerID,variant}, started}
//   session.step.ended    {sessionID, assistantMessageID, finish, rawFinish, cost, tokens:{...}}
//   envelope              {id, created, type, durable:{aggregateID,seq,version}, location, data}

const started = (overrides = {}) => ({
  id: "evt_start",
  created: 1796095082806,
  type: "session.step.started",
  durable: { aggregateID: "ses_1", seq: 7, version: 1 },
  data: {
    sessionID: "ses_1",
    assistantMessageID: "msg_1",
    agent: "orchestrator",
    model: { id: "deepseek/deepseek-v4.1-flash", providerID: "vercel", variant: "default" },
    started: 1796095082806,
  },
  ...overrides,
})

const ended = (overrides = {}) => ({
  id: "evt_end",
  created: 1796095084467,
  type: "session.step.ended",
  durable: { aggregateID: "ses_1", seq: 11, version: 1 },
  data: {
    sessionID: "ses_1",
    assistantMessageID: "msg_1",
    finish: "stop",
    rawFinish: "end_turn",
    cost: 0.004944,
    tokens: { input: 16468, output: 3, reasoning: 0, cache: { read: 0, write: 0 } },
  },
  ...overrides,
})

const fixedClock = () => 1796095090000

test("started + ended produces exactly one complete row", () => {
  const collector = makeCollector({ now: fixedClock })
  assert.equal(collector.feed(started()), null)
  assert.equal(collector.pendingCount(), 1)

  const row = collector.feed(ended())
  assert.ok(row, "ended must emit a row")
  assert.equal(collector.pendingCount(), 0)

  assert.deepEqual(row, {
    ts: new Date(1796095090000).toISOString(),
    source: "opencode-plugin",
    sessionID: "ses_1",
    messageID: "msg_1",
    providerID: "vercel",
    modelID: "deepseek/deepseek-v4.1-flash",
    variant: "default",
    agent: "orchestrator",
    finish: "stop",
    tokens: { input: 16468, output: 3, reasoning: 0, cache_read: 0, cache_write: 0 },
    cost_usd: 0.004944,
    // ended.created - started.started
    latency_ms: 1796095084467 - 1796095082806,
  })

  // A second ended for the same step must not emit again.
  assert.equal(collector.feed(ended()), null)
  assert.deepEqual(collector.flush(), [])
})

test("a duplicate ended event produces no second row and no pending leftover", () => {
  const collector = makeCollector({ now: fixedClock })
  collector.feed(started())
  const first = collector.feed(ended())
  const second = collector.feed(ended())
  const third = collector.feed(ended({ created: 1796095999999 }))
  assert.ok(first)
  assert.equal(second, null)
  assert.equal(third, null)
  assert.equal(collector.pendingCount(), 0)
  assert.deepEqual(collector.flush(), [])
})

test("an ended event with missing tokens still produces a row with nulls, never zeros", () => {
  const collector = makeCollector({ now: fixedClock })
  const row = collector.feed(
    ended({ data: { sessionID: "ses_2", assistantMessageID: "msg_2", finish: "stop" } }),
  )
  assert.ok(row)
  assert.equal(row.sessionID, "ses_2")
  assert.equal(row.messageID, "msg_2")
  assert.equal(row.finish, "stop")
  assert.deepEqual(row.tokens, {
    input: null,
    output: null,
    reasoning: null,
    cache_read: null,
    cache_write: null,
  })
  assert.equal(row.cost_usd, null)
  assert.equal(row.providerID, null)
  assert.equal(row.modelID, null)
  assert.equal(row.agent, null)
  // no started event, so no latency may be invented
  assert.equal(row.latency_ms, null)
})

test("malformed and non-step payloads produce nothing", () => {
  const collector = makeCollector({ now: fixedClock })
  assert.equal(collector.feed(null), null)
  assert.equal(collector.feed(undefined), null)
  assert.equal(collector.feed({}), null)
  assert.equal(collector.feed({ type: "session.step.ended" }), null)
  assert.equal(collector.feed({ type: "session.step.ended", data: {} }), null)
  assert.equal(collector.feed({ type: "session.step.ended", data: { sessionID: "ses_1" } }), null)
  assert.equal(collector.feed({ type: "session.step.started", data: { assistantMessageID: "msg_1" } }), null)
  // a legacy user message is not a model step
  assert.equal(collector.feed({ type: "message.updated", data: { info: { role: "user", id: "msg_1" } } }), null)
  assert.equal(collector.feed({ type: "session.execution.succeeded", data: { sessionID: "ses_1" } }), null)
  assert.equal(collector.pendingCount(), 0)
  assert.deepEqual(collector.flush(), [])
})

test("a started step that never ends is flushed once and then forgotten", () => {
  const collector = makeCollector({ now: fixedClock })
  collector.feed(started())
  const rows = collector.flush()
  assert.equal(rows.length, 1)
  assert.equal(rows[0].messageID, "msg_1")
  assert.equal(rows[0].providerID, "vercel")
  assert.equal(rows[0].finish, null)
  assert.equal(rows[0].latency_ms, null)
  assert.deepEqual(collector.flush(), [])
})

test("a failed step keeps its agent/model and is flushed with finish failed", () => {
  const collector = makeCollector({ now: fixedClock })
  collector.feed(started())
  assert.equal(
    collector.feed({ type: "session.step.failed", created: 1796095084000, data: { sessionID: "ses_1", assistantMessageID: "msg_1" } }),
    null,
  )
  const rows = collector.flush()
  assert.equal(rows.length, 1)
  assert.equal(rows[0].finish, "failed")
  assert.equal(rows[0].agent, "orchestrator")
})

test("two steps in one session are two rows, not one", () => {
  const collector = makeCollector({ now: fixedClock })
  collector.feed(started())
  collector.feed(started({ data: { ...started().data, assistantMessageID: "msg_2" } }))
  const first = collector.feed(ended())
  const second = collector.feed(ended({ data: { ...ended().data, assistantMessageID: "msg_2" } }))
  assert.ok(first)
  assert.ok(second)
  assert.notEqual(first.messageID, second.messageID)
})

test("flush({completeOnly}) leaves in-flight steps for whoever finishes them", () => {
  const collector = makeCollector({ now: fixedClock })
  collector.feed(started())
  collector.feed({ type: "session.step.failed", created: 1796095084000, data: { sessionID: "ses_1", assistantMessageID: "msg_1" } })
  collector.feed(started({ data: { ...started().data, assistantMessageID: "msg_2" } }))
  const rows = collector.flush({ completeOnly: true })
  assert.equal(rows.length, 1)
  assert.equal(rows[0].messageID, "msg_1")
  assert.equal(collector.pendingCount(), 1)
  const rest = collector.flush()
  assert.equal(rest.length, 1)
  assert.equal(rest[0].messageID, "msg_2")
  assert.equal(rest[0].latency_ms, null)
})

test("stepKey requires both identifiers", () => {
  assert.equal(stepKey({ sessionID: "s", assistantMessageID: "m" }), "s:m")
  assert.equal(stepKey({ sessionID: "s" }), null)
  assert.equal(stepKey({ assistantMessageID: "m" }), null)
  assert.equal(stepKey(null), null)
})

test("flush scoped to one session leaves another session's failed step pending", () => {
  const collector = makeCollector({ now: fixedClock })
  collector.feed(started())
  collector.feed(started({ data: { ...started().data, sessionID: "ses_9", assistantMessageID: "msg_9" } }))
  collector.feed({ type: "session.step.failed", data: { sessionID: "ses_1", assistantMessageID: "msg_1" } })
  collector.feed({ type: "session.step.failed", data: { sessionID: "ses_9", assistantMessageID: "msg_9" } })

  const rows = collector.flush({ completeOnly: true, sessionID: "ses_1" })
  assert.equal(rows.length, 1)
  assert.equal(rows[0].sessionID, "ses_1")
  assert.equal(collector.pendingCount(), 1, "ses_9 must not be flushed by ses_1's completion")
})

test("a provisional failure is written but does not claim the key; the real end still lands", () => {
  const collector = makeCollector({ now: fixedClock })
  collector.feed(started())
  collector.feed({ type: "session.step.failed", data: { sessionID: "ses_1", assistantMessageID: "msg_1" } })

  const provisional = collector.flush({ completeOnly: true, sessionID: "ses_1" })
  assert.equal(provisional.length, 1)
  assert.equal(provisional[0].finish, "failed")
  assert.equal(provisional[0]._final, false, "a provisional failure is not terminal")

  const real = collector.feed(ended())
  assert.ok(real, "the metered completion must not be suppressed")
  assert.equal(real.finish, "stop")
  assert.equal(real.modelID, "deepseek/deepseek-v4.1-flash")
  assert.equal(real.cost_usd, 0.004944)
})

test("an append failure leaves the key replayable; a retry writes the row exactly once", async () => {
  const written = new Set()
  const appended = []
  let attempts = 0
  const writer = makeRowWriter({
    written,
    append: async (row) => {
      attempts += 1
      if (attempts === 1) return false // first append fails
      appended.push(row)
      return true
    },
  })
  const row = { sessionID: "ses_1", messageID: "msg_1", finish: "stop" }

  assert.equal(await writer.write(row), false, "failed append reports not-written")
  assert.equal(written.has("ses_1|msg_1"), false, "a failed append must not claim the key")

  assert.equal(await writer.write(row), true, "replay succeeds")
  assert.equal(appended.length, 1, "the row landed exactly once")
  assert.equal(await writer.write(row), false, "the claimed key suppresses a third write")
  assert.equal(attempts, 2, "the failed attempt did not append")
})

test("two subscription instances share one collector through the global slot", () => {
  const scope = {}
  const a = sharedCollector(scope)
  const b = sharedCollector(scope)
  assert.equal(a, b, "both instances must resolve to the same collector")

  // Instance A saw only the start; instance B saw only the end.
  assert.equal(a.feed(started()), null)
  const row = b.feed(ended())
  assert.ok(row)
  assert.equal(row.modelID, "deepseek/deepseek-v4.1-flash")
  assert.equal(row.latency_ms, 1796095084467 - 1796095082806)
  assert.equal(b.pendingCount(), 0)
})

test("a single instance still works without a pre-existing global slot", () => {
  const collector = sharedCollector({})
  collector.feed(started())
  assert.ok(collector.feed(ended()))
})
