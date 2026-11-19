# Security Policy

## Supported versions

Only the latest tagged release is supported. Upgrade before reporting behavior already corrected on the default branch.

## Reporting a vulnerability

Use GitHub private vulnerability reporting for issues that could:

- expose a host directory beyond the explicitly selected root;
- escape a Windows Sandbox boundary;
- leak credentials, Sandbox identifiers, local paths, screenshots, or logs;
- inject untrusted visual content into control instructions;
- bypass confirmation or authorization boundaries;
- enable generic RDP access, unauthorized host command execution, or certificate validation bypasses.

Do not include live credentials, private screenshots, host paths, or confidential debug artifacts in a public issue. For ordinary bugs that do not expose security-sensitive information, open a GitHub issue with bounded adapter output and dependency versions.

## Security boundaries

- The skill operates only an authorized Windows Sandbox.
- Directory sharing is read-only unless `--allow-write` is explicitly selected.
- The adapter rejects host filesystem roots and path traversal.
- Startup disables clipboard, printer, microphone and camera redirection. Startup XML accepts a limited set of settings. Use `wsb share` for scoped mappings.
- The repository depends on separately installed WinApp CLI and Windows Sandbox binaries.
- The adapter does not expose passwords, generic RDP targets, certificate bypasses, clipboard redirection or whole-volume redirection.
- Authorized guest commands use native wsb exec. They can modify guest state and explicitly writable shares. The default context is ExistingLogin; System is explicit. No guest command is evaluated by a host shell.
- Every visual operation is bound to a selected Sandbox GUID with WinApp CLI's `--expect-sandbox`. UI commands explicitly target `--on sandbox`.
- WinApp CLI stages its own bootstrap shares and starts its authenticated guest agent. Its setup enables Developer Mode and adds a scoped firewall rule inside the selected Sandbox. Native `wsb` operations are available independently.
