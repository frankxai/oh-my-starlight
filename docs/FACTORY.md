# The Factory

How capability is distributed across three harnesses, what each factory costs,
and how to activate one. Measured, not asserted; every number here has a command
beside it.

    python oms/audit_slim_presets.py     # live preset health
    python oms/verify.py                 # package gate

## 1. The one rule

**Do not duplicate a capability into a harness that reaches it worse. Route to
the harness that already holds the credential.**

Codex holds the connector estate. Claude Code holds the design and craft packs
plus a live Figma session. OpenCode holds orchestration, local execution, the
eval battery and the receipt plane. Duplicating all three into all three triples
the context cost and fixes nothing.

| | Codex | Claude Code | OpenCode |
|---|---|---|---|
| MCP servers | 31 | 9 + claude.ai connectors | 16 configured, 10 live |
| Plugins | 119 | 20 | 3 |
| Skills reachable | own set | 424 | 827 across five roots |
| Figma | curated plugin | connector, 23 uses | needs token |
| v0 | yes | yes | wired, key present |
| Google Drive / Gmail / Calendar | yes | connector | no, route to Codex |
| Cloudflare | 5 MCPs | via plugins | docs + agents + account ops |
| Native image gen | yes | yes | yes, via Vercel gateway |
| Native video gen | no | no | no |

## 2. Token economy

The dominant cost on this machine is not tokens spent thinking. It is tokens
spent *describing tools the turn will never use*.

Measured 2026-11-28: **827 distinct skill names** resolve across five roots
(`~/.config/opencode/skills`, `skills-library`, `~/.agents/skills`,
`~/.claude/skills`, and the two plugin-shipped dirs in the npm cache). Every
preset set `orchestrator.skills = ["*"]`, so all 827 descriptions entered the
window on every turn, in all 12 presets. That is 12 independent instances of the
same defect, and it cost money on every call rather than once.

The fix is role-scoping, not deletion. The orchestrator now loads six skills
(`skill-router`, `writing-plans`, `dispatching-parallel-agents`,
`verification-planning`, `pstack-principles`, `todo-discipline`) because its job
is to decide and dispatch, never to implement. Specialists keep 1-3 skills each,
chosen for the job in front of them.

Second economy: **model tiering by task class.** Mechanical work runs on flash
models; judgement runs on the strongest available. The presets already encode
this. `cf-software-factory` puts deepseek-v4.1-flash-1017 on build and kimi-k3.1-pro
on review, which is the correct split: cheap hands, expensive eyes.

Third: **MCP surface, and the correction to my own first advice.** An earlier
draft of this document said to drop `cloudflare` (3053 tools) and `railway` (113)
to save context. That was wrong for this harness. The config migrated to
`mcp.servers.<name>` with a `codemode` flag on every entry, and under codemode a
server's tools are reachable through `search` while its schemas stay out of the
prompt. A 3053-tool server costs roughly one line, not 3053 schemas.

So the model is: **configure everything, park what should not run, reach the rest
on demand.** Three independent switches:

| Switch | Meaning | When |
|---|---|---|
| `codemode: true` | reachable via search, near-zero resident cost | the default for everything |
| `disabled: true` | not loaded at all | would fail auth, costs money idle, or exposes something a role should not have |
| `agents.*.mcps` | which servers one agent may see | a role must not reach it at all |

Measured 2026-11-28: 16 servers configured, 10 live, 0 live without codemode.
There is no reason to delete a server to save context; deleting loses capability
and saves almost nothing. `oms/capability.py` and `/cap` operate the switches.

## 3. The three factories

| Preset | Outcome | Cheap lane | Expensive lane |
|---|---|---|---|
| `cf-software-factory` | shipped code | deepseek-v4.1-flash-1017 (CF) | kimi-k3.1-pro oracle |
| `webdesign-factory` | a surface | deepseek flash fixer | glm-5.3 designer, kimi oracle |
| `content-factory` | published prose | deepseek-v4.1-flash-fast | kimi oracle |

What distinguishes them is not the model names. It is **which skills the
specialists carry**. A content factory whose fixer carries `test-driven-development`
is a software factory with a different price tag.

## 4. Activation

Two commands.

- **`/factory`** runs one bounded cycle in the current preset: read state, name
  one outcome and its done-when command, dispatch lanes with owners and scopes,
  reconcile, verify once through `verifier`, close with made / verified /
  proposed. It refuses to dispatch work whose done-when is not a command.
- **`/factory-switch <preset>`** proves the target preset clean, then activates
  it. The harness reads the preset at start, so a switch is only real after a
  restart. The command says so rather than implying otherwise.

The agents that do the work are defined at top level in
`oh-my-opencode-slim.json` and are therefore live under every preset:
`verifier`, `scout`, `copy`, `prd`, `slicer`, `design-critic`, `content-editor`,
plus the five preset roles `orchestrator`, `oracle`, `explorer`, `designer`,
`fixer`.

`verifier` is the maker-checker instrument. It is not a review step to skip when
the work looks fine; a change verified by its author is unverified.

## 5. Which MCP, when, and why

| Need | Reach for | Why not the alternative |
|---|---|---|
| Prompt to component | `v0` | Faster than describing a design system to a code model |
| Design file to code | `figma` (blocked: no token) | Penny-perfect spacing beats reverse-engineering a screenshot |
| Account operations, bindings, builds | `cloudflare` | `cf-cli` and `wrangler` cover the same surface with fewer injected tools; use them unless you need live account queries |
| Visual QA, live browser | `browseros-neo` | Playwright is fine locally; a real signed-in browser is not replaceable |
| Library and framework truth | `context7` | Training memory is stale by definition |
| Repo state, PRs, issues | `gh` CLI | Already installed, no injection cost |
| Image generation | `experimental_image_generate` | Native, no MCP detour, 7+ models on the Vercel gateway |
| Video | HyperFrames first | Composition and render, not generation: repeatable and cheap |

