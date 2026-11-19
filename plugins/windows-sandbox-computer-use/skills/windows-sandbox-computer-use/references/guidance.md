# Guest app workflow

Initialize from SKILL.md. Use the persistent Node REPL for app interaction. Discovery, app selection and observation display their results internally.

## Discover and select

```js
globalThis.inventory = await sandboxCua.getState();
```

Choose a single returned window by app and title and store its entry as `selectedWindow`. Use `listWindows()` to find an owned dialog or recover after launch. To open an installed guest app, call `sandboxCua.computer.launch_app({ app: 'notepad.exe' })`, then refresh inventory before selecting its window.

```js
globalThis.app = await sandboxCua.getApp({ windowId: selectedWindow.id });
```

This displays the initial accessibility tree. Use control indexes from the latest tree when available. Use the window screenshot for custom controls, charts, artwork and when the tree lacks the needed detail. An app screenshot may bring its window to the foreground.

## Act and observe

Use the index displayed for the desired control. Read state after the action before making the next decision:

```js
await app.click(12);
await app.getAXState();
```

Use `getScreenshot()` or `getAXStateAndScreenshot()` when you need pixels. Inspect the displayed image in one cell, then act on those window-relative coordinates:

```js
await app.click([420, 260]);
await app.getScreenshot();
```

Before entering text, establish focus in the editable work surface. For keyboard input, activate the selected window if necessary through `sandboxCua.computer.activate_window({ window: selectedWindow })` and observe focus again. Type literal text with `typeText`; send Enter, Tab and shortcuts with `pressKey`. Use `setValue` for editable UI Automation controls that expose a value.

Batch actions only when each next action has an established target and outcome does not affect the choice, such as typing into observed focus and then using a known Enter shortcut. Element indexes and image coordinates require a current observation. Refresh after an action, focus change, modal, resize, another workflow's interaction or session reset.

## Recovery and completion

- When a modal blocks the selected window, refresh the inventory and bind the modal by its returned ID. Return to the original window once the modal closes.
- If input fails, reobserve the affected app before deciding whether to repeat it. If binding failed, select a fresh guest window. Use `sandboxCua.sandbox.status()` for connection or readiness errors.
- Stop input immediately on interruption, a lock screen or a security prompt. Recover using a fresh observation.
- Complete the task when the displayed app state shows the requested result. Report it in the current chat. End the Sandbox itself only when authorized.
