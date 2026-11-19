# Windows Sandbox workflow

## Prerequisites

Require the Store-delivered Windows Sandbox runtime with working `wsb --version`, `wsb list --raw`, and `wsb share` support. Native lifecycle, commands, IP queries and sharing require no desktop session. `ExistingLogin` guest commands require an active login inside the selected Sandbox.

For headless use, start with `sandbox-start` and use the native operations only.
An authorized `System` command can run without a logged-in guest. WinApp CLI may
open or restore the client during visual setup or recovery.

## Native lifecycle

1. Run `sandbox-list` and select the authorized ID from the returned list.
2. When a new Sandbox is requested, run `sandbox-start`. It returns `sandbox_id`; use that ID for later operations. On `sandbox_start_outcome_unknown`, look for the reported requested ID with `sandbox-list` before deciding whether to retry.
3. Run `sandbox-stop SANDBOX_ID` only when the user requests destruction and the confirmation policy permits it.

```sh
python scripts/sandbox_cua.py sandbox-list
python scripts/sandbox_cua.py sandbox-start --config work/settings.wsb
```

Omit `--config` to use the Sandbox defaults with clipboard, printer, microphone,
and camera redirection disabled. The optional `.wsb` file supports `vGPU`,
`Networking`, `ProtectedClient`, `MemoryInMB`, and `Disable` for these redirections.
Use `sandbox-share` for directory mappings and `sandbox-exec` for guest commands.

Retail Windows builds may permit only one active Sandbox. Report that policy error and keep the existing instance.

## Visual lifecycle

Visual work requires WinApp CLI 0.8.0 or newer and host-to-guest connectivity.
WinApp CLI manages its built-in agent and bootstrap shares, enables Developer Mode
in the selected guest, and adds a guest firewall rule for the agent. Keep the host
unlocked and the Sandbox client connected and unminimized for real input. WinApp
CLI places the client behind the window you were using once connected. Initial
connection or reconnect may briefly take focus.

1. Initialize the Node session and call `sandboxCua.getState()`. Select a returned Sandbox ID if multiple instances are running.
2. The first window inventory prepares the WinApp guest agent as needed and may take several minutes. If needed, check readiness with `sandboxCua.sandbox.status()`.
3. Bind the requested window and follow [guidance.md](guidance.md). App bindings are local to the Node session. The WinApp guest agent stays available until the Sandbox ends.

## Scoped directory sharing

Use `sandbox-share` to mount one existing host directory at one explicit absolute Sandbox path. Read-only is the default and should be used for source, tools, fixtures, and installers. Use `--allow-write` only when the user explicitly authorizes the exact host directory as an output channel for build products, logs, traces, screenshots, dumps, or edited files.

```sh
python scripts/sandbox_cua.py sandbox-share \
  --id SANDBOX_ID \
  --host-path work/debug-input \
  --sandbox-path 'C:\DebugWorkspace'
```

Writable example after authorization:

```sh
python scripts/sandbox_cua.py sandbox-share \
  --id SANDBOX_ID \
  --host-path work/debug-output \
  --sandbox-path 'C:\DebugOutput' \
  --allow-write
```

The adapter resolves the host path, requires a directory, rejects filesystem roots, requires a drive-absolute Sandbox path, invokes `wsb share --raw`, and reports the exact mapping and mode. `wsb` has no unshare operation; the mapping belongs to that Sandbox session and is destroyed with the Sandbox. Do not claim guest-level file visibility without subsequently observing it in the UI.

## Desktop access

Use `sandboxCua.sandbox.getScreenshot()` to inspect the full guest desktop.
App operations use the selected window's accessibility tree or window image.
Both screenshot methods display PNGs and clean temporary files. If the user
requests a saved whole-desktop PNG, use the adapter's `screenshot` command with
a new output path.

## Recovery and observability

- If `doctor` fails, address the named dependency.
- If initial capture or input fails, use `status` to inspect agent and desktop readiness. Keep the selected GUID and report WinApp CLI's error code if the failure persists.
- If the client needs attention, ask the operator to restore or unlock it. An instance mismatch requires selecting an authorized running Sandbox again.
- If input fails, its effect is unknown. Capture a new screenshot before any retry.
- Never treat CLI success as proof of the intended UI outcome; visual verification requires a fresh screenshot.
- `sandbox-stop` destroys the ephemeral environment and its shares. Treat it as deletion-like.

## Adapter output

Every successful operation emits one bounded JSON object with `ok: true`. Failures emit one JSON object to stderr with `ok: false`, an error category, and a bounded underlying message, then exit nonzero. No credential fields exist in the adapter interface.
