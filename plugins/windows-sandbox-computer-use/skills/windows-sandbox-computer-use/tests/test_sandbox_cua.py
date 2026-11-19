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
from uuid import UUID
from xml.etree import ElementTree


SCRIPT = Path(__file__).parents[1] / "scripts" / "sandbox_cua.py"
SPEC = importlib.util.spec_from_file_location("sandbox_cua", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


SANDBOX_ID = "12345678-1234-1234-1234-1234567890ab"


def completed(stdout: str = "ok\n", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["tool"], 0, stdout=stdout, stderr=stderr)


class AdapterTests(unittest.TestCase):
    def test_edge_inspection_reads_the_scoped_document_and_fetches_text_only_when_truncated(self):
        def snapshot(elements):
            return completed(json.dumps({"windows": [{"hwnd": 321, "elements": elements}]}))

        shallow = {"type": "Document", "automationId": "RootWebArea", "hasMoreChildren": True}
        for truncated in (False, True):
            child = {"type": "Group", "hasMoreChildren": True} if truncated else {"type": "Text", "name": "HOLD"}
            document = {"type": "Document", "automationId": "RootWebArea", "children": [child]}
            results = [snapshot([{"type": "Window", "children": [shallow]}]), snapshot([document])]
            if truncated:
                results.append(completed(json.dumps({"text": "HOLD\nQ103 PDF export\nQ107 Search"})))
            with (
                self.subTest(truncated=truncated),
                patch.object(MODULE, "_winapp_process", side_effect=results) as process,
                redirect_stdout(StringIO()) as output,
            ):
                MODULE.main(["inspect", "--id", SANDBOX_ID, "--window", "321", "--document"])
                result = json.loads(output.getvalue())
                self.assertEqual(result["elements"][0]["children"], [document])
                target = ["--on", "sandbox", "--expect-sandbox", SANDBOX_ID, "--json", "--window", "321"]
                scope = ["--type", "Document", "--", "RootWebArea"]
                inspect = ["ui", "inspect", *target, "--depth", "8", "--hide-offscreen"]
                expected = [inspect, [*inspect, *scope]]
                if truncated:
                    expected.append(["ui", "get-value", *target, *scope])
                    self.assertIn("Q107", result["document_text"])
                else:
                    self.assertNotIn("document_text", result)
                self.assertEqual([call.args[0] for call in process.call_args_list], expected)

    def test_edge_inspection_adds_a_document_beyond_the_window_tree(self):
        chrome = completed(json.dumps({"windows": [{"hwnd": 321, "elements": [{"type": "Window"}]}]}))
        document = {"type": "Document", "automationId": "RootWebArea", "children": [{"name": "HOLD"}]}
        scoped = completed(json.dumps({"windows": [{"hwnd": 321, "elements": [document]}]}))
        with patch.object(MODULE, "_winapp_process", side_effect=[chrome, scoped]), redirect_stdout(StringIO()) as output:
            MODULE.main(["inspect", "--id", SANDBOX_ID, "--window", "321", "--document"])
        self.assertEqual(json.loads(output.getvalue())["elements"], [document, {"type": "Window"}])

    def test_doctor_requires_winapp_0_8_without_hiding_native_tools(self):
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [])),
            patch.object(MODULE, "_winapp_process", return_value=completed("Windows App Development CLI\n0.7.1\n")),
            redirect_stderr(StringIO()) as output,
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["doctor"])
        result = json.loads(output.getvalue())
        self.assertEqual(result["category"], "incompatible_dependency")
        self.assertFalse(result["visual_available"])
        self.assertIn("sandbox-exec", result["command_capabilities"])

    def test_visual_screenshot_uses_bound_target_and_native_desktop_origin(self):
        image = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR\x00\x00\x03\x20\x00\x00\x02\x58"

        def winapp(arguments, **_kwargs):
            self.assertEqual(arguments[2:6], ["sandbox", "--expect-sandbox", SANDBOX_ID, "--json"])
            if arguments[:2] == ["target", "screenshot"]:
                Path(arguments[-1]).write_bytes(image)
                return completed(json.dumps({"coordinates": {
                    "space": "screen-physical-pixels",
                    "sourceBounds": {"left": -50, "top": 10, "right": 750, "bottom": 610},
                    "contentRect": {"left": 0, "top": 0, "right": 800, "bottom": 600},
                }}))
            self.assertEqual(arguments[:2], ["target", "snapshot"])
            return completed(json.dumps({"running": True, "attached": True, "desktop": {},
                                         "windows": [{"hwnd": 321, "isForeground": True}]}))

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(MODULE, "_winapp_process", side_effect=winapp),
            redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(MODULE.main(["screenshot", str(Path(directory) / "frame.png"), "--id", SANDBOX_ID]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual((result["width"], result["height"]), (800, 600))
        self.assertEqual((result["origin_x"], result["origin_y"], result["foreground_window"]), (-50, 10, 321))

    def test_winapp_click_is_sandbox_scoped_and_preserves_signed_coordinates(self):
        with (
            patch.object(MODULE, "_visual_status", return_value={"running": True, "attached": True, "foreground_window": 321, "input_ready": True}),
            patch.object(MODULE, "_winapp_process", return_value=completed("{}")) as process,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(MODULE.main(["click", "--id", SANDBOX_ID, "--window", "321", "--process", "20", "--x", "-14", "--y", "5", "--button", "right"]), 0)
        process.assert_called_once_with(
            ["ui", "click", "--on", "sandbox", "--expect-sandbox", SANDBOX_ID, "--json", "--window", "321",
             "--right", "--at=-14,5"],
            timeout=30,
        )

    def test_window_capture_uses_selected_hwnd_and_physical_window_bounds(self):
        image = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR\x00\x00\x03\x20\x00\x00\x02\x58"

        def winapp(arguments, **_kwargs):
            self.assertEqual(arguments[2:7], ["--on", "sandbox", "--expect-sandbox", SANDBOX_ID, "--json"])
            if arguments[1] == "screenshot":
                self.assertIn("--window", arguments)
                Path(arguments[-1]).write_bytes(image)
                return completed(json.dumps({"hwnd": 321, "width": 800, "height": 600}))
            self.assertEqual(arguments[1], "inspect")
            return completed(json.dumps({"windows": [{
                "hwnd": 321, "coordinateSpace": "physical-screen-pixels",
                "elements": [{"x": -80, "y": 12, "width": 800, "height": 600}],
            }]}))

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(MODULE, "_winapp_process", side_effect=winapp),
            redirect_stdout(StringIO()) as output,
        ):
            frame = str(Path(directory) / "frame.png")
            MODULE.main(["screenshot", frame, "--id", SANDBOX_ID, "--window", "321"])
        result = json.loads(output.getvalue())
        self.assertEqual((result["origin_x"], result["origin_y"]), (-80, 12))

    def test_changed_window_bounds_reject_click_before_injection(self):
        ready = {"running": True, "attached": True, "foreground_window": 321, "input_ready": True}
        with (
            patch.object(MODULE, "_visual_status", return_value=ready),
            patch.object(MODULE, "_window_bounds", return_value=(20, 30, 800, 600)),
            patch.object(MODULE, "_winapp_process") as process,
            redirect_stderr(StringIO()) as output,
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["click", "--id", SANDBOX_ID, "--window", "321", "--process", "20",
                             "--x", "1", "--y", "2", "--bounds", "0", "0", "800", "600"])
        self.assertEqual(json.loads(output.getvalue())["category"], "stale_screenshot")
        process.assert_not_called()

    def test_window_pid_mismatch_rejects_element_input(self):
        snapshot = {"running": True, "attached": True, "desktop": {},
                    "windows": [{"hwnd": 321, "processId": 200}]}
        with (
            patch.object(MODULE, "_winapp_process", return_value=completed(json.dumps(snapshot))) as process,
            redirect_stderr(StringIO()) as output,
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["invoke", "--id", SANDBOX_ID, "--window", "321", "--process", "20",
                             "--selector", "btn-1", "--action", "invoke"])
        self.assertEqual(json.loads(output.getvalue())["category"], "stale_window")
        process.assert_called_once()

    def test_literal_text_is_bound_to_observed_sandbox_window_and_kept_as_an_argument(self):
        with (
            patch.object(MODULE, "_visual_status", return_value={"running": True, "attached": True, "foreground_window": 321, "input_ready": True}),
            patch.object(MODULE, "_winapp_process", return_value=completed("{}")) as process,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(MODULE.main(["type", "--id", SANDBOX_ID, "--window", "321", "--process", "20", "--text=--on local"]), 0)
        process.assert_called_once_with(
            ["ui", "send-keys", "--on", "sandbox", "--expect-sandbox", SANDBOX_ID, "--json", "--window", "321",
             "--via", "send-input", "--verbatim", "--", "--on local"], timeout=30,
        )

    def test_window_change_aborts_input_before_winapp_injection(self):
        with (
            patch.object(MODULE, "_visual_status", return_value={"running": True, "attached": True, "foreground_window": 322, "input_ready": True}),
            patch.object(MODULE, "_winapp_process") as process,
            redirect_stderr(StringIO()) as output,
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["key", "--id", SANDBOX_ID, "--window", "321", "--process", "20", "--key", "Control_L+a"])
        self.assertEqual(json.loads(output.getvalue())["category"], "sandbox_not_ready")
        process.assert_not_called()

    def test_winapp_binding_error_keeps_upstream_code(self):
        refusal = json.dumps({"error": {
            "code": "sandbox_instance_mismatch",
            "message": "Wrong instance",
            "userAction": "Select the expected running Sandbox",
        }})
        with (
            patch.object(MODULE, "_winapp_process", return_value=subprocess.CompletedProcess([], 1, "", refusal)),
            redirect_stderr(StringIO()) as output,
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["status", "--id", SANDBOX_ID])
        result = json.loads(output.getvalue())
        self.assertEqual(result["winapp_code"], "sandbox_instance_mismatch")
        self.assertEqual(result["winapp_user_action"], "Select the expected running Sandbox")

    def test_native_list_does_not_require_visual_dependency(self):
        output = StringIO()
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [])),
            patch.object(MODULE, "_winapp_process") as visual,
            redirect_stdout(output),
        ):
            self.assertEqual(MODULE.main(["sandbox-list"]), 0)
        self.assertEqual(json.loads(output.getvalue())["environments"], [])
        visual.assert_not_called()

    def test_start_uses_native_wsb_with_inline_xml_and_returns_requested_id(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "settings.wsb"
            config.write_text("<Configuration><Networking>Disable</Networking></Configuration>", encoding="utf-8")
            output = StringIO()
            with (
                patch.object(MODULE, "_wsb_binary", return_value="wsb"),
                patch.object(MODULE, "_host_run", return_value=completed(json.dumps({
                    "WindowsSandboxEnvironments": [{"Id": SANDBOX_ID.upper()}],
                }))) as run,
                patch.object(MODULE, "_winapp_process") as visual,
                redirect_stdout(output),
            ):
                self.assertEqual(MODULE.main(["sandbox-start", "--id", SANDBOX_ID, "--config", str(config)]), 0)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:5], ["wsb", "start", "--id", SANDBOX_ID, "--config"])
        self.assertEqual(argv[6:], ["--raw"])
        settings = ElementTree.fromstring(argv[5])
        self.assertEqual(settings.findtext("Networking"), "Disable")
        self.assertEqual(settings.findtext("ClipboardRedirection"), "Disable")
        self.assertEqual(json.loads(output.getvalue())["sandbox_id"], SANDBOX_ID)
        visual.assert_not_called()

    def test_start_with_no_confirmed_id_reports_outcome_unknown_without_retry(self):
        output = StringIO()
        with (
            patch.object(MODULE, "_wsb_binary", return_value="wsb"),
            patch.object(MODULE, "_host_run", return_value=completed('{"Id":"different"}')) as run,
            redirect_stderr(output),
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["sandbox-start"])
        run.assert_called_once()
        result = json.loads(output.getvalue())
        self.assertEqual(result["category"], "sandbox_start_outcome_unknown")
        self.assertEqual(str(UUID(result["sandbox_id"])), run.call_args.args[0][3])

    def test_start_rejects_redirect_and_mapped_folder_settings_before_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "settings.wsb"
            for setting in ("<ClipboardRedirection>Enable</ClipboardRedirection>", "<MappedFolders/>", "<LogonCommand/>"):
                with self.subTest(setting=setting), patch.object(MODULE, "_host_run") as run:
                    config.write_text(f"<Configuration>{setting}</Configuration>", encoding="utf-8")
                    with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                        MODULE.main(["sandbox-start", "--config", str(config)])
                run.assert_not_called()

    def test_stop_targets_only_a_listed_id_and_needs_no_visual_dependency(self):
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.114.0", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_host_run", return_value=completed()) as run,
            patch.object(MODULE, "_winapp_process") as visual,
            redirect_stdout(StringIO()),
            redirect_stderr(StringIO()),
        ):
            with self.assertRaises(SystemExit):
                MODULE.main(["sandbox-stop", "01234567-1234-1234-1234-1234567890ab"])
            run.assert_not_called()
            self.assertEqual(MODULE.main(["sandbox-stop", SANDBOX_ID]), 0)
        run.assert_called_once_with(["wsb", "stop", "--id", SANDBOX_ID, "--raw"], timeout=30)
        visual.assert_not_called()

    def run_exec(self, response, *options, stderr=""):
        output = StringIO()
        with (
            patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8", [{"Id": SANDBOX_ID}])),
            patch.object(MODULE, "_host_run", return_value=completed(response, stderr)) as run,
            redirect_stdout(output), redirect_stderr(output),
        ):
            try:
                MODULE.main(["sandbox-exec", "--id", SANDBOX_ID, "--command", 'tool.exe "hello world"', *options])
            except SystemExit as error:
                self.assertEqual(error.code, 1)
        return json.loads(output.getvalue()), run

    def test_exec_uses_native_wsb_and_preserves_command(self):
        result, run = self.run_exec('{"ExitCode":0}', "--cwd", "C:\\Work Space")
        self.assertTrue(result["ok"])
        self.assertIsNone(result["stdout"])
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index("--command") + 1], 'tool.exe "hello world"')
        self.assertEqual(argv[argv.index("--run-as") + 1], "ExistingLogin")

    def test_exec_nonzero_is_structured_failure(self):
        result, _ = self.run_exec('{"ExitCode":7}')
        self.assertFalse(result["ok"])
        self.assertEqual(result["exit_code"], 7)
        self.assertEqual(result["category"], "guest_command_failed")

    def test_exec_rejects_incompatible_results(self):
        for value in ('{}', 'garbage', '{"ExitCode":true}', '{"ExitCode":"0"}'):
            with self.subTest(value=value):
                result, _ = self.run_exec(value)
                self.assertEqual(result["category"], "invalid_exec_result")

    def test_exec_does_not_accept_success_with_wsb_diagnostic(self):
        result, run = self.run_exec('{"ExitCode":0}', stderr="No active guest login")
        self.assertEqual(result["category"], "execution_outcome_unknown")
        self.assertNotIn("exit_code", result)
        run.assert_called_once()

    def test_exec_invalid_timeout_does_not_launch(self):
        result, run = self.run_exec('{"ExitCode":0}', "--timeout", "nan")
        self.assertEqual(result["category"], "invalid_input")
        run.assert_not_called()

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
                patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.0", [{"Id": SANDBOX_ID}])),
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
                patch.object(MODULE, "_sandbox_bootstrap", return_value=("wsb", "0.8.0", [{"Id": SANDBOX_ID}])),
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

if __name__ == "__main__":
    unittest.main()
