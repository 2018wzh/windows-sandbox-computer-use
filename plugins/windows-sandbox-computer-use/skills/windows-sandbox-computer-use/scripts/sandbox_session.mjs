import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);
const adapter = fileURLToPath(new URL('./sandbox_cua.py', import.meta.url));

function sessionError(category, message) {
  return Object.assign(new Error(message), { category });
}

function unsupported(message) {
  throw sessionError('unsupported_capability', message);
}

async function runAdapter(argv, { python = 'python' } = {}) {
  const timeoutAt = argv.indexOf('--timeout');
  const timeout = timeoutAt === -1 ? 75 : Math.max(75, Number(argv[timeoutAt + 1]) + 40);
  try {
    const { stdout } = await execFileAsync(python, [adapter, ...argv], {
      timeout: (argv[0] === 'list-windows' ? 275 : timeout) * 1000,
      maxBuffer: 8 * 1024 * 1024,
      windowsHide: true,
      encoding: 'utf8',
    });
    const result = JSON.parse(stdout);
    if (result.ok !== true) throw new Error('Adapter returned an unsuccessful response');
    return result;
  } catch (cause) {
    let result;
    try { result = JSON.parse(cause.stderr); } catch { /* The tool may have failed before emitting JSON. */ }
    const error = new Error(result?.message ?? 'Unable to get a result from the Sandbox adapter', { cause });
    error.category = result?.category ?? 'adapter_transport_error';
    error.result = result;
    throw error;
  }
}

const scrollDirections = {
  up: [-1, false], down: [1, false], left: [-1, true], right: [1, true],
};
const secondaryActions = {
  Invoke: 'invoke', Select: 'select', Toggle: 'toggle', Expand: 'expand', Collapse: 'collapse',
};

function elementActions(element) {
  const actions = [];
  if (element.isInvokable === true) actions.push('Invoke');
  if (element.isSelectable === true || typeof element.isSelected === 'boolean') actions.push('Select');
  if (typeof element.toggleState === 'string') actions.push('Toggle');
  const expand = element.expandState?.toLowerCase();
  if (expand === 'expanded' || expand === 'partiallyexpanded') actions.push('Collapse');
  if (expand === 'collapsed' || expand === 'partiallyexpanded') actions.push('Expand');
  return actions;
}

function windowInfo(windows) {
  return windows.filter(window => Number.isSafeInteger(window.hwnd) && window.hwnd > 0
    && Number.isSafeInteger(window.processId) && window.processId > 0
    && typeof window.processName === 'string' && window.processName
    && window.width > 0 && window.height > 0 && (window.title || window.ownerHwnd || window.isForeground));
}

function groupApps(windows) {
  const byProcess = new Map();
  for (const window of windows) {
    const { app } = window;
    if (!byProcess.has(app)) byProcess.set(app, { id: app, displayName: app, isRunning: true, windows: [] });
    byProcess.get(app).windows.push(window);
  }
  return [...byProcess.values()];
}

