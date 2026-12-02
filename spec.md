# raindrop-cli specification

The contract for `rd`, a stdlib-only command-line client for Raindrop.io. This
document defines behavior that callers (humans and scripts) may rely on. The
API-side reference (endpoints, fields, quirks) lives in `AGENTS.md`; this file
covers the CLI contract.

Version: see `VERSION`. Status: `0.7.1`. Raindrop is the primary backend;
Pinboard support (`rd pinboard`) and a two-way additive `rd sync` between the two
services landed in 0.2.0 and 0.3.0.

## Goals

- A fast, dependency-free CLI for the Raindrop.io API surface a single user
  needs day to day: raindrops, collections, tags, highlights, and the
  account-level endpoints (user, stats, filters, suggestions, dedup, export,
  backups).
- Dual output: designed ANSI for humans, `--json` for scripts and AI agents.
- Correct, resilient HTTP: timeouts, typed errors carrying the API's message,
  rate-limit and 5xx retry with backoff.
- No third-party runtime dependencies.

## Non-goals (this version)

- OAuth2 login flow and token refresh, retired 2026-09 (Brandon): the
  non-expiring test token is the standing auth model and the refresh machinery
  is moot. Secret Service storage was declined for the same reason (it would
  also break the zero-dependency stance).
- Collaboration/sharing endpoints and destructive `PUT /user` changes.
- A TUI or a config-profile system. (Shell completion shipped in 0.5.0 and is no
  longer a non-goal; it is generated from the parser, so it adds no dependency
  and nothing to maintain by hand.)
- Sync delete propagation and conflict resolution (they need a persistent sync
  manifest; Pinboard deletes are permanent, so the additive-only design stands).

## Authentication

The token is resolved by `config.resolve_token()` in this order; first hit wins:

1. `RAINDROP_TOKEN` environment variable.
2. `RAINDROP_TEST_TOKEN` environment variable (back-compat alias).
3. `token` key in `$XDG_CONFIG_HOME/raindrop-cli/config.toml`
   (default `~/.config/raindrop-cli/config.toml`).
4. `RAINDROP_TOKEN` / `RAINDROP_TEST_TOKEN` in a `.env` file: `./.env` first,
   then `$XDG_CONFIG_HOME/raindrop-cli/.env`, then the pre-rename
   `$XDG_CONFIG_HOME/rd-cli/.env`.

Real environment variables always win over `.env` (the reader is
non-clobbering). `rd config set-token <token>` writes the config file with
`0600` permissions. If no token is found, the CLI exits `1` with a message
pointing at the integrations page. Commands that do not touch the network
(`rd config *`) never require a token.

**Pre-rename config fallback.** The package was `rd-cli` until the September
2026 rename, which shipped without a migration. When
`$XDG_CONFIG_HOME/raindrop-cli/config.toml` does not exist, the old
`$XDG_CONFIG_HOME/rd-cli/config.toml` is read as a fallback (and the old
`.env` is the last `.env` candidate). Writes always go to the current path and
preserve every key they read, so the first `rd config set-*` repatriates the
legacy file wholesale. `rd config path` prints the file actually in effect.

The **Pinboard** commands (`rd pinboard *`) and `rd sync` additionally need a
Pinboard token, resolved the same way by `config.resolve_pinboard_token()`:
`PINBOARD_TOKEN` / `PINBOARD_API_TOKEN` env, then `pinboard_token` in
`config.toml`, then `.env`. `rd config set-pinboard-token <token>` writes it.
Both tokens coexist in one `config.toml`, and `rd config show` masks each.

## Output contract

### Human mode (default, no `--json`)

Rendered to stdout with ANSI colour **only** when: stdout is a TTY, `NO_COLOR`
is unset, and `--no-color` was not passed. When any of those fail, output is
plain text (safe to pipe). Colour is presentation only; the plain text carries
all information. Layout, wording, and colour are **not** part of the stable
contract and may change between versions. Do not parse human output; use
`--json`.

