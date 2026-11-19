#!/usr/bin/env python3
"""Safe, observable Windows Sandbox adapter using wsb and WinApp CLI."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path, PureWindowsPath
from typing import NoReturn, Sequence
from uuid import UUID, uuid4
from xml.etree import ElementTree


MIN_WINAPP_VERSION = (0, 8, 0)
MAX_CAPTURED_OUTPUT = 16_384
DISABLED_REDIRECTIONS = ("AudioInput", "VideoInput", "PrinterRedirection", "ClipboardRedirection")
START_OPTIONS = {
    "vGPU": {"Default", "Enable", "Disable"},
    "Networking": {"Default", "Enable", "Disable"},
    "ProtectedClient": {"Default", "Enable", "Disable"},
    **{option: {"Disable"} for option in DISABLED_REDIRECTIONS},
}

class AdapterError(RuntimeError):
    def __init__(self, category: str, message: str, **details: object):
        super().__init__(message)
        self.category = category
        self.details = details


def _bounded(value: str) -> str:
    value = value.strip()
    if len(value) <= MAX_CAPTURED_OUTPUT:
        return value
    return value[:MAX_CAPTURED_OUTPUT] + "...<truncated>"


def _emit(operation: str, **details: object) -> None:
    # ASCII-only JSON survives Windows console code pages and remains lossless after JSON decoding.
    print(json.dumps({"ok": True, "operation": operation, **details}, ensure_ascii=True))


def _fail(operation: str, error: Exception) -> NoReturn:
    category = error.category if isinstance(error, AdapterError) else "adapter_error"
    payload = {
        "ok": False,
        "operation": operation,
        "category": category,
        "message": _bounded(str(error)),
        **(error.details if isinstance(error, AdapterError) else {}),
    }
    print(json.dumps(payload, ensure_ascii=True), file=sys.stderr)
    raise SystemExit(1)


def _sandbox_id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise AdapterError("invalid_input", "sandbox id must be a UUID") from error


def _require_running_sandbox(environments: Sequence[object], sandbox_id: str) -> None:
    running_ids = {
        str(environment.get("Id", "")).lower()
        for environment in environments
        if isinstance(environment, dict)
    }
    if sandbox_id.lower() not in running_ids:
        raise AdapterError("sandbox_not_found", f"sandbox is not running: {sandbox_id}")


def _host_run(command: Sequence[str], *, timeout: float = 30) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            list(command),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8-sig",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
    except FileNotFoundError as error:
        raise AdapterError("dependency_missing", f"host executable not found: {command[0]}") from error
    except subprocess.TimeoutExpired as error:
        raise AdapterError("timeout", f"host command timed out after {timeout:g}s") from error
    if result.returncode != 0:
        raise AdapterError("host_command_error", _bounded(result.stderr or result.stdout))
    return result


def _wsb_binary() -> str:
    if os.name != "nt":
        raise AdapterError("unsupported_platform", "Windows Sandbox is available only on Windows")
    wsb = shutil.which("wsb.exe") or shutil.which("wsb")
    if not wsb:
        raise AdapterError(
            "sandbox_upgrade_required",
            "wsb is unavailable; upgrade to the Store-delivered Windows Sandbox runtime",
        )
    return wsb


def _sandbox_bootstrap(*, require_share: bool = False) -> tuple[str, str, list[object]]:
    wsb = _wsb_binary()
    version = _bounded(_host_run([wsb, "--version"], timeout=10).stdout)
    if require_share:
        share_help = _host_run([wsb, "share", "--help"], timeout=10).stdout
        required = ("--host-path", "--sandbox-path", "--allow-write", "--raw")
        missing = [option for option in required if option not in share_help]
        if missing:
            raise AdapterError(
                "sandbox_upgrade_required",
                f"wsb share is missing required options: {', '.join(missing)}",
            )
    raw = _host_run([wsb, "list", "--raw"], timeout=20).stdout
    try:
        payload = json.loads(raw)
        environments = payload["WindowsSandboxEnvironments"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise AdapterError("sandbox_bootstrap_failed", "wsb list returned an incompatible JSON document") from error
    if not isinstance(environments, list):
        raise AdapterError("sandbox_bootstrap_failed", "wsb environment list is not an array")
    return wsb, version, environments


def _winapp_process(arguments: Sequence[str], *, timeout: float) -> subprocess.CompletedProcess[str]:
    binary = shutil.which("winapp.exe")
    if not binary:
        raise AdapterError("dependency_missing", "Install WinApp CLI 0.8.0 or newer for visual control")
    try:
        return subprocess.run(
            [binary, *arguments],
            capture_output=True,
            encoding="utf-8-sig",
            errors="replace",
            timeout=timeout,
            shell=False,
            env={**os.environ, "WINAPP_CLI_TELEMETRY_OPTOUT": "1"},
        )
    except subprocess.TimeoutExpired as error:
        raise AdapterError("winapp_timeout", "WinApp CLI timed out; the operation may have run") from error


def _winapp_request(sandbox_id: str, command: Sequence[str], *, timeout: float = 30) -> dict | list:
    area, verb, *options = command
    target = ["--on", "sandbox"] if area == "ui" else ["sandbox"]
    # Options precede any `--` delimiter in the operation arguments.
    result = _winapp_process(
        [area, verb, *target, "--expect-sandbox", sandbox_id, "--json", *options], timeout=timeout,
    )
    if result.returncode:
        try:
            error = json.loads(result.stderr or result.stdout)["error"]
            message = error["message"]
            code = error["code"]
        except (KeyError, ValueError, TypeError):
            pass
        else:
            if isinstance(message, str) and isinstance(code, str):
                details = {"winapp_code": _bounded(code)}
                if isinstance(error.get("userAction"), str):
                    details["winapp_user_action"] = _bounded(error["userAction"])
                raise AdapterError("winapp_error", message, **details)
        raise AdapterError("winapp_error", _bounded(result.stderr or result.stdout or f"WinApp CLI exited {result.returncode}"))
    if len(result.stdout) > 1024 * 1024:
        raise AdapterError("invalid_winapp_result", "WinApp CLI returned too much UI state")
    try:
        payload = json.loads(result.stdout)
    except ValueError as error:
        raise AdapterError("invalid_winapp_result", "WinApp CLI did not return JSON") from error
    expected = list if verb == "list-windows" else dict
    if not isinstance(payload, expected) or (isinstance(payload, dict) and "error" in payload):
        raise AdapterError("invalid_winapp_result", "WinApp CLI returned an unexpected JSON result")
    return payload


def cmd_doctor(_args: argparse.Namespace) -> None:
    _wsb, wsb_version, environments = _sandbox_bootstrap(require_share=True)
    native = {
        "wsb_version": wsb_version,
        "running_sandboxes": len(environments),
        "command_capabilities": ["sandbox-lifecycle", "sandbox-share", "sandbox-exec", "sandbox-ip"],
    }
    try:
        result = _winapp_process(["--version"], timeout=10)
        match = re.search(r"(?m)^\s*(\d+)\.(\d+)\.(\d+)[ \t]*$", result.stdout)
        if result.returncode or match is None:
            raise AdapterError("incompatible_dependency", "Unable to read the WinApp CLI version")
        if tuple(map(int, match.groups())) < MIN_WINAPP_VERSION:
            raise AdapterError("incompatible_dependency", "WinApp CLI 0.8.0 or newer is required for --expect-sandbox")
    except AdapterError as error:
        raise AdapterError(error.category, str(error), **native, visual_available=False) from error
    _emit("doctor", **native, winapp_version=match.group().strip(), visual_available=True)


def _visual_status(sandbox_id: str, window: int | None = None, process: int | None = None) -> dict:
    snapshot = _winapp_request(sandbox_id, ["target", "snapshot"], timeout=20)
    running = snapshot.get("running")
    attached = snapshot.get("attached")
    desktop = snapshot.get("desktop")
    windows = snapshot.get("windows") or []
    if type(running) is not bool or type(attached) is not bool or not isinstance(desktop, dict) or not isinstance(windows, list):
        raise AdapterError("invalid_winapp_result", "WinApp CLI did not return Sandbox readiness")
    if window is not None:
        if not running or not attached:
            raise AdapterError("sandbox_not_ready", "The selected guest is disconnected")
        matches = [item for item in windows if isinstance(item, dict) and item.get("hwnd") == window]
        if len(matches) != 1 or matches[0].get("processId") != process:
            raise AdapterError("stale_window", "The selected guest window closed or changed")
    foreground = [
        window["hwnd"] for window in windows
        if isinstance(window, dict) and window.get("isForeground") is True
        and type(window.get("hwnd")) is int and window["hwnd"] > 0
    ]
    return dict(
        running=running,
        attached=attached,
        desktop_rendered=desktop.get("rendered") is True,
        desktop_minimized=desktop.get("minimized") is True,
        input_ready=desktop.get("effectiveInputReady") is True,
        capture_ready=desktop.get("effectiveCaptureReady") is True,
        foreground_window=foreground[0] if attached and len(foreground) == 1 else None,
    )


def cmd_status(args: argparse.Namespace) -> None:
    _emit("status", **_visual_status(_sandbox_id(args.id)))


def _png_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as png:
        header = png.read(24)
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise AdapterError("invalid_screenshot", "WinApp CLI did not write a valid PNG header")
    return struct.unpack(">II", header[16:24])


def _screenshot_origin(payload: dict, width: int, height: int) -> tuple[int, int]:
    try:
        coordinates = payload["coordinates"]
        left, top, right, bottom = (coordinates["sourceBounds"][edge] for edge in ("left", "top", "right", "bottom"))
        content = tuple(coordinates["contentRect"][edge] for edge in ("left", "top", "right", "bottom"))
        if any(type(edge) is not int for edge in (left, top, right, bottom, *content)):
            raise ValueError("non-integer screenshot bounds")
        if coordinates["space"] != "screen-physical-pixels" or (right - left, bottom - top) != (width, height):
            raise ValueError("unexpected screen coordinate mapping")
        if content != (0, 0, width, height) or width <= 0 or height <= 0:
            raise ValueError("unexpected screenshot content bounds")
    except (KeyError, TypeError, ValueError) as error:
        raise AdapterError("invalid_screenshot", "WinApp CLI did not return native desktop coordinates for this PNG") from error
    return left, top


def cmd_screenshot(args: argparse.Namespace) -> None:
    if not 0 < args.timeout <= 300:
        raise AdapterError("invalid_input", "timeout must be between 0 and 300 seconds")
    sandbox_id = _sandbox_id(args.id)
    path = Path(args.path).expanduser().absolute()
    if path.suffix.lower() != ".png" or path.exists() or path.is_symlink() or not path.parent.is_dir():
        raise AdapterError("invalid_input", "Screenshot requires a new .png path in an existing directory")
    if args.window is not None:
        window = args.window
        payload = _winapp_request(sandbox_id, [
            "ui", "screenshot", "--window", str(window), "--output", str(path)
        ], timeout=args.timeout)
        width, height = _png_dimensions(path)
        if payload.get("hwnd") != window or payload.get("windows"):
            raise AdapterError("invalid_screenshot", "Expected a single window image; select the owned dialog separately")
        if (payload.get("width"), payload.get("height")) != (width, height):
            raise AdapterError("invalid_screenshot", "The reported screenshot dimensions do not match")
        try:
            bounds = _window_bounds(sandbox_id, window)
        except AdapterError as error:
            if error.category not in ("invalid_screenshot", "invalid_winapp_result"):
                raise
            bounds = None
        origin = bounds[:2] if bounds and bounds[2:] == (width, height) else (None, None)
        _emit("screenshot", width=width, height=height, origin_x=origin[0], origin_y=origin[1])
        return
    payload = _winapp_request(sandbox_id, ["target", "screenshot", "--output", str(path)], timeout=args.timeout)
    width, height = _png_dimensions(path)
    origin_x, origin_y = _screenshot_origin(payload, width, height)
    status = _visual_status(sandbox_id)
    if not status["running"] or not status["attached"]:
        raise AdapterError("sandbox_not_ready", "Sandbox detached before the screenshot observation completed")
    _emit("screenshot", path=str(path), width=width, height=height, origin_x=origin_x, origin_y=origin_y,
          foreground_window=status["foreground_window"])


EDGE_DOCUMENT = ("--type", "Document", "--", "RootWebArea")


def _inspect_window(sandbox_id: str, window: int, depth: int, scope: Sequence[str] = ()) -> dict:
    payload = _winapp_request(sandbox_id, [
        "ui", "inspect", "--window", str(window), "--depth", str(depth), "--hide-offscreen", *scope,
    ])
    windows = payload.get("windows")
    if not isinstance(windows, list):
        raise AdapterError("invalid_winapp_result", "Missing window accessibility state")
    matches = [item for item in windows if isinstance(item, dict) and item.get("hwnd") == window]
    if len(matches) != 1 or not isinstance(matches[0].get("elements"), list):
        raise AdapterError("invalid_winapp_result", "Missing accessibility state for the selected guest window")
    return matches[0]


def _window_bounds(sandbox_id: str, window: int) -> tuple[int, int, int, int]:
    state = _inspect_window(sandbox_id, window, 1)
    roots = state["elements"]
    if state.get("coordinateSpace") == "physical-screen-pixels" and len(roots) == 1 and isinstance(roots[0], dict):
        root = roots[0]
        bounds = tuple(root.get(edge) for edge in ("x", "y", "width", "height"))
        if all(type(value) is int for value in bounds) and min(bounds[2:]) > 0:
            return bounds
    raise AdapterError("invalid_screenshot", "Unable to establish the guest window bounds")


def cmd_list_windows(args: argparse.Namespace) -> None:
    windows = _winapp_request(_sandbox_id(args.id), ["ui", "list-windows"], timeout=240)
    _emit("list-windows", windows=windows)


def _walk_elements(elements: Sequence[dict]):
    for element in elements:
        yield element
        yield from _walk_elements(element.get("children", []))


def _is_edge_document(element: dict) -> bool:
    return element.get("type") == "Document" and element.get("automationId") == "RootWebArea"


def _include_edge_document(sandbox_id: str, window: int, elements: list[dict]) -> str | None:
    try:
        scoped = _inspect_window(sandbox_id, window, 8, EDGE_DOCUMENT)["elements"]
    except AdapterError as error:
        # Edge can expose a window without a uniquely targetable web document.
        if error.details.get("winapp_code") in ("element_not_found", "ambiguous_selector"):
            return None
        raise
    if len(scoped) != 1 or not _is_edge_document(scoped[0]):
        raise AdapterError("invalid_winapp_result", "Expected the selected Edge document subtree")
    document = scoped[0]
    existing = next((element for element in _walk_elements(elements) if _is_edge_document(element)), None)
    if existing is None:
        elements.insert(0, document)
    else:
        existing.clear()
        existing.update(document)

    if any(element.get("hasMoreChildren") for element in _walk_elements([document])):
        # The document's UIA text range includes descendants omitted from the tree snapshot.
        value = _winapp_request(sandbox_id, ["ui", "get-value", "--window", str(window), *EDGE_DOCUMENT])
        text = value.get("text")
        if not isinstance(text, str):
            raise AdapterError("invalid_winapp_result", "WinApp CLI did not return Edge document text")
        if text.strip() and text.strip() != document.get("name"):
            return _bounded(text)
    return None


def cmd_inspect(args: argparse.Namespace) -> None:
    sandbox_id = _sandbox_id(args.id)
    elements = _inspect_window(sandbox_id, args.window, 8)["elements"]
    text = _include_edge_document(sandbox_id, args.window, elements) if args.document else None
    if text is None:
        _emit("inspect", elements=elements)
    else:
        _emit("inspect", elements=elements, document_text=text)


def cmd_check_window(args: argparse.Namespace) -> None:
    _visual_status(_sandbox_id(args.id), args.window, args.process)
    _emit("check-window")


def _key_sequence(value: str) -> str:
    aliases = {
        "control": "ctrl", "control_l": "ctrl", "control_r": "ctrl", "return": "enter",
        "escape": "esc", "prior": "pageup", "next": "pagedown", "alt_l": "alt", "alt_r": "alt",
        "shift_l": "shift", "shift_r": "shift",
    }
    parts = [part.strip().lower() for part in value.split("+")]
    keys = [aliases.get(part, part) for part in parts]
    punctuation = {
        "period": 0xBE, "greater": 0xBE, "comma": 0xBC, "less": 0xBC, "slash": 0xBF, "question": 0xBF,
        "numpad_add": 0x6B, "numpad_subtract": 0x6D, "numpad_multiply": 0x6A,
        "numpad_divide": 0x6F, "numpad_decimal": 0x6E,
        "kp_add": 0x6B, "kp_subtract": 0x6D, "kp_multiply": 0x6A, "kp_divide": 0x6F, "kp_decimal": 0x6E,
    }
    numpad = re.fullmatch(r"(?:kp|numpad)_([0-9])", keys[-1])
    virtual_key = 0x60 + int(numpad[1]) if numpad else punctuation.get(keys[-1])
    modifiers = {"ctrl", "alt", "shift"}
    named = {"enter", "tab", "esc", "space", "backspace", "delete", "insert", "home", "end",
             "up", "down", "left", "right", "pageup", "pagedown"}
    primary = keys[-1]
    if (len(keys) > 4 or len(set(keys)) != len(keys) or not set(keys[:-1]) <= modifiers
            or (virtual_key is None and primary not in named and re.fullmatch(r"[a-z0-9]|f(?:[1-9]|1[0-2])", primary) is None)):
        raise AdapterError("invalid_input", "Use a supported key with optional Ctrl, Alt or Shift modifiers")
    if virtual_key is not None:
        keys[-1] = f"vk=0x{virtual_key:02x}"
    return "+".join(keys)


def cmd_visual_input(args: argparse.Namespace) -> None:
    sandbox_id = _sandbox_id(args.id)
    operation = args.operation
    target = ["--window", str(args.window)]
    if operation == "click":
        command = ["click", *target]
        if args.button == "right":
            command.append("--right")
        if args.count == 2:
            command.append("--double")
        if args.selector is not None:
            command.extend(["--", args.selector])
        elif args.x is None or args.y is None:
            raise AdapterError("invalid_input", "Click requires a selector or two coordinates")
        else:
            command.append(f"--at={args.x},{args.y}")
    elif operation == "drag":
        command = ["drag", *target, "--", f"{args.from_x},{args.from_y}", f"{args.to_x},{args.to_y}"]
    elif operation == "activate":
        command = ["focus", *target]
    elif operation == "set-value":
        command = ["set-value", *target, "--", args.selector, args.value]
    elif operation == "invoke":
        command = ["invoke", *target, "--action", args.action, "--", args.selector]
    else:
        if operation == "scroll":
            if not args.selector.strip() or "\x00" in args.selector or not args.notches or abs(args.notches) > 270:
                raise AdapterError("invalid_input", "Scroll requires a selector and 1 to 270 signed wheel notches")
            wheel = "--wheel-horizontal" if args.horizontal else "--wheel"
            command = ["scroll", *target, wheel, str(args.notches), "--", args.selector]
        elif operation == "key":
            command = ["send-keys", *target, "--via", "send-input", "--", _key_sequence(args.key)]
        else:
            if not args.text or len(args.text) > 4096 or re.search(r"[\x00-\x1f\x7f]", args.text):
                raise AdapterError("invalid_input", "Use 1 to 4096 literal characters without control keys")
            command = ["send-keys", *target, "--via", "send-input", "--verbatim", "--", args.text]
    status = _visual_status(sandbox_id, args.window, args.process)
    if not status["running"] or not status["attached"]:
        raise AdapterError("sandbox_not_ready", "The selected guest is disconnected")
    physical = operation not in ("invoke", "set-value")
    needs_foreground = operation in ("key", "type", "drag") or (operation == "click" and args.selector is None)
    if physical and (not status["input_ready"] or (needs_foreground and status["foreground_window"] != args.window)):
        raise AdapterError("sandbox_not_ready", "The guest window is not ready for input; activate or reobserve it")
    if operation in ("click", "drag") and args.bounds is not None:
        if tuple(args.bounds) != _window_bounds(sandbox_id, args.window):
            raise AdapterError("stale_screenshot", "The window changed position or size; capture it again")
    _winapp_request(sandbox_id, ["ui", *command])
    _emit(operation)


def _add_visual_commands(subparsers) -> None:
    subparsers.add_parser("doctor").set_defaults(handler=cmd_doctor)
    status = subparsers.add_parser("status", help="inspect WinApp CLI agent and guest desktop readiness")
    status.add_argument("--id", required=True)
    status.set_defaults(handler=cmd_status)
    screenshot = subparsers.add_parser("screenshot")
    screenshot.add_argument("--id", required=True)
    screenshot.add_argument("--window", type=int)
    screenshot.add_argument("path")
    screenshot.add_argument("--timeout", type=float, default=45)
    screenshot.set_defaults(handler=cmd_screenshot)

    click = subparsers.add_parser("click")
    click.add_argument("--x", type=int)
    click.add_argument("--y", type=int)
    click.add_argument("--selector")
    click.add_argument("--button", choices=("left", "right"), default="left")
    click.add_argument("--count", type=int, choices=(1, 2), default=1)
    drag = subparsers.add_parser("drag")
    for coordinate in ("from-x", "from-y", "to-x", "to-y"):
        drag.add_argument(f"--{coordinate}", type=int, required=True)
    for pointer in (click, drag):
        pointer.add_argument("--bounds", type=int, nargs=4)
    scroll = subparsers.add_parser("scroll")
    scroll.add_argument("--selector", required=True)
    scroll.add_argument("--notches", type=int, required=True)
    scroll.add_argument("--horizontal", action="store_true")
    key = subparsers.add_parser("key")
    key.add_argument("--key", required=True)
    literal = subparsers.add_parser("type")
    literal.add_argument("--text", required=True)
    activate = subparsers.add_parser("activate")
    set_value = subparsers.add_parser("set-value")
    set_value.add_argument("--selector", required=True)
    set_value.add_argument("--value", required=True)
    invoke = subparsers.add_parser("invoke")
    invoke.add_argument("--selector", required=True)
    invoke.add_argument("--action", required=True, choices=("invoke", "select", "toggle", "expand", "collapse"))
    for command in (click, drag, scroll, key, literal, activate, set_value, invoke):
        command.add_argument("--window", type=int, required=True)
        command.add_argument("--process", type=int, required=True)
        command.add_argument("--id", required=True)
        command.set_defaults(handler=cmd_visual_input)
    for verb, handler in (("list-windows", cmd_list_windows), ("inspect", cmd_inspect), ("check-window", cmd_check_window)):
        command = subparsers.add_parser(verb)
        command.add_argument("--id", required=True)
        command.set_defaults(handler=handler)
        if verb != "list-windows":
            command.add_argument("--window", type=int, required=True)
        if verb == "inspect":
            command.add_argument("--document", action="store_true")
        if verb == "check-window":
            command.add_argument("--process", type=int, required=True)


def _start_configuration(file: str | None) -> str:
    settings = dict.fromkeys(DISABLED_REDIRECTIONS, "Disable")
    if file:
        try:
            source = ElementTree.parse(Path(file).expanduser()).getroot()
        except ElementTree.ParseError as error:
            raise AdapterError("invalid_input", "Sandbox configuration file must contain valid XML") from error
        if source.tag != "Configuration" or source.attrib or (source.text or "").strip():
            raise AdapterError("invalid_input", "Sandbox configuration must use a Configuration root")
        seen = set()
        for item in source:
            if item.tag in seen or item.attrib or len(item) or (item.tail or "").strip():
                raise AdapterError("invalid_input", "Sandbox configuration must contain unique, simple settings")
            value = (item.text or "").strip()
            if item.tag == "MemoryInMB":
                allowed = re.fullmatch(r"[1-9][0-9]*", value) is not None
            else:
                allowed = value in START_OPTIONS.get(item.tag, ())
            if not allowed:
                raise AdapterError("invalid_input", f"Unsupported Sandbox startup setting or value: {item.tag}")
            seen.add(item.tag)
            settings[item.tag] = value

    config = ElementTree.Element("Configuration")
    for tag, value in settings.items():
        ElementTree.SubElement(config, tag).text = value
    return ElementTree.tostring(config, encoding="unicode")


def cmd_sandbox_start(args: argparse.Namespace) -> None:
    if not 0 < args.timeout <= 300:
        raise AdapterError("invalid_input", "timeout must be between 0 and 300 seconds")
    sandbox_id = _sandbox_id(args.id) if args.id else str(uuid4())
    config = _start_configuration(args.config)
    wsb = _wsb_binary()
    try:
        result = _host_run([wsb, "start", "--id", sandbox_id, "--config", config, "--raw"], timeout=args.timeout)
    except AdapterError as error:
        if error.category != "timeout":
            raise
        raise AdapterError(
            "sandbox_start_outcome_unknown", "wsb start timed out; check sandbox-list for the requested ID before retrying",
            sandbox_id=sandbox_id,
        ) from error

    try:
        payload = json.loads(result.stdout)
        if "Id" in payload:
            reported_ids = [payload["Id"]]
        else:
            reported_ids = [environment["Id"] for environment in payload["WindowsSandboxEnvironments"]]
        if result.stderr.strip() or len(reported_ids) != 1:
            raise ValueError("start did not confirm the requested ID")
        reported_id = reported_ids[0]
        if not isinstance(reported_id, str) or _sandbox_id(reported_id) != sandbox_id:
            raise ValueError("start returned an unexpected ID")
    except (KeyError, TypeError, ValueError, AdapterError) as error:
        raise AdapterError(
            "sandbox_start_outcome_unknown", "wsb start did not confirm the requested ID; check sandbox-list before retrying",
            sandbox_id=sandbox_id,
        ) from error
    _emit("sandbox-start", sandbox_id=sandbox_id)


def cmd_sandbox_list(args: argparse.Namespace) -> None:
    _wsb, version, environments = _sandbox_bootstrap()
    _emit("sandbox-list", wsb_version=version, count=len(environments), environments=environments)


def _sandbox_path(value: str) -> str:
    path = PureWindowsPath(value)
    if not re.fullmatch(r"[A-Za-z]:\\.*", value) or not path.is_absolute():
        raise AdapterError("invalid_input", "sandbox path must be an absolute drive path such as C:\\DebugWorkspace")
    if ".." in path.parts:
        raise AdapterError("invalid_input", "sandbox path must not contain parent traversal")
    if path == PureWindowsPath(path.anchor):
        raise AdapterError("invalid_input", "sandbox path must not be a filesystem root")
    return str(path)


def _shared_host_directory(value: str) -> Path:
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise AdapterError("invalid_input", "host path must be an existing directory")
    if path.parent == path:
        raise AdapterError("invalid_input", "host path must not be a filesystem root")
    return path


def cmd_sandbox_share(args: argparse.Namespace) -> None:
    wsb, _version, environments = _sandbox_bootstrap(require_share=True)
    sandbox_id = _sandbox_id(args.id)
    _require_running_sandbox(environments, sandbox_id)
    host_path = _shared_host_directory(args.host_path)
    sandbox_path = _sandbox_path(args.sandbox_path)
    command = [
        wsb,
        "share",
        "--id",
        sandbox_id,
        "--host-path",
        str(host_path),
        "--sandbox-path",
        sandbox_path,
    ]
    if args.allow_write:
        command.append("--allow-write")
    command.append("--raw")
    result = _host_run(command, timeout=args.timeout)
    _emit(
        "sandbox-share",
        sandbox_id=sandbox_id,
        host_path=str(host_path),
        sandbox_path=sandbox_path,
        mode="read-write" if args.allow_write else "read-only",
        response=_bounded(result.stdout),
    )


def cmd_sandbox_stop(args: argparse.Namespace) -> None:
    wsb, _version, environments = _sandbox_bootstrap()
    sandbox_id = _sandbox_id(args.id)
    _require_running_sandbox(environments, sandbox_id)
    _host_run([wsb, "stop", "--id", sandbox_id, "--raw"], timeout=30)
    _emit("sandbox-stop", sandbox_id=sandbox_id)


def cmd_sandbox_exec(args: argparse.Namespace) -> None:
    if not args.command.strip() or "\x00" in args.command:
        raise AdapterError("invalid_input", "command must be non-empty and NUL-free")
    if not 0 < args.timeout <= 300:
        raise AdapterError("invalid_input", "timeout must be between 0 and 300 seconds")
    if args.cwd:
        path = PureWindowsPath(args.cwd)
        if not path.is_absolute() or not re.fullmatch(r"[A-Za-z]:\\.*", args.cwd) or ".." in path.parts:
            raise AdapterError("invalid_input", "cwd must be an absolute guest drive path without parent traversal")
    wsb, _version, environments = _sandbox_bootstrap()
    sandbox_id = _sandbox_id(args.id)
    _require_running_sandbox(environments, sandbox_id)
    command = [wsb, "exec", "--id", sandbox_id, "--command", args.command, "--run-as", args.run_as, "--raw"]
    if args.cwd:
        command.extend(["--working-directory", args.cwd])
    started = time.monotonic()
    try:
        result = _host_run(command, timeout=args.timeout)
    except AdapterError as error:
        raise AdapterError("execution_outcome_unknown", "wsb execution did not return a result; the guest process may still be running. Do not retry blindly: " + str(error)) from error
    if result.stderr.strip():
        raise AdapterError("execution_outcome_unknown", "wsb exec reported an error: " + _bounded(result.stderr))
    try:
        payload = json.loads(result.stdout)
        exit_code = payload["ExitCode"]
        if type(exit_code) is not int:
            raise TypeError("ExitCode must be an integer")
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise AdapterError("invalid_exec_result", "wsb exec did not return an integer ExitCode; execution outcome is unknown") from error
    details = dict(exit_code=exit_code, elapsed_ms=round((time.monotonic() - started) * 1000), stdout=None, stderr=None)
    if exit_code != 0:
        raise AdapterError("guest_command_failed", f"guest command exited with code {exit_code}", **details)
    _emit(args.operation, **details)


def cmd_launch_app(args: argparse.Namespace) -> None:
    # Use the guest shell's process launcher because wsb waits for the command
    # process to exit. The fixed command accepts only a single executable.
    app = args.app
    filename = re.fullmatch(r'[\w .()-]+\.exe', app, re.IGNORECASE)
    drive_path = re.fullmatch(r'[A-Za-z]:\\[^<>:"|?*/\x00-\x1f]+\.exe', app, re.IGNORECASE)
    if not (filename or drive_path) or ".." in PureWindowsPath(app).parts:
        raise AdapterError("invalid_input", "Use an executable name or a drive-absolute guest .exe path")
    quoted = "'" + app.replace("'", "''") + "'"
    script = "try { Start-Process -FilePath " + quoted + " -ErrorAction Stop; exit 0 } catch { exit 1 }"
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    args.command = "powershell.exe -NoProfile -NonInteractive -EncodedCommand " + encoded
    args.run_as = "ExistingLogin"
    args.timeout = 30
    args.cwd = None
    cmd_sandbox_exec(args)


def cmd_sandbox_ip(args: argparse.Namespace) -> None:
    wsb, _version, environments = _sandbox_bootstrap()
    sandbox_id = _sandbox_id(args.id)
    _require_running_sandbox(environments, sandbox_id)
    result = _host_run([wsb, "ip", "--id", sandbox_id, "--raw"], timeout=15)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AdapterError("invalid_ip_result", "wsb ip returned invalid JSON") from error
    _emit("sandbox-ip", result=payload)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)
    _add_visual_commands(subparsers)

    subparsers.add_parser("sandbox-list").set_defaults(handler=cmd_sandbox_list)
    execute = subparsers.add_parser("sandbox-exec", help="execute a guest command through wsb; returns exit code, not stdout")
    execute.add_argument("--id", required=True)
    execute.add_argument("--command", required=True)
    execute.add_argument("--cwd")
    execute.add_argument("--run-as", choices=("ExistingLogin", "System"), default="ExistingLogin")
    execute.add_argument("--timeout", type=float, default=30)
    execute.set_defaults(handler=cmd_sandbox_exec)
    launch = subparsers.add_parser("launch-app")
    launch.add_argument("--id", required=True)
    launch.add_argument("--app", required=True)
    launch.set_defaults(handler=cmd_launch_app)
    ip = subparsers.add_parser("sandbox-ip")
    ip.add_argument("--id", required=True)
    ip.set_defaults(handler=cmd_sandbox_ip)
    sandbox_start = subparsers.add_parser("sandbox-start")
    sandbox_start.add_argument("--id")
    sandbox_start.add_argument("--config", metavar="FILE", help="read startup settings from a Windows Sandbox XML file")
    sandbox_start.add_argument("--timeout", type=float, default=45)
    sandbox_start.set_defaults(handler=cmd_sandbox_start)

    sandbox_share = subparsers.add_parser("sandbox-share")
    sandbox_share.add_argument("--id", required=True)
    sandbox_share.add_argument("--host-path", required=True)
    sandbox_share.add_argument("--sandbox-path", required=True)
    sandbox_share.add_argument("--allow-write", action="store_true")
    sandbox_share.add_argument("--timeout", type=float, default=30)
    sandbox_share.set_defaults(handler=cmd_sandbox_share)

    sandbox_stop = subparsers.add_parser("sandbox-stop")
    sandbox_stop.add_argument("id")
    sandbox_stop.set_defaults(handler=cmd_sandbox_stop)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except (AdapterError, OSError, ValueError) as error:
        _fail(args.operation, error)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
