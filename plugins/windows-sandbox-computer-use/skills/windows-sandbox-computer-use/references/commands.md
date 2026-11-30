# Efficient guest commands

Use the persistent session to avoid repeated CLI discovery and verbose tool output.
`select()` chooses the sole running Sandbox; `select(id)` disambiguates multiple ones.
`start()` launches a new headless Sandbox via native `wsb start` and selects its ID.
Selection, lifecycle, commands, IP queries and sharing require only the Store `wsb`
runtime (no RDP daemon or `ironrdp-agent`). The adapter verifies the selected Sandbox
still exists before execution. It never creates or switches environments implicitly.

```js
await sandbox.select();
nodeRepl.write(JSON.stringify(await sandbox.exec({
  command: 'cmd.exe /c exit 0',
  cwd: 'C:\\',
  run_as: 'System',
  timeout: 30
})));
```

`command` is a Windows guest command line passed as one argument to native `wsb exec`.
No host shell is invoked. Name a guest shell explicitly for shell operators, scripts
or built-ins. The library does not guess shell syntax or split command lines.

Default `run_as` is `ExistingLogin`, which requires an active guest desktop login
(`WDAGUtilityAccount`). A newly started headless Sandbox (`sandbox.start()` / `wsb start`)
has no logged-in user until either:
- you run commands with `run_as: 'System'` (pure command-only headless mode), or
- you connect headlessly via `sandbox.connect(id)` (which logs in `WDAGUtilityAccount`
  over IronRDP without opening a host Sandbox window).

Use `System` only when the task explicitly calls for that execution context or when
operating strictly without an interactive guest login.

```js
nodeRepl.write(JSON.stringify(await sandbox.exec_many([
  { command: 'cmd.exe /c exit 0', run_as: 'System', timeout: 10 },
  { command: 'cmd.exe /c exit 0', run_as: 'System', timeout: 10 }
])));
```

Batch commands run in order; all request shapes are validated before the first launch.
The first failure throws with `failed_index` (zero-based), `completed` results and
the underlying `cause`/`result`. Remaining commands are not run; there is no rollback.
Use batches only for work already determined by the user task, not speculative UI
actions. Avoid printing full exceptions or repeating command text when a category and
exit code suffice. Never include credentials in commands or diagnostic output.

Successful execution returns `exit_code`, `elapsed_ms`, `stdout: null`, `stderr: null`.
The installed native CLI exposes no stdout/stderr channel. For output files, use an
explicitly authorized writable output directory via `share()` and make the guest tool
write there. No hidden writable share or persistent transcript is created.

Timeouts are 30 seconds by default, configurable up to 300. A timeout stops waiting
for `wsb`; it does not prove the guest process stopped. Do not retry a timed-out
mutation without checking its outcome. Native nonzero exit codes throw
`guest_command_failed`; malformed results and transport failures remain errors.

```js
await sandbox.share({ host_path: 'work/input', sandbox_path: 'C:\\Input' });
nodeRepl.write(JSON.stringify(await sandbox.ip()));
```

Sharing is read-only by default. Set `allow_write: true` only for the authorized exact
source and destination. `ip()` returns the native JSON result without opening network
access or changing firewall settings. A guest command can modify mounted writable
host directories: keep it inside the task's authorized scope.

For mixed workflows create the session with `emitImage`, select or start a Sandbox,
connect headlessly via `sandbox.connect(id)` when visual observation or `ExistingLogin`
is needed, and call `sandbox.get_state()` after any command before using coordinates again.
