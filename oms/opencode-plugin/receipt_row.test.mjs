import { test } from "node:test"
import assert from "node:assert/strict"
import {
  makeCollector,
  makeRowWriter,
  seedWritten,
  sharedCollector,
  stepKey,
} from "./receipt_row.mjs"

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

const failure = (overrides = {}) => ({
  id: "evt_fail",
  created: 1796095084000,
  type: "session.step.failed",
  data: { sessionID: "ses_1", assistantMessageID: "msg_1" },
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
    _final: true,
  })

  assert.deepEqual(collector.flush(), [])
})

test("a duplicate ended event lands once through the writer", async () => {
  const collector = makeCollector({ now: fixedClock })
  const written = new Set()
  const landed = []
  const writer = makeRowWriter({ written, append: async (row) => (landed.push(row), true) })

  collector.feed(started())
  const first = collector.feed(ended())
  assert.equal(await writer.write(first), true)
  // A repeated ended rebuilds the same row; the writer's post-append claim
  // suppresses it, which is the only claim point.
  assert.equal(await writer.write(collector.feed(ended())), false)
  assert.equal(await writer.write(collector.feed(ended({ created: 1796095999999 }))), false)
  assert.equal(landed.length, 1)
  assert.equal(collector.pendingCount(), 0)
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
  assert.equal(row._final, true)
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
  assert.equal(collector.feed(failure()), null)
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
  collector.feed(failure())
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
  collector.feed(failure())
  collector.feed(failure({ data: { sessionID: "ses_9", assistantMessageID: "msg_9" } }))

  const rows = collector.flush({ completeOnly: true, sessionID: "ses_1" })
  assert.equal(rows.length, 1)
  assert.equal(rows[0].sessionID, "ses_1")
  assert.equal(collector.pendingCount(), 1, "ses_9 must not be flushed by ses_1's completion")
})

test("failure then end yields exactly one metered row, not a failure row plus a completion", () => {
  const collector = makeCollector({ now: fixedClock })
  collector.feed(started())
  assert.equal(collector.feed(failure()), null, "a failure event must not emit a row")

  const row = collector.feed(ended())
  assert.ok(row)
  assert.equal(row.finish, "stop")
  assert.equal(row.modelID, "deepseek/deepseek-v4.1-flash")
  assert.equal(row.latency_ms, 1796095084467 - 1796095082806)

  // Nothing left to flush: the single row consumed the provisional failure.
  assert.deepEqual(collector.flush(), [])
  assert.deepEqual(collector.flush({ completeOnly: true }), [])
})

test("a failed append is replayable at the collector layer, and lands once", async () => {
  const collector = makeCollector({ now: fixedClock })
  const written = new Set()
  const landed = []
  let attempts = 0
  const writer = makeRowWriter({
    written,
    append: async (row) => {
      attempts += 1
      if (attempts === 1) return false
      landed.push(row)
      return true
    },
  })

  collector.feed(started())
  const first = collector.feed(ended())
  assert.equal(await writer.write(first), false, "first append fails")
  assert.equal(written.has("ses_1|msg_1"), false, "no claim before the append resolves")

  // The collector must still be able to rebuild the full row: the first claim
  // did not consume the key.
  const replay = collector.feed(ended())
  assert.ok(replay, "the replay must reach the writer")
  assert.equal(replay.modelID, "deepseek/deepseek-v4.1-flash")
  assert.equal(replay.latency_ms, 1796095084467 - 1796095082806)
  assert.equal(await writer.write(replay), true)
  assert.equal(landed.length, 1, "the row landed exactly once")
  assert.equal(attempts, 2, "one failed attempt, one successful replay")
})

test("restart seeding ignores provisional rows on disk", async () => {
  const written = new Set()
  const landed = []
  const writer = makeRowWriter({ written, append: async (row) => (landed.push(row), true) })

  // A provisional failure row for key K is already on disk when the plugin starts.
  seedWritten(written, [
    { sessionID: "ses_1", messageID: "msg_1", finish: "failed", _final: false },
    { sessionID: "ses_old", messageID: "msg_old", finish: "stop" }, // historical, no marker
  ])
  assert.equal(written.has("ses_1|msg_1"), false, "a provisional row must not reserve the key")
  assert.equal(written.has("ses_old|msg_old"), true, "a historical row still counts as final")

  // The real end for K then lands exactly once.
  const real = { sessionID: "ses_1", messageID: "msg_1", finish: "stop", modelID: "m", latency_ms: 1, _final: true }
  assert.equal(await writer.write(real), true)
  assert.equal(await writer.write(real), false)
  assert.equal(landed.length, 1)
  assert.equal(landed[0]._final, true)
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

test("concurrent replays of one key are single-flight: one append, one row, third write false", async () => {
  const written = new Set()
  const inFlight = new Set()
  const landed = []
  let attempts = 0
  let release
  const append = (row) => {
    attempts += 1
    landed.push(row)
    return new Promise((resolve) => { release = resolve })
  }

  const a = makeRowWriter({ written, inFlight, append })
  const b = makeRowWriter({ written, inFlight, append })
  const row = { sessionID: "ses_race", messageID: "msg_race", finish: "stop", modelID: "m", latency_ms: 1, _final: true }

  const first = a.write(row) // holds the in-flight slot before its await
  const second = b.write(row) // must be refused synchronously
  assert.equal(await second, false, "the concurrent replay must not append")
  assert.equal(attempts, 1, "append called once")
  release(true)
  assert.equal(await first, true)

  const after = await Promise.all([a.write(row), b.write(row)])
  assert.deepEqual(after, [false, false], "both writers see the claimed key")
  assert.equal(await a.write(row), false, "third write appends nothing")

  assert.equal(landed.length, 1, "exactly one row")
  assert.equal(inFlight.size, 0, "the in-flight slot is released in finally")
  assert.equal(written.has("ses_race|msg_race"), true)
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
