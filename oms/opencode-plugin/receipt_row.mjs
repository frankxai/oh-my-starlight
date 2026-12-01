// Build receipt rows from OpenCode v2.2.5 session step events.
//
// History, because this mapping has been wrong twice and both times silently:
//
// 1. The first version listened for `session.step.started` / `session.step.ended`
//    on a build that did not emit them, so no receipt was ever written.
// 2. It was then rewritten against `message.updated` + `session.idle`. That was
//    true for the build in use on 2026-11-28 and false from 2026-11-29 on:
//    OpenCode v2.2.5 publishes `session.step.*` and `session.execution.*` only.
//    Rows stopped on 2026-11-29 04:16 and nothing noticed for two days.
//
// The deployed subscription in this harness delivers: integration.updated,
// provider.updated, model.updated, mcp.status.changed, agent.updated,
// command.updated, skill.updated, websearch.updated, reference.updated,
// plugin.updated, mcp.resources.changed, session.inbox.enqueued,
// session.inbox.delivered, project.updated, session.execution.started,
// session.instructions.updated, session.usage.updated, session.renamed,
// session.step.started, session.text.*, session.step.streamed,
// session.step.ended, session.execution.succeeded. There is no
// `message.updated` and no `session.idle`.
//
// So one row is built per completed assistant step:
//   session.step.started  -> agent, model.providerID, model.id, variant, started
//   session.step.ended    -> finish, cost, tokens{input,output,reasoning,cache{read,write}},
//                            event.created (completion time)
//   session.step.failed   -> notes a provisional failure; never a row on its own
//
// Finality marker. Every row built here carries `_final`:
//   true  -> the step ended; the row is the durable record for that step key.
//   false -> reserved for provisional writes; nothing in this module emits one
//            today, but a reader or an older writer may encounter it.
// Rows written before 2026-12-01 have no `_final` field and are treated as
// final (backward compatible with the 877 historical rows). Startup seeding
// must ignore `_final: false` rows so a provisional failure on disk cannot
// reserve a key and suppress the real metered completion after a restart.
//
// Claiming. There is exactly one claim point: `makeRowWriter` adds the key to
// the shared `written` set only after `append` resolves. Nothing in the
// collector marks a key as written, so a failed append stays replayable and a
// repeated `ended` event rebuilds the full row from cached start metadata.
//
// Provisional failures. `session.step.failed` keeps the step pending with its
// start metadata. A later `ended` consumes that metadata and emits one metered
// row. A failure that never resolves is emitted once, at dispose of the last
// shared subscriber, not at the failure event and not per session.
//
// Keying: the wire payload identifies a step by `sessionID` + `assistantMessageID`
// and carries no step ID. The durable `seq` differs between the started and ended
// event of the same step, so it cannot key the pair. `sessionID:assistantMessageID`
// is therefore the key, which makes a repeated ended event a no-op at the writer.
//
// Pure module: no fs, no process, no clock except the injected `now`. The mapping
// is asserted in receipt_row.test.mjs without a harness running.
//
// Receipts are metadata only: model, provider, agent, token counts, cost,
// latency. Never a prompt body, never a secret, never personal data.

const MAX_SEEN = 4096

// The harness loads this plugin twice per cycle, so each instance used to build
// its own collector. The instance that only saw `session.step.ended` then wrote
// `modelID: null` / `latency_ms: null` while the other held the start metadata.
// Share one collector through globalThis + Symbol.for, exactly like the dedupe
// set, so whichever instance finishes a step can use what the other captured.
export const COLLECTOR_SLOT = Symbol.for("starlight.receipts.collector")

export function sharedCollector(scope = globalThis, options) {
  const slot = scope[COLLECTOR_SLOT]
  if (slot && typeof slot.feed === "function" && typeof slot.flush === "function") return slot
  const collector = makeCollector(options)
  scope[COLLECTOR_SLOT] = collector
  return collector
}

/**
 * Append-then-claim writer with single-flight per key. This is the single claim
 * point: the key is added to `written` only after `append` resolves truthy, so a
 * failed append leaves the row eligible for replay instead of suppressing it.
 * A non-final row never reserves the key.
 *
 * Two plugin instances share `written` and `inFlight` through globalThis. The
 * check of both sets and the insertion into `inFlight` happen synchronously
 * before the await, so concurrent replays of one key cannot both append; the
 * loser returns false. `finally` releases the in-flight slot whether the append
 * succeeded, failed or threw.
 *
 * @param {{
 *   append?: (row: any) => Promise<boolean>,
 *   written?: Set<string>,
 *   inFlight?: Set<string>,
 *   maxSeen?: number,
 * }} [options]
 */
export function makeRowWriter({ append, written = new Set(), inFlight = new Set(), maxSeen = MAX_SEEN } = {}) {
  return {
    async write(row) {
      const key = `${row && row.sessionID}|${row && row.messageID}`
      if (!row || !row.sessionID || !row.messageID) return false
      if (written.has(key) || inFlight.has(key)) return false
      inFlight.add(key)
      try {
        const ok = await append(row)
        if (!ok) return false
        if (row._final !== false) {
          written.add(key)
          if (written.size > maxSeen) written.delete(written.values().next().value)
        }
        return true
      } finally {
        inFlight.delete(key)
      }
    },
  }
}

