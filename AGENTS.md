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
Node session -> Python adapter -> wsb
                              -> WinApp CLI -> built-in guest agent
```

Native start, list, stop, guest commands, IP queries and scoped sharing use wsb
directly. Startup XML must keep redirection off; mappings belong to `wsb share`.
Use command batches for deterministic work and app observations for UI decisions. Native exec returns exit codes only; never fabricate stdout or retry
unknown execution outcomes. Keep commands on the guest and mounted host writes scoped.

Use `wsb share` for scoped directory sharing. Keep read-only as the default. Writable sharing requires explicit authorization for the exact source and destination.

WinApp CLI owns visual bootstrap, including its managed bootstrap shares, guest
agent, Developer Mode and a guest firewall rule. Bind every visual command to the
selected running Sandbox with `--expect-sandbox`. Route `ui` through `--on sandbox`.
Use WinApp CLI's public commands and leave host configuration alone.

## Change requirements

- Use the persistent Node session and the unified Computer Use Windows app workflow. Bind every app action to a returned guest window. Control indexes and coordinates come from the latest observation. Keep guidance, API, safety and confirmations self-contained.
- Use WinApp CLI for accessibility and window screenshots. Require the selected window in the guest foreground for coordinate and keyboard input. Node built-ins are the only JavaScript dependencies.

- Fail closed on missing or incompatible dependencies. Visual operations require WinApp CLI 0.8.0 or newer with explicit Sandbox ID binding.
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