### JSON mode (`--json`)

`--json` may appear before or after the subcommand. Output is a single
UTF-8 JSON document (indented) on stdout, and nothing else. Shapes:

- List commands emit the raw array of API objects (e.g. `list`, `tags list`,
  `highlights list`).
- Single-object commands emit the object (`view`, `add`, `edit`,
  `collections view`).
- Boolean-result commands emit `{"result": <bool>}` (`rm`, `collections rm`,
  `tags rm`, ...).
- `rd sync` emits the plan document (`to_pinboard`, `to_raindrop`, `merges`,
  `rd_dupes`, `pb_dupes`) under `--dry-run`, and the applied counts
  (`added_pinboard`, `added_raindrop`, `merged`) on a real run. It is the only
  document either way; the human plan lines never precede it.
- Errors emit `{"error": "<message>"}` on stdout and still exit non-zero. This
  includes the command-level guards and confirmation refusals, not only API
  errors: a parsing script never meets an empty stdout on a handled failure.
- A missing object exits non-zero in JSON mode like the human mode
  (`rd view --json <dead-id>` emits `{}` and exits 1, as `pb get` already did).
- Two commands are carved out because their product is not data. `export
  --json` requires `-o` and emits a `{"path", "bytes", "format"}` document for
  the written file (the export payload itself is raw bytes). `completion
  --json` refuses with an error document (a completion script is shell code).
- `rd` with no subcommand prints the help text in both modes.

JSON objects are passed through from the API unchanged. Per Raindrop's docs,
responses may contain undocumented fields; do not rely on fields not listed in
`AGENTS.md`.

## Commands

Raindrop verbs are top-level; other resources are grouped. See `AGENTS.md` for
the full tree and `rd --help` / `rd <group> --help` for flags. Stable command
names and their meaning:

- `list` / `search`: read raindrops (`--all` paginates; `-c/--collection`,
  `-s/--search`, `--sort`, `--page`, `--perpage`, `-n/--nested`, `-d/--detailed`).
- `view <id>`: one raindrop in detail.
- `open <ids...>`: open a raindrop's URL in the browser; `--cache` (alias
  `--permanent`) opens the permanent copy instead (PRO), `--print` emits the
  URL and launches nothing. `--json` resolves and prints without launching.
- `add <url>`: create (auto-parses metadata unless `--no-parse`; default
  collection is Unsorted, `-1`). `--file`/`--stdin` batch-creates many URLs
  from UTF-8 input (invalid UTF-8 fails cleanly before any write); there the
  per-item flags (`--title`, `--tags`, `--excerpt`, `--note`, `--important`)
  are rejected and `--no-parse` applies to the whole batch.
- `edit <id>`: update fields (`--important`/`--not-important` tri-state).
- `rm <ids...>`: move to Trash; `--permanent` deletes for good; `--from
  <collection> [-s search]` removes a whole scope in one batch call.
- `mv <dest> <ids...>`: move raindrops; `--from <src> [-s search]` for scope.
- `tag <ids...> --add/--remove/--clear`: modify tags; `--from` for scope.
- `cover <id> <file>` / `import <file> [--create -c <id>]`.
- `export`: write csv/html/zip to a file (`-o`) or stdout.
- `collections` (adds `reorder`, `cover`, `covers`), `tags`, `highlights`
  groups; `user` (with `set`), `stats`, `filters`, `suggest`, `exists`,
  `backups`, `config` (with `check`), `dupes`, `completion <shell>`.

