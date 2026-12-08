# Offline LLM Workstation

Run local models on a Mac Studio (M1 Ultra, 128 GB) in unattended coding loops on your
repos, steer them from your phone, and plug Claude in as planner/reviewer when you want it,
without depending on it.

```
 phone (Tailscale) ──HTTPS──► Foreman UI/API :7777 ─┐        ntfy / Telegram ◄── notifications
 Claude Code / Desktop ──MCP──► foreman mcp ────────┤
                                                    ▼
                                    Foreman daemon (SQLite queue)
                         plan ─► work (OpenCode/Aider/Claude Code in a git worktree)
                              ─► test (your test command) ─► review ─► needs_review
                                                    │
                                                    ▼
                              LiteLLM gateway :4000  (OpenAI + Anthropic APIs)
                       ┌──────────────┬─────────────┴───────────┬──────────────┐
                 oMLX :8000      llama-server :8080        Claude API     (any other)
                 MLX models        GGUF models             optional
```

## Quick start (on the Mac)

```bash
git clone <this repo> ~/offline-llm-workstation && cd ~/offline-llm-workstation
setup/00-macos-prep.sh            # GPU memory limit 116 GB, no sleep, auto-restart, Tailscale
setup/10-install-tools.sh         # oMLX, llama.cpp, LiteLLM, OpenCode, Aider, Claude Code, Foreman
setup/20-download-models.sh --list
setup/20-download-models.sh default   # Qwen3.6-35B-A3B (worker) + gpt-oss-120b (planner), ~95 GB
setup/30-install-services.sh      # launchd services + tailscale serve; prints your phone URL
scripts/doctor.sh                 # everything green?
uv run --with httpx python scripts/bench.py local-worker local-planner   # your real speeds
```

After `20-download-models.sh`, run `curl -s localhost:8000/v1/models | jq` and make sure
the `model:` names in `config/litellm.yaml` match what oMLX reports.

On your phone: install **Tailscale** and **ntfy**, subscribe to the `NTFY_TOPIC` from
`~/.config/foreman/env`, open the URL that `30-install-services.sh` printed, and
"Add to Home Screen".

## Give it work

```bash
foreman add ~/code/my-game "Add pause menu" \
  "Add a pause menu on Esc with Resume and Quit. Game loop must freeze while paused." \
  --test "npm test"
foreman list
foreman show 1
foreman back 1 "Also pause the audio"      # send it back with feedback
foreman approve 1 --merge                  # merge the branch into main
```

Or from the phone UI, Telegram (`/new ~/code/my-game | Add pause menu | ... | npm test`),
or from Claude (below). Every task runs on its own branch `foreman/<id>-...` in a worktree
under `~/foreman/work`; your main branch only changes when you approve with merge.

### Epics: big goals, run overnight

```bash
foreman epic add ~/code/my-game "Inventory system" @inventory-brief.md --test "npm test"
foreman epic list          # progress: 3/7 tasks done
foreman epic approve 1     # merges foreman/epic-1 into main
```

The architect role splits the goal into a task graph. Tasks run in dependency order; each
approved task merges into `foreman/epic-<id>` automatically, so the next task builds on it.
Your main branch changes only when you approve the epic.

### What makes it smarter over time

- **Escalation ladder** (`escalation:` in foreman.yaml): 2 attempts on the fast worker, then
  Qwen3-Coder-Next, then (only if `allow_cloud: true`) Claude, before a human is paged.
- **Repo memory:** put an `AGENTS.md` in each repo (commands, architecture, rules). Foreman
  also writes lessons from every finished task to `~/foreman/memory/<repo>.md` and feeds
  both into every prompt.
- **Visual checks for games/UI:** give a task `screenshot_cmd` (writes a PNG to
  `$FOREMAN_SHOT`, e.g. a Playwright script or a headless Godot scene) and `visual_expect`;
  a vision model (Qwen4-35B-A3B) must pass the screenshot before review.

**Write tasks the way you'd brief a contractor:** one outcome per task, a test command that
proves it, and constraints. Local models do best on well-scoped tasks; use Claude (or
yourself) to split a big feature into a queue of small ones.

## Claude, without lock-in

| Want | How |
|---|---|
| Claude manages the local fleet | `claude mcp add foreman -- foreman mcp` then ask Claude Code: "split this feature into tasks and queue them for the local models, then review what comes back" |
| Claude plans/reviews inside the loop | put `ANTHROPIC_API_KEY` in `~/.config/foreman/env`, set `roles.planner: claude-planner` (and/or reviewer) in `config/foreman.yaml`. Falls back to local if Claude is unavailable. |
| Claude Code's UI on local models | `scripts/claude-local.sh` (routes to the gateway's Anthropic endpoint; nothing leaves the Mac) |
| Swap anything | Everything speaks OpenAI/Anthropic HTTP through LiteLLM. Change a line in `config/litellm.yaml`. |

## Choosing a harness

`config/foreman.yaml → harness:`

- `opencode` (default): solid agent, ~10K-token tool prompt, which matters on M1 prefill.
- `aider`: git-native pair programmer; great for small precise edits.
- `claude-code`: Claude Code headless on local models; strongest tooling, ~25K-token prompt.
- `builtin`: no external tool; the model returns a diff. Good for tiny repos and testing.

## Files

```
config/models.yaml       model catalog + memory profiles (edit repo ids here)
config/litellm.yaml      gateway: role aliases -> backends, Claude fallbacks
config/foreman.yaml      roles, harness, loop budgets, notifications
config/opencode.json     OpenCode provider pointing at the gateway
foreman/                 the orchestrator (Python): queue, loop, API+UI, MCP, Telegram
setup/                   00 macOS prep, 10 tools, 20 models, 30 services
scripts/                 doctor, bench, claude-local, with-env
```

## Tests

```bash
cd foreman && uv run --extra dev pytest -q   # full loop with a scripted fake model
```
