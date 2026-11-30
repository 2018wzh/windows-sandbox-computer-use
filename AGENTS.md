# Repository instructions

## Product boundary

This repository ships one Windows Sandbox-only skill through two distribution surfaces:

- a skills-only Codex plugin and repo Marketplace;
- the open Agent Skills layout discovered by `npx skills`.

Both surfaces must consume the single canonical skill tree at:

```text
plugins/windows-sandbox-computer-use/skills/windows-sandbox-computer-use/
```

Do not create a second skill copy, generic RDP backend, legacy Sandbox window backend, compatibility layer, credential path, or silent fallback.

## Runtime architecture

```text
Node session -> Python adapter -> wsb (lifecycle, exec, ip, share)
                              -> ironrdp-agent >= 0.1.1 -> SandboxCore gRPC -> IronRDP NamedPipe
```

Native start, list, stop, guest commands, IP queries and scoped sharing use `wsb`
directly and need no RDP session. Startup XML must keep clipboard, audio, video, and
printer redirection off; directory mappings belong to `wsb share`. Use command batches
for deterministic work and screenshots for visual decisions. Native exec returns exit
codes only; never fabricate stdout or retry unknown execution outcomes. Keep commands
on the guest and mounted host writes scoped.

Use `wsb share` for scoped directory sharing. Keep read-only as the default. Writable
sharing requires explicit authorization for the exact source and destination.

Headless visual control uses `ironrdp-agent` 0.1.1 or newer (supporting the two-GUID
`TokenUser`+`TokenOwner` SandboxCore gRPC pipe layout for Windows Sandbox `0.8.114.0+`)
over Windows Sandbox's per-user local NamedPipe RDP transport (`\\.\pipe\{VMId}`).
Always run native `wsb list --raw` before IronRDP Sandbox operations to activate
`WindowsSandboxServer` and confirm the selected running Sandbox ID. Never open or
automate the host `WindowsSandboxClient` window.

## Change requirements

- Use the persistent Node session for guest input, with one inspected full-frame observation per action and automatic screenshot refresh. Keep guidance, API, safety and confirmations self-contained.
- No guest UIA or window enumeration is available; do not advertise those capabilities. Lifecycle, commands, IP queries and sharing remain owned by the Python adapter. Node built-ins are the only JavaScript dependencies.
- Fail closed on missing or incompatible dependencies. Visual operations require `ironrdp-agent` 0.1.1 or newer and reject crates.io 0.1.0.
- Preserve structured, bounded error output and observable lifecycle state.
- Keep repository paths relative and never commit machine-specific paths, Sandbox IDs, screenshots, logs, or credentials.
- Update `README.md`, plugin metadata, Marketplace metadata, tests, and this file when product scope or distribution changes.
- Increment the strict semantic version in `.codex-plugin/plugin.json` for releases.

## Validation

Run focused checks before committing:

```sh
python scripts/validate_release.py
python -m unittest discover \
  -s plugins/windows-sandbox-computer-use/skills/windows-sandbox-computer-use/tests \
  -p 'test_*.py' \
  -v
npx skills add . --list
node --test plugins/windows-sandbox-computer-use/skills/windows-sandbox-computer-use/tests/test_session.mjs
```
