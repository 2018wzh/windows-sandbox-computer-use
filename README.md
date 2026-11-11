# Windows Sandbox Computer Use

A Windows-only agent skill for creating, inspecting, sharing scoped directories with, and visually controlling Windows Sandbox through the current `wsb` CLI and IronRDP Agent.

The control path is deliberately singular:

```text
wsb / SandboxCore -> IronRDP NamedPipe -> screenshots and remote input
```

It does not connect to ordinary RDP hosts, automate the local Sandbox window, or fall back to legacy Windows Sandbox clients.

## Requirements

Command execution, batching, sharing and IP queries need only Python and the current
Store wsb CLI. Node sessions reduce repeated tool calls. IronRDP and an image callback
are required only for visual control. Commands execute in the selected Sandbox with
explicit working directory/context and bounded wait time; batches stop on failure.
The native CLI returns exit codes but does not capture stdout/stderr.

- Windows 11 with the Store-delivered Windows Sandbox runtime and a working `wsb` CLI
- Windows Sandbox enabled by the operator
- Python 3.10 or newer
- Node.js 22 or newer and a persistent Node REPL with image display
- An audited IronRDP Agent build compatible with the installed Sandbox control plane and this skill's TLS/hostname-validation requirements, on `PATH`, in Cargo's user bin directory, or selected through `IRONRDP_AGENT_BIN`

### Visual dependency blocker

IronRDP Agent 0.1.0 is not compatible with the visual security contract above.
Its Sandbox NamedPipe implementation forces TLS and CredSSP off, including after
property overrides. The adapter rejects that version for `doctor` and
`sandbox-connect`; native `wsb` execution, listing and scoped sharing remain available.
Do not install or rebuild 0.1.0 as a visual compatibility fix.

The audited [upstream source](https://github.com/Devolutions/IronRDP/blob/d5e70f02b670dbe79ad7ef47203bfa82d32c16f4/crates/ironrdp-agent/src/sandbox.rs#L34-L45)
still enforces that behavior. Its [discovery implementation](https://github.com/Devolutions/IronRDP/blob/d5e70f02b670dbe79ad7ef47203bfa82d32c16f4/crates/ironrdp-agent/src/sandbox_grpc.rs#L28-L44)
uses the private WindowsSandboxServer SID-MD5 pipe contract. A failure to open that
control-plane pipe is distinct from NamedPipe RDP's security configuration; neither
proves credential disclosure. Local pipe access control does not establish the
TLS/hostname validation required here.

Microsoft's [documented CLI](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-cli)
offers native commands and a window-opening `connect`, not a documented headless
framebuffer/input replacement. Visual use remains blocked until an audited upstream
path satisfies both current control-plane discovery and the required validation.
Keep the existing Sandbox; do not guess pipes, extract credentials, bypass validation,
or automate the host Sandbox window.

For runtime 0.8.114, inspection of the shipped `SandboxCommon.Grpc.GrpcServer`
shows the current control-plane endpoint includes both identity contexts:
`wsandbox/<Guid(MD5(UTF-8(User SID)))>-<Guid(MD5(UTF-8(Owner SID)))>`.
The owner must come from the token's Owner SID, not be assumed equal to User.
The official client first activates a missing server, then performs a bounded
connection wait. Run native `wsb list --raw` before non-credential IronRDP
enumeration. Repairing that discovery expression does not change the separate
visual security blocker above or authorize a NamedPipe RDP connection.

## Install with the Codex plugin Marketplace

Register the repository Marketplace and install the plugin:

```sh
codex plugin marketplace add 2018wzh/windows-sandbox-computer-use --ref v1.1.0
codex plugin add windows-sandbox-computer-use@windows-sandbox-tools
```

Start a new Codex task after installation, then invoke:

```text
$windows-sandbox-computer-use
```

## Install with `npx skills`

Install globally for Codex:

```sh
npx skills add 2018wzh/windows-sandbox-computer-use \
  --skill windows-sandbox-computer-use \
  --agent codex \
  --global \
  --yes
```

List the skill without installing it:

```sh
npx skills add 2018wzh/windows-sandbox-computer-use --list
```

## Validate the environment

After loading the skill, use its adapter from the installed skill directory:

```sh
python scripts/sandbox_cua.py doctor
python scripts/sandbox_cua.py sandbox-list
python scripts/sandbox_cua.py status
```

`doctor` reports native command capabilities separately from visual dependency failures.
A successful dependency check does not verify a visual connection: require the stable
Connected wait, a fresh screenshot, a screenshot-grounded action, and a fresh result.
Newer version numbers alone do not establish compatibility.

## Persistent visual control

The skill uses a persistent JavaScript session with automatic screenshot display,
single-use observations, coordinate bounds, one input followed by refresh, and
explicit recovery after unknown outcomes. Safety and confirmation references are
bundled. The session uses the existing Python adapter and Node built-ins.

This aligns the visual workflow with Computer Use. IronRDP does not expose guest
accessibility trees, app/window enumeration or per-window capture. See the skill
references for initialization and API examples.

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

The adapter rejects filesystem roots, missing directories, relative Sandbox paths, parent traversal, unknown Sandbox IDs, generic RDP credentials, and generic RDP connection options.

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

MIT. IronRDP is an external dependency and is not redistributed by this repository.