**id-list vs scope.** `mv`/`rm`/`tag` with explicit ids loop the single-item
endpoints (correct regardless of each item's collection). With `--from` they use
the batch endpoints, which require a real source collection (`0` is unsupported)
and only affect raindrops actually in that scope. Every invocation must supply
either explicit ids or `--from` (never both and never neither). Scope-only
flags (`-s/--search`, `-n/--nested`) are rejected in id mode, `--permanent` on
`rm` is rejected in `--from` scope mode, and an explicitly blank or
whitespace-only `-s/--search` is rejected before any count or write rather than
broadening to the whole collection (omit `-s` for an unfiltered collection-wide
scope).

**`--dry-run`** (global) logs the method and payload of every write to stderr
and makes no API call; reads still run, so a plan can be built safely first.

**Confirmation.** Destructive operations whose blast radius is unbounded
(scope mode `rm`/`mv`/`tag --clear`) or irreversible (`rm --permanent`,
`tag <id> --clear`, `collections rm`, `collections empty-trash`, `tags rm`)
prompt on stderr first; everything else runs unprompted (removing by id to
Trash is recoverable, appending tags is additive). `-y`/`--yes` pre-answers
every prompt and `RD_ASSUME_YES=1` does the same for scripts and cron;
`--dry-run` bypasses prompts entirely because it writes nothing. A
non-interactive stdin refuses rather than prompting: blocking would hang a
script and defaulting to yes would delete data nobody agreed to.

Back-compat aliases `c-list`, `c-add`, `c-rm`, `t-list`, `t-rm`, `h-list`,
`h-add`, `h-rm` remain valid and behave as their grouped equivalents.

**Pinboard (`rd pinboard`, alias `pb`).** A second bookmarking backend with its
own flat model: bookmarks are addressed by **URL** (no numeric ids, no
collections), organized by tags, with `toread`/`shared` flags and separate
notes. Stable commands: `list`, `get <url>`, `add <url>`, `rm <url>`,
`edit <url>`, `tag <url>`, `suggest <url>`, `tags list|rename|rm`,
`notes list|view`. `rm` is permanent (Pinboard has no trash); `edit`/`tag` are a
read-modify-write because Pinboard has no update endpoint. Pinboard's rate limit
(~1 request / 3s) is paced automatically.

**`rd sync`.** Two-way **additive** sync between Raindrop and Pinboard: matches
by normalized URL (the dedup key), adds and merges but never deletes, and encodes
the model gap reversibly in tags (collection ↔ slug tag, `toread`, `important`).
Scope with `--direction {both,to-pinboard,to-raindrop}` and
`--collection`/`--rd-tag`/`--pb-tag`; scope limits what is written while matching
uses the full sets (no re-import of an out-of-scope item already on the other
side). `--dry-run` prints the plan. `rd dupes` is the read-only companion
report: URLs saved more than once within either service, with ids and titles.
Delete propagation and conflict resolution are out of scope for this version.

## Error and retry behavior

- HTTP `401`/`403` → `AuthError`; `404` → `NotFoundError`; `429` → `RateLimitError`
  after retries are exhausted; other non-2xx → `APIError`. All carry the API's
  `errorMessage` when present.
- `429` retries honor `Retry-After` (integer seconds or an HTTP-date) and
  `X-RateLimit-Reset` (capped at 60s) on both backends; `5xx` and transient
  transport errors (timeouts, connection resets, truncated responses) retry
  with exponential backoff. Retries are bounded (`max_retries`, default 3).
  `4xx` other than 429 is never retried.
- A request whose server-side outcome is unknowable is **never** retried on a
  transport failure: creating raindrops (POST) and Pinboard writes fail
  loudly instead, because a timed-out create may have landed and re-sending
  it could double it. A 429/5xx response means the server answered, so those
  still retry.
- Request timeout defaults to 30s.

## Exit codes

| Code | Meaning                                             |
| ---- | --------------------------------------------------- |
| 0    | Success (also: broken pipe, no-args help)           |
| 1    | Handled error (`RaindropError`, or false `result`)  |
| 130  | Interrupted (`KeyboardInterrupt`)                   |
| 2    | argparse usage error (bad flags/args)               |

## Compatibility

- Requires Python 3.11+ (`tomllib`).
- Talks to Raindrop REST API v1 at `https://api.raindrop.io/rest/v1`.
- `VERSION` is the single source of truth; `pyproject.toml` and
  `rd_cli.__version__` derive from it.
