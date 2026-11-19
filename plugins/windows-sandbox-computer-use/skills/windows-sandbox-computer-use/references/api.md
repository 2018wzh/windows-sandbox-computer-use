# Windows Sandbox Computer Use API

Initialize the persistent session from SKILL.md. In these signatures `cua` denotes the returned Sandbox client, stored as `sandboxCua` in the examples. The same session handles inventory, window bindings and Sandbox operations.

## Discovery

```ts
type ObservationOptions = { emit?: boolean };
type StateOptions = ObservationOptions & { disableDiffing?: boolean };
type WindowInfo = { id: string; app: string; title: string; owner?: string };
type AppInfo = { id: string; displayName: string; isRunning: true; windows: WindowInfo[] };
type State = { apps: AppInfo[]; browsers: [] };
```

| Method | Behavior |
| --- | --- |
| `cua.getState(options?)` | Display and return the Sandbox app inventory |
| `cua.listApps(options?)` | Display and return apps grouped by running process name |
| `cua.listWindows(options?)` | Display and return guest windows and owned dialogs |
| `cua.getApp({ windowId })` | Bind a window by its returned ID, display its AX state and return an app |
| `cua.computer.launch_app({ app })` | Launch by returned app ID, executable name, or drive-absolute guest `.exe` path. Refresh the inventory afterward |
| `cua.computer.activate_window({ window })` | Bring the returned guest window to the foreground |
| `cua.rewriteDocumentation()` | Display this API reference again |

With one running Sandbox, discovery selects it. With several, select by explicitly returned ID. With none, inventory methods return empty arrays. App discovery describes running windows. Guest browsers appear in the app inventory.

## App

| Method | Behavior |
| --- | --- |
| `getAXState(options?)` | Display and return the current accessibility tree as text |
| `getScreenshot(options?)` | Display a single window PNG and return its bytes |
| `getAXStateAndScreenshot(options?)` | Display both and return `{ state, screenshot }` |
| `click(indexOrPoint, { mouseButton?, clickCount?, screenshotId? }?)` | Click a control or a window-relative `[x, y]`. Left and right (or `l` and `r`), single or double |
| `drag(from, to, { screenshotId? }?)` | Drag between two positions in the current window image |
| `scroll(index, direction, distance?)` | Scroll at a control by wheel detents, default 1. Directions `up`, `down`, `left`, `right`, or their initials |
| `pressKey(key)` | Press a key or chord such as `Control_L+a` or `Return` |
| `typeText(text)` | Send up to 4096 literal characters into the current focus |
| `setValue(index, value)` | Set an editable control value through UI Automation |
| `performSecondaryAction(index, action)` | Apply an action listed on that control in the latest AX state |
| `paste(…)`, `selectText(…)` | Return `unsupported_capability` |

An action returns `void`. Query state before choosing the next state-dependent action. A new observation replaces the last one, and an input attempt or native mutation consumes it. AX reads return a bounded tree on each call. For Edge, WinApp inspects the page document subtree. If deeper elements are omitted, the result also includes the bounded document text exposed by Windows UI Automation. Use control indexes from the tree for input. `emit: false` suppresses inventory and text output. Windows screenshot methods always display their output. Each returns one PNG, so coordinate operations can omit `screenshotId`. Select a modal dialog separately if it owns the target controls.

Native physical input uses the guest foreground. Activate the window before typing if needed, then inspect the current focus. When the screenshot and the guest window bounds disagree, the screenshot is available for inspection and coordinate actions return `unsupported_capability`. Clipboard paste, text range selection, exact coordinate scrolling, middle clicks, mouse holds and key duration also return this error.

## Sandbox

| Method | Behavior |
| --- | --- |
| `list()` | Return the running environments and their IDs |
| `select(id?)` | Bind a running Sandbox. Omitting the ID requires exactly one candidate |
| `start({ config?, timeout? }?)` | Start a new Sandbox and select the returned ID. Optional configuration is a local `.wsb` file |
| `stop(id?)` | Stop the explicitly authorized Sandbox, defaulting to the selection |
| `doctor()` | Return dependency and native command availability |
| `status()` | Read the selected Sandbox's WinApp guest readiness |
| `ip()` | Return the selected Sandbox's guest IP information |
| `exec(commandOrRequest)` | Execute a guest command. A request has `command`, optional `cwd`, `runAs`, and `timeout` in seconds |
| `execMany(requests)` | Execute 1–32 commands in order. Validate first and stop at the first failure |
| `share({ hostPath, sandboxPath, allowWrite? })` | Map one host directory. Default read-only |
| `getScreenshot()` | Display and return the guest's full desktop PNG |

The native methods return structured results. Command results include an exit code. An unknown outcome requires checking guest state before retrying. A new Sandbox selection or a stop invalidates old window bindings. The session cleans up temporary PNGs immediately after reading them.
