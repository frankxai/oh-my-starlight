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
//   session.step.failed   -> marks the held step as failed, flushed later
//
// Keying: the wire payload identifies a step by `sessionID` + `assistantMessageID`
// and carries no step ID. The durable `seq` differs between the started and ended
// event of the same step, so it cannot key the pair. `sessionID:assistantMessageID`
// is therefore the key, which makes a repeated ended event a no-op.
//
// Pure module: no fs, no process, no clock except the injected `now`. The mapping
// is asserted in receipt_row.test.mjs without a harness running.
//
// Receipts are metadata only: model, provider, agent, token counts, cost,
// latency. Never a prompt body, never a secret, never personal data.

const MAX_SEEN = 4096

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
  }
}

/**
 * Stateful collector over the step event stream. Pure: no IO, no timers.
 *
 * `feed(event)` returns a row when a step completes and null otherwise.
 * `flush()` returns rows for steps that started but never ended (a failed step,
 * an abandoned run) and clears them.
 */
export function makeCollector({ now = () => Date.now() } = {}) {
  const seen = new Set()
  const pending = new Map()

  const remember = (key) => {
    seen.add(key)
    if (seen.size > MAX_SEEN) seen.delete(seen.values().next().value)
  }

  return {
    feed(event) {
      const e = obj(event)
      if (!e) return null
      const data = obj(e.data) || {}
      const key = stepKey(data)

      if (e.type === "session.step.started") {
        if (!key || seen.has(key)) return null
        pending.set(key, heldFrom(data))
        return null
      }

      if (e.type === "session.step.streamed") {
        // Touch only: a streamed event for a step we never saw start (we
        // subscribed mid-flight) must not create a pending row, or a later flush
        // would emit a row with every field null.
        if (!key || seen.has(key) || !pending.has(key)) return null
        return null
      }

      if (e.type === "session.step.failed") {
        if (!key || seen.has(key)) return null
        const held = pending.get(key) || heldFrom(data)
        held.finish = str(data.finish) || "failed"
        pending.set(key, held)
        return null
      }

      if (e.type === "session.step.ended") {
        if (!key || seen.has(key)) return null
        const held = pending.get(key) || heldFrom(data)
        pending.delete(key)
        remember(key)
        return buildRow(held, { finish: data.finish, cost: data.cost, tokens: data.tokens, completed: e.created }, now())
      }

      return null
    },

    flush(options = {}) {
      const rows = []
      for (const [key, held] of pending) {
        if (options.completeOnly && held.finish === null) continue
        pending.delete(key)
        if (seen.has(key)) continue
        remember(key)
        rows.push(buildRow(held, null, now()))
      }
      return rows
    },

    pendingCount() {
      return pending.size
    },
  }
}
