// Build a receipt row from an OpenCode `message.updated` payload.
//
// Why this module exists: the original plugin listened for
// `session.step.started` / `session.step.ended`. Those events are not emitted by
// this harness - the working local plugin subscribes to message.updated,
// message.part.updated, session.created, session.idle and session.updated, and
// nothing else. So the receipt path was dead twice: a broken file path AND
// event names that never fire.
//
// It is also why this is a separate, testable file. The mapping from an event
// payload to a receipt row is the part that was wrong, and it is the part that
// can be asserted without a harness running.
//
// Receipts are metadata only: model, provider, agent, token counts, cost,
// latency. Never a prompt body, never a secret, never personal data.

const MAX_SEEN = 4096;

/** Fields we read defensively: the shape varies by harness version, and a
 *  missing field must degrade to null/0 rather than throw or invent a value. */
export function rowFrom(info, sessionID, now = Date.now()) {
  if (!info || typeof info !== "object") return null;
  // only assistant messages are model steps; user/system messages cost nothing
  if (info.role !== "assistant") return null;

  const t = info.tokens || {};
  const cache = t.cache || {};
  const time = info.time || {};
  const started = typeof time.created === "number" ? time.created : null;
  const completed = typeof time.completed === "number" ? time.completed : null;

  const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : 0);

  return {
    ts: new Date(now).toISOString(),
    source: "opencode-plugin",
    sessionID: sessionID || info.sessionID || null,
    messageID: info.id || null,
    providerID: info.providerID || null,
    modelID: info.modelID || null,
    variant: null,
    agent: info.mode || info.agent || null,
    finish: info.finish || null,
    tokens: {
      input: num(t.input),
      output: num(t.output),
      reasoning: num(t.reasoning),
      cache_read: num(cache.read),
      cache_write: num(cache.write),
    },
    cost_usd: num(info.cost),
    latency_ms: started !== null && completed !== null ? completed - started : null,
  };
}

/** True when this payload looks final: either a completion timestamp or a
 *  token count is present. Used to decide write-now versus hold-and-flush.
 *  Role is checked here too: a user message can carry a token count, and it is
 *  not a model step. */
export function isFinal(info) {
  if (!info || typeof info !== "object") return false;
  if (info.role !== "assistant") return false;
  const completed = info.time && typeof info.time.completed === "number";
  const t = info.tokens;
  const hasTokens = t && (num(t.input) > 0 || num(t.output) > 0);
  return Boolean(completed || hasTokens);
}

function num(v) {
  return typeof v === "number" && Number.isFinite(v) ? v : 0;
}

/** Bounded dedupe set: a long session must not grow without limit. */
export function makeSeen() {
  const set = new Set();
  return {
    has: (k) => set.has(k),
    add(k) {
      set.add(k);
      if (set.size > MAX_SEEN) set.delete(set.values().next().value);
    },
    get size() {
      return set.size;
    },
  };
}
