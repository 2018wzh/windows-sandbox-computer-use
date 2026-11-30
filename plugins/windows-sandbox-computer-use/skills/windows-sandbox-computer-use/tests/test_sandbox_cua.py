"""Unit tests for the headless Windows Sandbox IronRDP adapter."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "sandbox_cua.py"
SPEC = importlib.util.spec_from_file_location("sandbox_cua", SCRIPT_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

SANDBOX_ID = "12345678-1234-1234-1234-1234567890ab"


def completed(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["tool"], returncode, stdout, stderr)


class AdapterTests(unittest.TestCase):
    def test_doctor_accepts_0_1_1_and_reports_capabilities(self) -> None:
        output = StringIO()
        help_text = "daemon-start screenshot type-unicode sandbox start --sandbox-id"
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_raw_binary", side_effect=[completed("ironrdp-agent 0.1.1\n"), completed(help_text)]),
            redirect_stdout(output),
        ):
            exit_code = MODULE.main(["doctor"])
        self.assertEqual(exit_code, 0)
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["visual_available"])
        self.assertEqual(payload["ironrdp_version"], "0.1.1")
        self.assertEqual(payload["wsb_version"], "0.8.114.0")
        self.assertEqual(payload["running_sandboxes"], 1)
        self.assertIn("screenshot", payload["capabilities"])

    def test_doctor_rejects_0_1_0_but_preserves_native_capabilities(self) -> None:
        stderr = StringIO()
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_raw_binary", return_value=completed("ironrdp-agent 0.1.0\n")),
            redirect_stderr(stderr),
        ):
            with self.assertRaises(SystemExit) as exited:
                MODULE.main(["doctor"])
        self.assertEqual(exited.exception.code, 1)
        payload = json.loads(stderr.getvalue())
        self.assertEqual(payload["category"], "incompatible_dependency")
        self.assertFalse(payload["visual_available"])
        self.assertEqual(payload["wsb_version"], "0.8.114.0")
        self.assertIn("sandbox-exec", payload["command_capabilities"])

    def test_sandbox_connect_rejects_0_1_0_before_connecting(self) -> None:
        stderr = StringIO()
        with (
            patch.object(MODULE, "_raw_binary", return_value=completed("ironrdp-agent 0.1.0\n")),
            patch.object(MODULE, "_run") as run,
            redirect_stderr(stderr),
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["sandbox-connect", "--id", SANDBOX_ID])
        run.assert_not_called()
        self.assertEqual(json.loads(stderr.getvalue())["category"], "incompatible_dependency")

    def test_sandbox_connect_verifies_running_id_and_connects(self) -> None:
        output = StringIO()
        with (
            patch.object(MODULE, "_visual_dependency_version", return_value=(0, 1, 1)),
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_run", return_value=completed("ok\n")) as run,
            redirect_stdout(output),
        ):
            exit_code = MODULE.main(["sandbox-connect", "--id", SANDBOX_ID])
        self.assertEqual(exit_code, 0)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[1], ["connect", "--sandbox-id", SANDBOX_ID])
        self.assertEqual(json.loads(output.getvalue())["sandbox_id"], SANDBOX_ID)

    def test_sandbox_start_uses_wsb_and_disables_redirections(self) -> None:
        calls: list[list[str]] = []

        def fake_host_run(command, **_kwargs):
            calls.append(list(command))
            return completed(json.dumps({"Id": SANDBOX_ID}))

        output = StringIO()
        with (
            patch.object(MODULE, "_wsb_binary", return_value="wsb"),
            patch.object(MODULE, "_host_run", side_effect=fake_host_run),
            redirect_stdout(output),
        ):
            exit_code = MODULE.main(["sandbox-start", "--id", SANDBOX_ID])
        self.assertEqual(exit_code, 0)
        self.assertEqual(calls[0][:4], ["wsb", "start", "--id", SANDBOX_ID])
        config_xml = calls[0][calls[0].index("--config") + 1]
        for option in MODULE.DISABLED_REDIRECTIONS:
            self.assertIn(f"<{option}>Disable</{option}>", config_xml)
        self.assertEqual(json.loads(output.getvalue())["sandbox_id"], SANDBOX_ID)

    def test_sandbox_start_rejects_enabling_redirections_in_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "bad.wsb"
            config.write_text("<Configuration><ClipboardRedirection>Enable</ClipboardRedirection></Configuration>", encoding="utf-8")
            stderr = StringIO()
            with redirect_stderr(stderr), self.assertRaises(SystemExit):
                MODULE.main(["sandbox-start", "--config", str(config)])
            self.assertEqual(json.loads(stderr.getvalue())["category"], "invalid_input")

    def test_sandbox_stop_uses_wsb_stop(self) -> None:
        calls: list[list[str]] = []

        def fake_host_run(command, **_kwargs):
            calls.append(list(command))
            return completed("")

        output = StringIO()
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_host_run", side_effect=fake_host_run),
            redirect_stdout(output),
        ):
            exit_code = MODULE.main(["sandbox-stop", SANDBOX_ID])
        self.assertEqual(exit_code, 0)
        self.assertEqual(calls[0], ["wsb", "stop", "--id", SANDBOX_ID, "--raw"])

    def test_sandbox_exec_returns_exit_code_and_null_streams(self) -> None:
        calls: list[list[str]] = []

        def fake_host_run(command, **_kwargs):
            calls.append(list(command))
            return completed('{"ExitCode": 0}\n')

        output = StringIO()
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_host_run", side_effect=fake_host_run),
            redirect_stdout(output),
        ):
            exit_code = MODULE.main([
                "sandbox-exec", "--id", SANDBOX_ID, "--command", "cmd.exe /c exit 0",
                "--cwd", "C:\\", "--run-as", "System",
            ])
        self.assertEqual(exit_code, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["exit_code"], 0)
        self.assertIsNone(payload["stdout"])
        self.assertIsNone(payload["stderr"])
        self.assertIn("--run-as", calls[0])
        self.assertIn("System", calls[0])

    def test_sandbox_exec_nonzero_fails_with_guest_command_failed(self) -> None:
        stderr = StringIO()
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_host_run", return_value=completed('{"ExitCode": 5}\n')),
            redirect_stderr(stderr),
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["sandbox-exec", "--id", SANDBOX_ID, "--command", "cmd.exe /c exit 5"])
        payload = json.loads(stderr.getvalue())
        self.assertEqual(payload["category"], "guest_command_failed")
        self.assertEqual(payload["exit_code"], 5)

    def test_sandbox_exec_stderr_is_unknown_outcome(self) -> None:
        stderr = StringIO()
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_host_run", return_value=completed('{"ExitCode": 0}\n', stderr="warning\n")),
            redirect_stderr(stderr),
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["sandbox-exec", "--id", SANDBOX_ID, "--command", "cmd.exe /c exit 0"])
        self.assertEqual(json.loads(stderr.getvalue())["category"], "execution_outcome_unknown")

    def test_sandbox_ip_returns_json_payload(self) -> None:
        output = StringIO()
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_host_run", return_value=completed('{"IpAddress":"172.20.0.2"}\n')),
            redirect_stdout(output),
        ):
            exit_code = MODULE.main(["sandbox-ip", "--id", SANDBOX_ID])
        self.assertEqual(exit_code, 0)
        self.assertEqual(json.loads(output.getvalue())["result"]["IpAddress"], "172.20.0.2")

    def test_hotkey_rejects_duplicate_aliases_before_input(self) -> None:
        with patch.object(MODULE, "_run") as run, redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit):
                MODULE.main(["hotkey", "--keys", "CTRL,Control_L"])
            run.assert_not_called()

    def test_control_text_rejected_before_input(self) -> None:
        with patch.object(MODULE, "_run") as run, redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit):
                MODULE.main(["type", "--text", "hello\n"])
            run.assert_not_called()

    def test_key_aliases_and_extended_scancodes(self) -> None:
        self.assertEqual(MODULE._key_code("return"), 0x1C)
        self.assertEqual(MODULE._key_code("delete"), 0xE053)
        with self.assertRaises(MODULE.AdapterError):
            MODULE._key_code("windows")

    def test_type_is_chunked_at_protocol_limit(self) -> None:
        calls: list[list[str]] = []

        def fake_run(_args, command, **_kwargs):
            calls.append(list(command))
            return completed()

        output = StringIO()
        with patch.object(MODULE, "_run", side_effect=fake_run), redirect_stdout(output):
            exit_code = MODULE.main(["type", "--text", "x" * 193])
        self.assertEqual(exit_code, 0)
        self.assertEqual([len(call[-1]) for call in calls], [96, 96, 1])
        self.assertEqual(json.loads(output.getvalue())["characters"], 193)

    def test_generic_rdp_interfaces_are_not_exposed(self) -> None:
        parser = MODULE.build_parser()
        rejected = (
            ["connect", "--server", "host"],
            ["sandbox-connect", "--id", SANDBOX_ID, "--username", "operator"],
            ["daemon-start", "--overlay", "credentials.rdp"],
        )
        for arguments in rejected:
            with self.subTest(arguments=arguments), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                parser.parse_args(arguments)

    def test_sandbox_paths_are_absolute_scoped_and_traversal_free(self) -> None:
        self.assertEqual(MODULE._sandbox_path(r"C:\DebugWorkspace"), r"C:\DebugWorkspace")
        for value in (r"DebugWorkspace", "C:\\", r"C:\Debug\..\Escape", r"\\server\share"):
            with self.subTest(value=value), self.assertRaises(MODULE.AdapterError):
                MODULE._sandbox_path(value)

    def test_sandbox_share_defaults_to_read_only_and_uses_raw_output(self) -> None:
        calls: list[list[str]] = []

        def fake_host_run(command, **_kwargs):
            calls.append(list(command))
            return completed('{"Shared":true}\n')

        with tempfile.TemporaryDirectory() as directory:
            output = StringIO()
            with (
                patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
                patch.object(MODULE, "_host_run", side_effect=fake_host_run),
                redirect_stdout(output),
            ):
                exit_code = MODULE.main([
                    "sandbox-share",
                    "--id", SANDBOX_ID,
                    "--host-path", directory,
                    "--sandbox-path", r"C:\DebugWorkspace",
                ])
        self.assertEqual(exit_code, 0)
        self.assertNotIn("--allow-write", calls[0])
        self.assertEqual(calls[0][-1], "--raw")
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["mode"], "read-only")
        self.assertEqual(payload["sandbox_path"], r"C:\DebugWorkspace")

    def test_sandbox_share_write_mode_is_explicit(self) -> None:
        calls: list[list[str]] = []

        def fake_host_run(command, **_kwargs):
            calls.append(list(command))
            return completed()

        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
                patch.object(MODULE, "_host_run", side_effect=fake_host_run),
                redirect_stdout(StringIO()),
            ):
                MODULE.main([
                    "sandbox-share",
                    "--id", SANDBOX_ID,
                    "--host-path", directory,
                    "--sandbox-path", r"D:\DebugOutput",
                    "--allow-write",
                ])
        self.assertIn("--allow-write", calls[0])

    def test_png_dimensions_are_validated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frame.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + b"\x00\x00\x03\x20\x00\x00\x02\x58")
            self.assertEqual(MODULE._png_dimensions(path), (800, 600))

    def test_session_state_is_required_and_parsed(self) -> None:
        self.assertEqual(MODULE._session_state("state: Connected\nresolution: 1280x720\n"), "Connected")
        with self.assertRaises(MODULE.AdapterError):
            MODULE._session_state("resolution: 1280x720\n")


if __name__ == "__main__":
    unittest.main()
