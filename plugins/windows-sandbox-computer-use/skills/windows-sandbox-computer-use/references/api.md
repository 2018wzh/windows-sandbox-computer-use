# Persistent session API

Exported by `scripts/sandbox_session.mjs` using Node.js built-ins only.

```js
createSandbox({ emitImage, python = 'python', endpoint })
```

`emitImage` is optional for command-only workflows and required for visual control; it receives `{ bytes: Buffer, mimeType: 'image/png' }`. `endpoint` selects an explicit IronRDP daemon IPC endpoint when isolating sessions.

## Native headless command & lifecycle methods (no RDP required)

| Method | Returns | Notes |
| --- | --- | --- |
| `list_sandboxes()` | `{ ok, operation, wsb_version, count, environments }` | Lists running Windows Sandboxes via `wsb list --raw`. |
| `select(id?)` | `{ id }` | Selects the sole running Sandbox, or verifies an explicit ID. Requires no active visual connection. |
| `start({ config?, timeout? }?)` | `{ ok, operation, sandbox_id }` | Starts a headless Sandbox via native `wsb start` with redirections disabled and selects its ID. |
| `stop(id?)` | `{ ok, operation, sandbox_id }` | Stops the authorized Sandbox via native `wsb stop`. Disconnect visual control first if stopping the connected target. |
| `exec(commandOrRequest)` | `{ ok, operation, exit_code, elapsed_ms, stdout: null, stderr: null }` | Runs one guest command via `wsb exec`. Request: `{ command, cwd?, run_as?, timeout? }` (`run_as`: `'ExistingLogin'` or `'System'`; `timeout`: `1..300`). |
| `exec_many(requests)` | `Result[]` | Runs 1–32 commands in order. Validates all requests first and stops at the first failure (`failed_index`, `completed`, `category`, `result`). |
| `ip()` | `{ ok, operation, result }` | Returns the selected Sandbox's IP information via `wsb ip --raw`. |
| `share({ host_path, sandbox_path, allow_write? })` | `{ ok, operation, sandbox_id, host_path, sandbox_path, mode, response }` | Shares one existing host directory into the selected Sandbox via `wsb share --raw`. Read-only by default. |

## Headless visual methods (`ironrdp-agent >= 0.1.1`)

| Method | Returns | Notes |
| --- | --- | --- |
| `doctor()` | `{ ok, operation, ironrdp_version, ironrdp_binary, wsb_binary, wsb_version, running_sandboxes, command_capabilities, visual_available, capabilities }` | Verifies `wsb` and `ironrdp-agent >= 0.1.1`. On visual dependency failure, the error payload still includes native `wsb` capabilities with `visual_available: false`. |
| `status()` | `{ ok, operation, status }` | Queries the IronRDP daemon session state. |
| `start_daemon()` | `{ ok, operation, pid, log, state }` | Starts a managed IronRDP daemon if none is running on the selected endpoint. |
| `connect(id?)` | `{ id }` | Verifies the running ID via `wsb`, connects headlessly over NamedPipe RDP, and waits 8s for a stable `Connected` state. |
| `get_state()` | `Observation` | Captures a connected full-frame PNG, displays it via `emitImage`, deletes the temp file, and returns an observation token. |
| `click({ state, x, y, mouse_button?, click_count? })` | `Observation` | Clicks at full-frame `[x, y]` (`left`/`middle`/`right`/`x1`/`x2`, `1..3`) and returns a fresh observation. |
| `drag({ state, from_x, from_y, to_x, to_y })` | `Observation` | Drags between two full-frame coordinates and returns a fresh observation. |
| `scroll({ state, x, y, delta, horizontal? })` | `Observation` | Moves to `[x, y]`, scrolls by wheel `delta` (`-32768..32767`), and returns a fresh observation. |
| `press_key({ state, key })` | `Observation` | Presses a key or `+`-joined chord (e.g. `'Return'`, `'Control_L+a'`) and returns a fresh observation. |
| `type_text({ state, text })` | `Observation` | Types literal Unicode text (no control characters; chunked at 96 chars) and returns a fresh observation. |
| `disconnect()` | `void` | Disconnects the headless RDP session while leaving the daemon and Sandbox running. |

## Observation shape

```ts
type Observation = Readonly<{
  sandbox: Readonly<{ id: string }>;
  screenshotId: string;
  width: number;
  height: number;
  accessibility: null;
}>;
```

Every input call requires the latest `Observation`, validates full-frame pixel bounds before sending input, consumes the observation immediately, and refreshes with a new connected screenshot. Native `exec`, `exec_many`, `share`, `start`, `stop`, and `disconnect` invalidate any prior observation.