/**
 * Seed the shared dedupe set from ledger rows. Only final rows reserve a key;
 * a provisional row (`_final: false`) must not suppress the real completion.
 * Rows written before the marker existed are historical and count as final.
 */
export function seedWritten(written, rows) {
  for (const row of rows) {
    if (!row || !row.sessionID || !row.messageID) continue
    if (row._final === false) continue
    written.add(`${row.sessionID}|${row.messageID}`)
  }
  return written
}

const str = (v) => (typeof v === "string" && v.length > 0 ? v : null)
const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null)
const obj = (v) => (v !== null && typeof v === "object" ? v : null)

/** `sessionID:assistantMessageID`, or null when the payload is not a step. */
export function stepKey(data) {
  const d = obj(data)
  if (!d) return null
  const sessionID = str(d.sessionID)
  const messageID = str(d.assistantMessageID)
  if (!sessionID || !messageID) return null
  return `${sessionID}:${messageID}`
}

function heldFrom(data) {
  const model = obj(data.model)
  return {
    sessionID: str(data.sessionID),
    messageID: str(data.assistantMessageID),
    providerID: str(model && model.providerID),
    modelID: str(model && model.id),
    variant: str(model && model.variant),
    agent: str(data.agent),
    started: num(data.started),
    finish: null,
    terminal: false,
  }
}

/** The row shape every reader already expects. Missing values stay null; nothing is invented. */
function buildRow(held, ended, now) {
  const tokens = obj(ended && ended.tokens)
  const cache = obj(tokens && tokens.cache)
  const started = num(held.started)
  const completed = num(ended && ended.completed)
  return {
    ts: new Date(now).toISOString(),
    source: "opencode-plugin",
    sessionID: held.sessionID,
    messageID: held.messageID,
    providerID: held.providerID,
    modelID: held.modelID,
    variant: held.variant,
    agent: held.agent,
    finish: str(ended && ended.finish) || held.finish,
    tokens: {
      input: num(tokens && tokens.input),
      output: num(tokens && tokens.output),
      reasoning: num(tokens && tokens.reasoning),
      cache_read: num(cache && cache.read),
      cache_write: num(cache && cache.write),
    },
    cost_usd: num(ended && ended.cost),
    latency_ms: started !== null && completed !== null ? completed - started : null,
    // Explicit finality marker, see the header. Final rows keep every existing
    // field; this is additive.
    _final: true,
  }
}

/**
 * Stateful collector over the step event stream. Pure: no IO, no timers.
 *
 * `feed(event)` returns a row when a step completes and null otherwise.
 * A repeated `ended` rebuilds the row from cached metadata so a caller whose
 * append failed can replay it; the writer suppresses a duplicate that already
 * landed. `flush()` returns unresolved steps (failures when `completeOnly`)
 * and clears them.
 */
export function makeCollector({ now = () => Date.now() } = {}) {
  const pending = new Map()
  // Metadata of ended steps, kept so a replayed/repeated end rebuilds a full
  // row instead of one with every measurement null. Bounded.
  const completed = new Map()

  const rememberCompleted = (key, held) => {
    completed.set(key, held)
    if (completed.size > MAX_SEEN) completed.delete(completed.values().next().value)
  }

  return {
    feed(event) {
      const e = obj(event)
      if (!e) return null
      const data = obj(e.data) || {}
      const key = stepKey(data)

      if (e.type === "session.step.started") {
        if (!key || completed.has(key) || pending.has(key)) return null
        pending.set(key, heldFrom(data))
        return null
      }

      if (e.type === "session.step.streamed") {
        // Touch only: a streamed event for a step we never saw start (we
        // subscribed mid-flight) must not create a pending row.
        if (!key || !pending.has(key)) return null
        return null
      }

      if (e.type === "session.step.failed") {
        // Provisional: keep the step pending with its start metadata. The real
        // end consumes it; an unresolved failure is flushed at dispose.
        if (!key || completed.has(key)) return null
        const held = pending.get(key) || heldFrom(data)
        held.finish = str(data.finish) || "failed"
        pending.set(key, held)
        return null
      }

      if (e.type === "session.step.ended") {
        const held = pending.get(key) || completed.get(key) || (key ? heldFrom(data) : null)
        if (!key || !held) return null
        pending.delete(key)
        held.terminal = true
        rememberCompleted(key, held)
        return buildRow(held, { finish: data.finish, cost: data.cost, tokens: data.tokens, completed: e.created }, now())
      }

      return null
    },

    flush(options = {}) {
      const rows = []
      const sessionID = str(options.sessionID)
      for (const [key, held] of pending) {
        if (sessionID && held.sessionID !== sessionID) continue
        if (options.completeOnly && held.finish === null) continue
        pending.delete(key)
        // A step that never started is not a row (mid-flight subscription).
        if (!held.sessionID || !held.messageID) continue
        // Anything flushed here is the last word for that step: the subscriber
        // is going away, so the row is final. The writer claims the key after
        // the append resolves.
        rows.push(buildRow(held, null, now()))
      }
      return rows
    },

    pendingCount() {
      return pending.size
    },
  }
}