Higgsfield stays gated behind `/hf-plan` per the estate contract. Video
*generation* has no native path in this harness; treating a composition pipeline
as a generation pipeline is the mistake to avoid.

## 6. The loop, and what is actually measured

`fleet/routing.schema.json` is the source of truth. The flywheel:

    measure (battery) -> remember (memory cards) -> propose (weekly routing diff)
    -> human approves -> schema changes -> oms-routed preset regenerates

**State 2026-11-28: the loop is closed end to end.** History, because the shape
of the failure matters:

- Receipts were dead, twice over, and both failures were silent. First the path:
  a cwd-relative default scattered one ledger per session, and `mkdir` used an
  expression returning `""` for Windows backslash paths, throwing into a bare
  `catch`. Then the events: the plugin listened for `session.step.started` and
  `session.step.ended`, which **this harness never emits**. The working local
  plugin subscribes to `message.updated`, `message.part.updated`,
  `session.created`, `session.idle` and `session.updated` and nothing else. It
  now derives one row per assistant message from `message.updated` and flushes
  on `session.idle`, with the mapping in `receipt_row.mjs` and asserted by
  `receipt_row_selftest.mjs`.
- Third, an install failure that hid both: `opencode.json` pointed at
  `repos/oh-my-starlight/oms/opencode-plugin`, a branch-specific checkout. The
  fix lived on an unmerged branch, so the running copy was still broken after a
  restart. The plugin now installs to `~/.starlight/oms-receipts-plugin` via
  `oms/install_plugin.py`, and `verify.py` fails if the installed copy still has
  the old path or the old event names.
- The schema reached nothing. `gen_omo_config.py` wrote `~/.omo/omo.jsonc` while
  the harness read `~/.config/opencode/oh-my-opencode-slim.json`. Fixed by
  `fleet/gen_slim_preset.py`, which derives one canonical preset, `oms-routed`,
  from the schema. It does not touch the hand-tuned presets, because their cost
  tiers are deliberate and a single mapping would flatten them.
- The battery only covered code. It now covers design and content with four
  deterministic checkers, 22 tasks to 26.

You can watch it work: edit `task_classes.hard-reasoning.primary`, run
`python oms/verify.py`, and it fails with "schema -> preset in sync". Run
`python fleet/gen_slim_preset.py --write` and it passes. That is the steering
wheel, and it is gated.

Still absent: the battery has to actually be *run* against models to produce
grades, and `weekly_routing_review.py` still reads one ledger rather than three
harnesses. Those are runtime chores, not missing wiring.

## 7. Open items

| Item | Blocker | Owner |
|---|---|---|
| Receipts accumulating | Restart required; plugin fix ships in the next session | Frank restarts |
| Run the 26-task battery | Needs a model run to produce grades; nothing auto-schedules it | Next session |
| Figma | No `FIGMA_TOKEN` on this machine | Frank signs in once, then flip `disabled` |
| Google Drive / Docs / Sheets | OAuth; Codex already holds it | Route to Codex, do not re-wire |
| Cross-harness receipts | `weekly_routing_review.py` reads one ledger | Adapters exist for claude/codex/grok but are not wired |
| browseros-neo, v0, figma parked | Harness disables servers that fail to connect at start | `/cap on <name>` when the app or token is live |

## 7. Capability layering, as built

Four independent layers, verified against `oh-my-opencode-slim.schema.json`.

**L1 codemode, on every server.** Reachable through `search`, schemas not
resident. A 3053-tool server costs about a line. This is why nothing is deleted.

**L2 disabled, the parking brake.** Not started at all. Six or seven parked is
healthy. Park for: auth not done, a local process you do not want idle, or
something a role must never hold.

**L3 per-agent scope** via `agents.<name>.mcps` and `presets.<p>.agents.<name>.mcps`.
Measured scopes now live:

| Role | Servers |
|---|---|
| verifier, scout | context7, starlight-fleet-v4, starlight-tool-plane |
| design-critic | refero, context7 |
| oracle | context7, starlight-fleet-v4 |
| explorer | context7, starlight-fleet-v4, starlight-tool-plane |
| designer | refero, context7, figma, browseros-neo, v0 |
| fixer | context7, cloudflare-docs, cloudflare-agents |
| copy, content-editor, prd, slicer | none |

The **orchestrator is not scoped** and must not be: it is the main session, so a
scope there strips tools from the primary agent. It inherits everything.

**L4 preset bundles.** Because `mcps` is also valid per preset, switching preset
switches the tool surface per role. That is task-level activation without
touching global config.

Operated by `oms/capability.py` (and `/cap`) for L1 and L2, and
`oms/scope_capabilities.py` for L3 and L4. Both dry-run by default, both validate
names against `mcp.servers`, and `verify.py` fails if any scope names a server
that does not exist. An unmatched name is the dangerous case: the role looks
scoped and the capability silently never loads.

## 8. What not to do

- Do not mirror Codex's 32 MCPs here. Injection cost exceeds the return.
- Do not add skills to the orchestrator. It dispatches; it does not implement.
- Do not trust a receipt table you have not seen append a row.
- Do not activate a preset the audit has not proved clean.
- Do not let the author verify the work. `verifier` exists for that reason.
