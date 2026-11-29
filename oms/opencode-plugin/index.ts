import { Plugin } from "@opencode/plugin"
import { appendFile, mkdir } from "node:fs/promises"
import { homedir } from "node:os"
import { dirname, isAbsolute, join } from "node:path"
import { rowFrom, isFinal, makeSeen } from "./receipt_row.mjs"

// Starlight receipts plugin (OmS L3 auto-capture).
//
// HISTORY, because both bugs here were silent and both cost real time:
//
// 1. Path. The default was cwd-relative, so every session wrote its own ledger
//    and the fleet ledger stayed empty. mkdir also used
//    path.substring(0, lastIndexOf("/")), which returns "" for a backslash path
//    on Windows; mkdir("") threw and the catch swallowed every row.
//
// 2. Events. This plugin listened for `session.step.started` / `session.step.ended`.
//    This harness does not emit them. The working local plugin subscribes to
//    message.updated, message.part.updated, session.created, session.idle and
//    session.updated - and nothing else. So even with the path fixed, no receipt
//    would ever have been written.
//
// It now derives one row per assistant message from `message.updated`, and
// flushes anything still pending on `session.idle`. The mapping lives in
// receipt_row.mjs so it can be unit-tested without a harness running.
//
// Kill switch: STARLIGHT_RECEIPTS=0. Debug mirror: STARLIGHT_RECEIPT_DEBUG=1.
// Paths: STARLIGHT_RECEIPTS_PATH / STARLIGHT_RECEIPT_DEBUG_PATH override.

const RECEIPTS_DIR = join(homedir(), ".starlight", "receipts")

function resolvePath(envValue: string | undefined, fallback: string): string {
  const raw = envValue || join(RECEIPTS_DIR, fallback)
  return isAbsolute(raw) ? raw : join(RECEIPTS_DIR, raw)
}

const RECEIPTS_PATH = resolvePath(process.env.STARLIGHT_RECEIPTS_PATH, "opencode.jsonl")
const RAW_PATH = resolvePath(process.env.STARLIGHT_RECEIPT_DEBUG_PATH, "opencode_events_raw.jsonl")

async function safeAppend(path: string, line: string) {
  try {
    await mkdir(dirname(path), { recursive: true })
    await appendFile(path, line + "\n", "utf8")
  } catch {
    // telemetry must never break the harness
  }
}

export default Plugin.define({
  id: "starlight-receipts",
  async setup(ctx) {
    if (process.env.STARLIGHT_RECEIPTS === "0") return

    const controller = new AbortController()
    const debug = process.env.STARLIGHT_RECEIPT_DEBUG === "1"
    const written = makeSeen()
    // messageID -> { row, sessionID }: seen but not yet final
    const pending = new Map<string, { row: any; sessionID: string | null }>()

    async function emit(row: any) {
      if (!row || !row.messageID) return
      if (written.has(row.messageID)) return
      written.add(row.messageID)
      await safeAppend(RECEIPTS_PATH, JSON.stringify(row))
    }

    async function flushSession(sessionID: string | null) {
      for (const [id, held] of pending) {
        if (sessionID && held.sessionID !== sessionID) continue
        pending.delete(id)
        await emit(held.row)
      }
    }

    void (async () => {
      try {
        for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
          try {
            if (debug) {
              await safeAppend(RAW_PATH, JSON.stringify(event).slice(0, 2600))
            }
            const type = (event as any).type
            const props = (event as any).properties || (event as any).data || {}

            if (type === "message.updated") {
              const info = props.info || {}
              const row = rowFrom(info, info.sessionID || props.sessionID)
              if (!row) continue
              if (isFinal(info)) {
                pending.delete(row.messageID)
                await emit(row)
              } else if (row.messageID) {
                pending.set(row.messageID, { row, sessionID: row.sessionID })
              }
            } else if (type === "session.idle") {
              await flushSession(props.sessionID || null)
            }
          } catch {
            // per-event errors are swallowed; telemetry must never throw
          }
        }
      } catch {
        // subscription errors (shutdown) are fatal only to telemetry
      }
    })()

    return () => controller.abort()
  },
})