export function createSandboxCua({ write, emitImage, python, run = argv => runAdapter(argv, { python }) } = {}) {
  let selected;
  let visualReady = false;
  let busy = false;
  let windowSequence = 0;
  let elementSequence = 0;
  let knownWindows = new Map();
  let observation;
  const identity = randomUUID();

  async function exclusive(task) {
    if (busy) throw sessionError('operation_in_progress', 'Another Sandbox operation is in progress');
    busy = true;
    try { return await task(); } finally { busy = false; }
  }

  function setTarget(id) {
    selected = id;
    knownWindows = new Map();
    observation = undefined;
  }

  async function select(id, allowEmpty = false) {
    const { environments } = await run(['sandbox-list']);
    const choices = environments.filter(item => typeof item.Id === 'string');
    const matches = id === undefined ? choices : choices.filter(item => item.Id.toLowerCase() === String(id).toLowerCase());
    if (allowEmpty && choices.length === 0) return;
    if (matches.length !== 1) {
      throw sessionError('sandbox_selection_required', 'Select exactly one running ID from cua.sandbox.list()');
    }
    const resolved = matches[0].Id;
    if (resolved !== selected) setTarget(resolved);
    return resolved;
  }

  async function targetId() {
    return selected ?? await select();
  }

  async function visual(command, id, args = []) {
    if (!visualReady) {
      await run(['doctor']);
      visualReady = true;
    }
    return await run([command, '--id', id, ...args]);
  }

  async function discover() {
    const id = selected ?? await select(undefined, true);
    if (!id) return [];
    const { windows } = await visual('list-windows', id);
    const current = new Map();
    const entries = windowInfo(windows);
    for (const entry of entries) {
      const previous = knownWindows.get(entry.hwnd);
      if (previous?.process === entry.processId && previous.info.app === entry.processName.toLowerCase()) {
        current.set(entry.hwnd, previous);
      } else {
        current.set(entry.hwnd, { info: { id: identity + ':' + ++windowSequence }, process: entry.processId });
      }
      const { info } = current.get(entry.hwnd);
      info.app = entry.processName.toLowerCase();
      info.title = entry.title ?? '';
      delete info.owner;
    }
    knownWindows = current;
    for (const entry of entries) {
      const owner = current.get(entry.ownerHwnd);
      if (owner) current.get(entry.hwnd).info.owner = owner.info.id;
    }
    if (observation?.windowId && ![...current.values()].some(window => window.info.id === observation.windowId)) {
      observation = undefined;
    }
    return [...current.values()].map(({ info }) => ({ ...info }));
  }

  async function publish(value, options) {
    if (options?.emit !== false && write) {
      await write(typeof value === 'string' ? value : JSON.stringify(value, null, 2));
    }
    return value;
  }

  async function capture(id, args = [], timeout = 45) {
    if (!emitImage) throw new Error('Window screenshots require an image output callback');
    const directory = await mkdtemp(join(tmpdir(), 'sandbox-cua-'));
    try {
      const path = join(directory, 'frame.png');
      const frame = await visual('screenshot', id, [path, '--timeout', String(timeout), ...args]);
      const { width, height, origin_x: originX, origin_y: originY } = frame;
      if (![width, height].every(Number.isSafeInteger) || width <= 0 || height <= 0) {
        throw sessionError('invalid_screenshot', 'Screenshot has no usable dimensions');
      }
      const coordinateInput = Number.isSafeInteger(originX) && Number.isSafeInteger(originY);
      return { id: randomUUID(), bytes: await readFile(path), width, height, originX, originY, coordinateInput };
    } finally {
      await rm(directory, { recursive: true, force: true });
    }
  }

  async function showImage(frame) {
    if (write) await write('Screenshot ID: ' + frame.id +
      (frame.coordinateInput ? '' : ' (view only; screen coordinates unavailable)'));
    await emitImage({ bytes: frame.bytes, mimeType: 'image/png' });
  }

  function describeTree(elements, window, documentText) {
    const indexed = new Map();
    const lines = ['Window ' + JSON.stringify(window.title) + ' (' + window.app + ')'];
    if (documentText) lines.push('Document text: ' + JSON.stringify(documentText));
    const selectors = new Map();
    function collect(nodes) {
      for (const node of nodes) {
        if (node.selector) selectors.set(node.selector, (selectors.get(node.selector) ?? 0) + 1);
        collect(node.children ?? []);
      }
    }
    collect(elements);
    function visit(nodes, depth) {
      for (const node of nodes) {
        if (lines.length >= 400) return;
        const actions = elementActions(node);
        const actionable = node.isEnabled === true && node.selector && selectors.get(node.selector) === 1;
        const index = actionable ? ++elementSequence : undefined;
        if (actionable) indexed.set(index, { selector: node.selector, actions });
        const line = [
          ...(index === undefined ? [] : ['[' + index + ']']),
          node.type ?? 'Element',
          node.name && JSON.stringify(node.name.slice(0, 512)),
          node.value && node.value !== node.name && JSON.stringify(node.value.slice(0, 4096)),
          node.hasKeyboardFocus === true && '(focused)',
          node.hasMoreChildren === true && '(more children)',
          actionable && actions.length ? 'actions: ' + actions.join(', ') : undefined,
        ].filter(Boolean).join(' ');
        lines.push('  '.repeat(depth) + line);
        visit(node.children ?? [], depth + 1);
      }
    }
    visit(elements, 0);
    if (lines.length === 400) lines.push('(additional elements omitted)');
    return { state: lines.join('\n'), indexed };
  }

  function bindApp(windowId) {
    const entry = [...knownWindows].find(([, value]) => value.info.id === windowId);
    if (!entry) throw sessionError('stale_window', 'Choose a current guest window ID from the inventory');
    const [handle, window] = entry;
    const id = selected;
    const windowArgs = ['--window', String(handle)];
    const boundArgs = [...windowArgs, '--process', String(window.process)];
    const inspectArgs = window.info.app === 'msedge' ? [...windowArgs, '--document'] : windowArgs;
    function requireWindow() {
      if (id !== selected || knownWindows.get(handle) !== window) {
        throw sessionError('stale_window', 'The guest window binding expired; select it again');
      }
    }
    async function observe(mode, options) {
      requireWindow();
      observation = undefined;
      if (mode !== 'ax' && options?.emit === false) {
        throw new TypeError('Windows screenshots must be displayed');
      }
      await visual('check-window', id, boundArgs);
      const frame = mode === 'ax' ? undefined : await capture(id, windowArgs);
      const ax = mode === 'image' ? undefined : await visual('inspect', id, inspectArgs);
      const tree = ax && describeTree(ax.elements, window.info, ax.document_text);
      if (tree) await publish(tree.state, options);
      if (frame) await showImage(frame);
      observation = { windowId, indexed: tree?.indexed, frame };
      if (mode === 'ax') return tree.state;
      if (mode === 'image') return frame.bytes;
      return { state: tree.state, screenshot: frame.bytes };
    }

    function indexFor(index) {
      const element = observation?.windowId === windowId && observation.indexed?.get(index);
      if (!element) throw sessionError('stale_observation', 'Use a control index from this window’s latest accessibility state');
      return element;
    }

    function screenshotFor(screenshotId) {
      const frame = observation?.windowId === windowId && observation.frame;
      if (!frame || (screenshotId !== undefined && screenshotId !== frame.id)) {
        throw sessionError('stale_observation', 'Use this window’s latest screenshot');
      }
      if (!frame.coordinateInput) unsupported('WinApp could not map this window screenshot to screen coordinates');
      return frame;
    }

    function point(coords, frame) {
      if (!Array.isArray(coords) || coords.length !== 2 || !coords.every(Number.isSafeInteger)) {
        throw new TypeError('Pass screenshot coordinates as [x, y]');
      }
      const [x, y] = coords;
      if (x < 0 || y < 0 || x >= frame.width || y >= frame.height) {
        throw new RangeError('Coordinates are outside the current window screenshot');
      }
      return [x + frame.originX, y + frame.originY].map(String);
    }

    function bounds(frame) {
      return ['--bounds', ...[frame.originX, frame.originY, frame.width, frame.height].map(String)];
    }

    function act(build) {
      return exclusive(async () => {
        requireWindow();
        const [command, ...args] = build();
        observation = undefined;
        await visual(command, id, [...boundArgs, ...args]);
      });
    }

    return Object.freeze({
      getAXState: options => exclusive(() => observe('ax', options)),
      getScreenshot: options => exclusive(() => observe('image', options)),
      getAXStateAndScreenshot: options => exclusive(() => observe('both', options)),
      click: (target, { mouseButton = 'left', clickCount = 1, screenshotId, key, durationMs } = {}) => act(() => {
        const button = { l: 'left', r: 'right', m: 'middle' }[mouseButton] ?? mouseButton;
        if (key !== undefined || durationMs !== undefined || !['left', 'right'].includes(button)
            || ![1, 2].includes(clickCount)) {
          unsupported('Use a left or right single or double click');
        }
        const options = ['--button', button, '--count', String(clickCount)];
        if (typeof target === 'number') {
          const element = indexFor(target);
          if (button === 'left' && clickCount === 1 && element.actions.length) {
            return ['invoke', '--selector=' + element.selector, '--action', secondaryActions[element.actions[0]]];
          }
          return ['click', '--selector=' + element.selector, ...options];
        }
        const frame = screenshotFor(screenshotId);
        const [x, y] = point(target, frame);
        return ['click', '--x', x, '--y', y, ...options, ...bounds(frame)];
      }),
      drag: (from, to, { screenshotId } = {}) => act(() => {
        const frame = screenshotFor(screenshotId);
        const [fromX, fromY] = point(from, frame);
        const [toX, toY] = point(to, frame);
        return ['drag', '--from-x', fromX, '--from-y', fromY, '--to-x', toX, '--to-y', toY, ...bounds(frame)];
      }),
      scroll: (target, direction, distance = 1) => act(() => {
        if (typeof target !== 'number' || typeof distance === 'object') {
          unsupported('WinApp supports scrolling a control index by wheel detents');
        }
        const element = indexFor(target);
        const directionName = { u: 'up', d: 'down', l: 'left', r: 'right' }[direction] ?? direction;
        const axis = Object.hasOwn(scrollDirections, directionName) && scrollDirections[directionName];
        if (!axis || !Number.isInteger(distance) || distance < 1 || distance > 270) {
          throw new RangeError('Use a scroll direction and 1 to 270 detents');
        }
        const [sign, horizontal] = axis;
        return ['scroll', '--selector=' + element.selector, '--notches', String(sign * distance), ...(horizontal ? ['--horizontal'] : [])];
      }),
      pressKey: (key, options = {}) => act(() => {
        if (options.durationMs !== undefined) unsupported('WinApp does not hold keys for a specified duration');
        if (typeof key !== 'string' || !key.trim() || key.includes('\0')) throw new TypeError('Name a key or chord');
        return ['key', '--key=' + key];
      }),
      typeText: (text, elementIndex) => act(() => {
        if (elementIndex !== undefined) unsupported('Focus the target field before typing');
        if (typeof text !== 'string' || !text || text.length > 4096 || /[\x00-\x1f\x7f]/.test(text)) {
          throw new TypeError('Use 1 to 4096 literal characters; send control keys with pressKey');
        }
        return ['type', '--text=' + text];
      }),
      setValue: (index, value) => act(() => {
        if (typeof value !== 'string' || value.length > 4096 || value.includes('\0')) {
          throw new TypeError('Use a NUL-free string of at most 4096 characters');
        }
        return ['set-value', '--selector=' + indexFor(index).selector, '--value=' + value];
      }),
      performSecondaryAction: (index, action) => act(() => {
        const element = indexFor(index);
        const label = element.actions.find(value => value.toLowerCase() === String(action).toLowerCase());
        if (!label) unsupported('Choose an action listed for the control');
        return ['invoke', '--selector=' + element.selector, '--action', secondaryActions[label]];
      }),
      paste: async () => unsupported('WinApp does not expose a guest clipboard paste operation'),
      selectText: async () => unsupported('WinApp does not expose selection of an arbitrary text range'),
      // The selected window is also used by the explicit foreground activation operation.
      activate: () => act(() => ['activate']),
      initialize: () => observe('ax'),
    });
  }

  function invalidateAndRun(args) {
    observation = undefined;
    return run(args);
  }

  function execArgs(id, request) {
    const { command, cwd, runAs = 'ExistingLogin', timeout = 30 } =
      typeof request === 'string' ? { command: request } : request ?? {};
    if (typeof command !== 'string' || !command.trim() || command.includes('\0')) {
      throw new TypeError('command must be non-empty and NUL-free');
    }
    if (!['ExistingLogin', 'System'].includes(runAs)) throw new TypeError('Unsupported runAs');
    if (!Number.isFinite(timeout) || timeout <= 0 || timeout > 300) throw new RangeError('Use a timeout between 0 and 300 seconds');
    if (cwd !== undefined && (typeof cwd !== 'string' || !/^[a-z]:\\/i.test(cwd)
      || cwd.split(/[\\/]/).includes('..') || cwd.includes('\0'))) {
      throw new TypeError('cwd must be an absolute guest drive path without parent traversal');
    }
    return ['sandbox-exec', '--id', id, '--command=' + command, '--run-as', runAs, '--timeout', String(timeout),
      ...(cwd === undefined ? [] : ['--cwd=' + cwd])];
  }

  return Object.freeze({
    getState: options => exclusive(async () => publish({ apps: groupApps(await discover()), browsers: [] }, options)),
    listApps: options => exclusive(async () => publish(groupApps(await discover()), options)),
    listWindows: options => exclusive(async () => publish(await discover(), options)),
    getApp: ({ windowId }) => exclusive(async () => {
      const { initialize, activate, ...app } = bindApp(windowId);
      await initialize();
      return Object.freeze(app);
    }),
    rewriteDocumentation: () => exclusive(async () => publish(await readFile(
      new URL('../references/api.md', import.meta.url), 'utf8',
    ))),
    computer: Object.freeze({
      target: 'windows',
      launch_app: ({ app }) => exclusive(async () => {
        const id = await targetId();
        const known = [...knownWindows.values()].some(window => window.info.app === app);
        const executable = known ? app + '.exe' : app;
        await invalidateAndRun(['launch-app', '--id', id, '--app=' + executable]);
      }),
      activate_window: ({ window }) => bindApp(window.id).activate(),
    }),
    sandbox: Object.freeze({
      list: () => exclusive(() => run(['sandbox-list'])),
      select: id => exclusive(() => select(id)),
      start: ({ config, timeout = 120 } = {}) => exclusive(async () => {
        const result = await run(['sandbox-start', '--timeout', String(timeout), ...(config === undefined ? [] : ['--config=' + config])]);
        setTarget(result.sandbox_id);
        return result;
      }),
      stop: id => exclusive(async () => {
        const target = id ?? await targetId();
        if (String(target).toLowerCase() === selected?.toLowerCase()) setTarget(undefined);
        return await run(['sandbox-stop', String(target)]);
      }),
      status: () => exclusive(async () => visual('status', await targetId())),
      doctor: () => exclusive(async () => {
        const result = await run(['doctor']);
        visualReady = true;
        return result;
      }),
      ip: () => exclusive(async () => run(['sandbox-ip', '--id', await targetId()])),
      exec: request => exclusive(async () => invalidateAndRun(execArgs(await targetId(), request))),
      execMany: requests => exclusive(async () => {
        if (!Array.isArray(requests) || requests.length === 0 || requests.length > 32) {
          throw new RangeError('Provide 1 to 32 commands');
        }
        const id = await targetId();
        const commands = requests.map(request => execArgs(id, request));
        const completed = [];
        for (const args of commands) {
          try {
            completed.push(await invalidateAndRun(args));
          } catch (cause) {
            const error = new Error('Guest command ' + (completed.length + 1) + ' failed: ' + cause.message, { cause });
            throw Object.assign(error, { completed, failedIndex: completed.length, category: cause.category, result: cause.result });
          }
        }
        return completed;
      }),
      share: ({ hostPath, sandboxPath, allowWrite = false }) => exclusive(async () => {
        if (typeof hostPath !== 'string' || typeof sandboxPath !== 'string' || typeof allowWrite !== 'boolean') {
          throw new TypeError('share requires hostPath, sandboxPath and a boolean allowWrite');
        }
        return invalidateAndRun(['sandbox-share', '--id', await targetId(), '--host-path=' + hostPath,
          '--sandbox-path=' + sandboxPath, ...(allowWrite ? ['--allow-write'] : [])]);
      }),
      getScreenshot: () => exclusive(async () => {
        observation = undefined;
        const frame = await capture(await targetId(), [], 240);
        await showImage(frame);
        return frame.bytes;
      }),
    }),
  });
}
