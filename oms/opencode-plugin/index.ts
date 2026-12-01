import { Plugin } from "@opencode/plugin"
import { appendFile, mkdir, readFile } from "node:fs/promises"
import { homedir } from "node:os"
import { dirname, isAbsolute, join } from "node:path"
import { makeRowWriter, sharedCollector } from "./receipt_row.mjs"

// Starlight receipts plugin (OmS L3 auto-capture).
//
// HISTORY, because every bug here was silent and each cost real time:
//
// 1. Path. The default was cwd-relative, so every session wrote its own ledger
//    and the fleet ledger stayed empty. mkdir also used
//    path.substring(0, lastIndexOf("/")), which returns "" for a backslash path
//    on Windows; mkdir("") threw and the catch swallowed every row. The fallback
//    is now the fleet ledger directory, ~/.starlight/harness/receipts.
//
// 2. Events, twice. The first subscription used `session.step.started` /
//    `session.step.ended` on a build that did not emit them. It was then moved
//    to `message.updated` + `session.idle`, which was true on 2026-11-28 and
//    false from 2026-11-29 on: OpenCode v2.2.5 publishes `session.step.*` and
//    `session.execution.*`. Rows stopped at 2026-11-29 04:16 while runs
//    continued, and nothing noticed. The mapping now matches v2.2.5 and lives in
//    receipt_row.mjs so it can be unit-tested without a harness running.
//
// One row per completed assistant step, keyed by sessionID + assistantMessageID.
// Steps are flushed on `session.execution.succeeded` and on dispose, but only the
// ones that already carry a completion signal: `session.step.ended` can arrive
// after `session.execution.succeeded` for the same step, and a row written with
// every field null would claim the key and suppress the real row when it lands.
//
// Kill switch: STARLIGHT_RECEIPTS=0. Debug mirror: STARLIGHT_RECEIPT_DEBUG=1.
// Paths: STARLIGHT_RECEIPTS_PATH / STARLIGHT_RECEIPT_DEBUG_PATH override.

const RECEIPTS_DIR = join(homedir(), ".starlight", "harness", "receipts")

function resolvePath(envValue: string | undefined, fallback: string): string {
  const raw = envValue || join(RECEIPTS_DIR, fallback)
  return isAbsolute(raw) ? raw : join(RECEIPTS_DIR, raw)
}

const RECEIPTS_PATH = resolvePath(process.env.STARLIGHT_RECEIPTS_PATH, "opencode.jsonl")
const RAW_PATH = resolvePath(process.env.STARLIGHT_RECEIPT_DEBUG_PATH, "opencode_events_raw.jsonl")

async function safeAppend(path: string, line: string): Promise<boolean> {
  try {
    await mkdir(dirname(path), { recursive: true })
    await appendFile(path, line + "\n", "utf8")
    return true
  } catch {
    // telemetry must never break the harness
    return false
  }
}

// This harness loads the same plugin entrypoint twice per cycle (two successful
// "loading plugin" lines, milliseconds apart) and disposes instances in an order
// that made a setup-time "I am the only writer" flag either stealable or stuck.
// Two subscriptions wrote every row twice on 2026-12-01, and a stuck flag later
// wrote nothing. Dedupe on the row key instead, in a Set shared through
// globalThis + Symbol.for so both instances see the same keys without either one
// owning the ledger. A key already on disk or already written this run is skipped.
const SEEN = Symbol.for("starlight.receipts.written")
const MAX_SEEN = 8192

export default Plugin.define({
  id: "starlight-receipts",
  async setup(ctx) {
    if (process.env.STARLIGHT_RECEIPTS === "0") return

    const scope = globalThis as Record<symbol, unknown>
    const written = (scope[SEEN] as Set<string> | undefined) ?? new Set<string>()
    scope[SEEN] = written

    const controller = new AbortController()
    const debug = process.env.STARLIGHT_RECEIPT_DEBUG === "1"
    // Both plugin instances share one collector through globalThis. The instance
    // that only sees a step end can then use the start metadata the other one
    // captured; with a single instance the slot is just an ordinary collector.
    const collector = sharedCollector(globalThis)

    const writer = makeRowWriter({
      written,
      append: (row: any) => safeAppend(RECEIPTS_PATH, JSON.stringify(row)),
    })

    async function emit(rows: any[]) {
      for (const row of rows) await writer.write(row)
    }

    // Seed from the ledger so a restart or a second instance does not rewrite
    // steps that are already on disk.
    try {
      const text = await readFile(RECEIPTS_PATH, "utf8")
      for (const line of text.trim().split("\n").slice(-MAX_SEEN)) {
        try {
          const row = JSON.parse(line)
          if (row && row.sessionID && row.messageID) written.add(`${row.sessionID}|${row.messageID}`)
        } catch {
          // a torn or foreign line is not a row
        }
      }
    } catch {
      // no ledger yet
    }

    void (async () => {
      try {
        for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
          try {
            if (debug) {
              await safeAppend(RAW_PATH, JSON.stringify(event).slice(0, 2600))
            }
            const row = collector.feed(event)
            if (row) await emit([row])
            const type = (event as any).type
            if (type === "session.execution.succeeded") {
              // Flush only the session that succeeded. An unrelated session's
              // completion must not flush (and then suppress) this session's
              // still-coming, fully metered step.
              const sessionID = (event as any).data?.sessionID
              await emit(collector.flush({ completeOnly: true, sessionID }))
            }
          } catch {
            // per-event errors are swallowed; telemetry must never throw
          }
        }
      } catch {
        // subscription errors (shutdown) are fatal only to telemetry
      }
    })()

    return async () => {
      controller.abort()
      // A reload disposes this instance after the next one is already running.
      // Flush only steps that had already failed; a step still in flight will be
      // completed by whoever is writing now, and a half row here would claim that
      // key and suppress the real one.
      await emit(collector.flush({ completeOnly: true }))
    }
  },
})
