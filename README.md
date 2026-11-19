# Windows Sandbox Computer Use

A Windows-only agent skill for controlling Windows Sandbox. The skill follows Codex's unified Computer Use workflow for Windows apps. Discover guest windows, inspect accessibility state or screenshots, and operate controls through an app object. The Microsoft Store `wsb` CLI provides lifecycle, guest commands and scoped shares.

## Requirements

Native lifecycle, commands, sharing and IP queries run through the Microsoft Store
Windows Sandbox CLI. This adapter targets the `wsb` interface in runtime 0.8.114.0.
Commands support an explicit working directory and user context, and batches stop
on failure. The native CLI reports guest exit codes without capturing guest output.

- Windows 11 with the Store-delivered Windows Sandbox runtime and a working `wsb` CLI
- Windows Sandbox enabled by the operator
- Python 3.10 or newer
- Node.js 22 or newer for persistent sessions and command batching
- [WinApp CLI 0.8.0 or newer](https://github.com/microsoft/winappCli/releases) (`winapp.exe` on `PATH`) and a persistent Node REPL with image display for visual sessions

The first visual connection prepares the selected Sandbox and starts the WinApp CLI
agent. Preparation uses managed bootstrap shares, enables Developer Mode and adds
a guest firewall rule. Visual operations need connectivity between the host and
guest. Mouse and keyboard input need a connected, nonminimized Sandbox client and
an unlocked desktop. The client can sit behind other windows. WinApp CLI moves it
behind the window you were using once connected. Initial connection or reconnect
may briefly take focus. [WinApp CLI Sandbox documentation](https://learn.microsoft.com/en-us/windows/apps/dev-tools/winapp-cli/sandbox-execution)

For strictly headless use, use the native `wsb` commands. Guest commands in the
`ExistingLogin` context still need a guest login. WinApp CLI can open or restore
the client during visual setup or recovery.

## Install with the Codex plugin Marketplace

From this checkout, register the local Marketplace and install the plugin.

```sh
codex plugin marketplace add .
codex plugin add windows-sandbox-computer-use@windows-sandbox-tools
```

Start a new Codex task after installation, then invoke:

```text
$windows-sandbox-computer-use
```

## Install with `npx skills`

Install this checkout globally for Codex.

```sh
npx skills add . \
  --skill windows-sandbox-computer-use \
  --agent codex \
  --global \
  --yes
```

List the skill without installing it:

```sh
npx skills add . --list
```

## Validate the environment

After loading the skill, use its adapter from the installed skill directory:

```sh
python scripts/sandbox_cua.py doctor
python scripts/sandbox_cua.py sandbox-list
```

Use `sandbox-list` to inspect the native runtime. `doctor` includes the native
capabilities in its error response when the visual dependency is unavailable.

## Start a Sandbox

```sh
python scripts/sandbox_cua.py sandbox-start
```

The command returns the new Sandbox ID. Pass `--config FILE` to load startup
settings from a `.wsb` XML file. Startup disables clipboard, microphone, camera,
and printer redirection. Use `sandbox-share` to mount directories after startup.
Guest commands in the default `ExistingLogin` context require an active guest login.

Use `sandbox-stop SANDBOX_ID` to destroy an explicitly authorized Sandbox and
discard its guest state.

## Control a guest app

Initialize the session as shown in the [skill entrypoint](plugins/windows-sandbox-computer-use/skills/windows-sandbox-computer-use/SKILL.md). Run `sandboxCua.getState()`, choose the intended guest window, then bind it by its returned ID.

```js
globalThis.app = await sandboxCua.getApp({ windowId: selectedWindow.id });
```

The initial accessibility tree is displayed automatically. Use `app.click(index)`
for a returned control, or capture with `app.getScreenshot()` and click a
window-relative point. Read the latest state to verify the result. See the
[API](plugins/windows-sandbox-computer-use/skills/windows-sandbox-computer-use/references/api.md)
for supported input and Sandbox operations. A browser inside the guest appears
as a Windows app.

## Scoped directory sharing

Directory sharing is read-only by default:

```sh
python scripts/sandbox_cua.py sandbox-share \
  --id SANDBOX_ID \
  --host-path work/debug-input \
  --sandbox-path 'C:\DebugWorkspace'
```

Allow Sandbox writes only for an explicitly authorized output directory:

```sh
python scripts/sandbox_cua.py sandbox-share \
  --id SANDBOX_ID \
  --host-path work/debug-output \
  --sandbox-path 'C:\DebugOutput' \
  --allow-write
```

The adapter rejects filesystem roots, missing directories, relative Sandbox paths, parent traversal and unknown Sandbox IDs.

## Development

Run the focused validation suite:

```sh
python scripts/validate_release.py
python -m unittest discover \
  -s plugins/windows-sandbox-computer-use/skills/windows-sandbox-computer-use/tests \
  -p 'test_*.py' \
  -v
npx skills add . --list
node --test plugins/windows-sandbox-computer-use/skills/windows-sandbox-computer-use/tests/test_session.mjs
```

The repository contains one canonical skill tree under the plugin. Both the Codex Marketplace and `npx skills` consume that same tree.

## Security

This skill controls an isolated Windows desktop and can expose explicitly selected host directories. Read [SECURITY.md](SECURITY.md) before reporting a vulnerability or enabling writable sharing.

## License

MIT. WinApp CLI is a separate dependency.
