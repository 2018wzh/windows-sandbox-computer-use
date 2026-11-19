import test from 'node:test';
import assert from 'node:assert/strict';
import { access, writeFile } from 'node:fs/promises';
import { createSandboxCua } from '../scripts/sandbox_session.mjs';

const id = '12345678-1234-1234-1234-1234567890ab';
const otherId = '87654321-4321-4321-4321-ba0987654321';
const window = { hwnd: 321, processId: 20, processName: 'Example', title: 'Editor', width: 800, height: 600 };
const dialog = { ...window, hwnd: 322, ownerHwnd: 321 };

function fixture() {
  const calls = [], text = [], images = [], frames = [];
  const settings = { environments: [{ Id: id }], windows: [window, dialog] };
  const cua = createSandboxCua({
    write: value => text.push(value),
    emitImage: value => images.push(value),
    run: async argv => {
      calls.push(argv);
      if (settings.gate) await settings.gate;
      if (settings.failure === argv[0]) throw new Error('injected failure');
      switch (argv[0]) {
        case 'sandbox-list': return { environments: settings.environments };
        case 'list-windows': return { windows: settings.windows };
        case 'inspect': {
          if (argv.includes('--document')) {
            return {
              elements: [{ type: 'Document', selector: 'RootWebArea', hasMoreChildren: true }],
              document_text: 'HOLD\nQ103 PDF export: final page missing',
            };
          }
          return { elements: [
            { type: 'Button', name: 'Expand something', isEnabled: true, selector: 'btn-1', expandState: 'Collapsed' },
            { type: 'Edit', name: 'Document', isEnabled: true, selector: 'edit-1', hasKeyboardFocus: true },
          ] };
        }
        case 'screenshot': {
          const path = argv.find(arg => arg.endsWith('frame.png'));
          await writeFile(path, Buffer.from('image fixture'));
          frames.push(path);
          return { width: 800, height: 600, origin_x: settings.viewOnly ? null : -50, origin_y: 10 };
        }
        default: return { ok: true, exit_code: 0 };
      }
    },
  });
  return { cua, calls, text, images, frames, settings };
}

async function bind(f) {
  const [window] = await f.cua.listWindows({ emit: false });
  return await f.cua.getApp({ windowId: window.id });
}

function index(state, name) {
  return Number(state.split('\n').find(line => line.includes(name)).match(/\[(\d+)\]/)[1]);
}

test('inventory groups apps, returns distinct window IDs and binds the requested owned dialog', async () => {
  const f = fixture();
  const { apps, browsers } = await f.cua.getState();
  assert.deepEqual(browsers, []);
  assert.equal(apps.length, 1);
  const [parent, child] = apps[0].windows;
  assert.notEqual(parent.id, child.id);
  assert.equal(child.owner, parent.id);
  assert.deepEqual(await f.cua.listWindows({ emit: false }), [parent, child]);
  assert.equal(f.text.length, 1);
  await f.cua.getApp({ windowId: child.id });
  assert.match(f.text.at(-1), /Window "Editor"/);
  assert.deepEqual(f.calls.at(-1), ['inspect', '--id', id, '--window', '322']);
  await assert.rejects(f.cua.getApp({ windowId: 322 }), { category: 'stale_window' });
});

test('Edge binding and subsequent AX reads include document text beyond the bounded tree', async () => {
  const f = fixture();
  f.settings.windows = [{ ...window, processName: 'msedge', title: 'Release report' }];
  const app = await bind(f);
  assert.match(f.text.at(-1), /HOLD/);
  assert.match(await app.getAXState(), /Q103 PDF export: final page missing/);
  assert.deepEqual(f.calls.at(-1), ['inspect', '--id', id, '--window', '321', '--document']);
});

test('AX indexes expire after action and cannot select controls in another window', async () => {
  const f = fixture();
  const app = await bind(f);
  const expand = index(f.text.at(-1), 'Expand something');
  await app.performSecondaryAction(expand, 'expand');
  assert.deepEqual(f.calls.at(-1), ['invoke', '--id', id, '--window', '321', '--process', '20',
    '--selector=btn-1', '--action', 'expand']);
  await assert.rejects(app.click(expand), { category: 'stale_observation' });
  const fresh = await app.getAXState({ emit: false });
  const next = index(fresh, 'Document');
  await assert.rejects(app.click(expand), { category: 'stale_observation' });
  await app.setValue(next, '--flag 中文');
  assert.equal(f.calls.at(-1).at(-1), '--value=--flag 中文');
  await app.typeText('中文');
  await app.pressKey('Return');
  assert.equal(f.calls.at(-2).at(-1), '--text=中文');
  assert.equal(f.calls.at(-1).at(-1), '--key=Return');
});

test('screenshot coordinates are window-relative and reads display images once', async () => {
  const f = fixture();
  const app = await bind(f);
  const { state, screenshot } = await app.getAXStateAndScreenshot();
  assert.match(state, /Document/);
  assert.equal(screenshot.toString(), 'image fixture');
  assert.equal(f.images.length, 1);
  await assert.rejects(access(f.frames[0]), { code: 'ENOENT' });
  await assert.rejects(app.click([800, 0]), RangeError);
  await assert.rejects(app.click([1, 1], { screenshotId: 'stale' }), { category: 'stale_observation' });
  assert.equal(await app.click([12, 20]), undefined);
  assert.deepEqual(f.calls.at(-1), ['click', '--id', id, '--window', '321', '--process', '20', '--x', '-38',
    '--y', '30', '--button', 'left', '--count', '1', '--bounds', '-50', '10', '800', '600']);
  await assert.rejects(app.click([12, 20]), { category: 'stale_observation' });
  assert.equal(f.images.length, 1);
  await app.getScreenshot();
  await app.getAXState();
  await assert.rejects(app.drag([0, 0], [10, 10]), { category: 'stale_observation' });
});

test('unsupported actions cause no input and scrolling uses the correct direction', async () => {
  const f = fixture();
  const app = await bind(f);
  const edit = index(f.text.at(-1), 'Document');
  await assert.rejects(app.paste('hi'), { category: 'unsupported_capability' });
  await assert.rejects(app.selectText(edit, 'hi'), { category: 'unsupported_capability' });
  await assert.rejects(app.scroll([0, 0], 'down', { pixels: 40 }), { category: 'unsupported_capability' });
  await assert.rejects(app.click(edit, { mouseButton: 'middle' }), { category: 'unsupported_capability' });
  await app.scroll(edit, 'left', 2);
  assert.deepEqual(f.calls.at(-1).slice(-4), ['--selector=edit-1', '--notches', '-2', '--horizontal']);
});

test('an unmappable window capture stays visible and cannot drive a coordinate action', async () => {
  const f = fixture();
  f.settings.viewOnly = true;
  const app = await bind(f);
  const { state } = await app.getAXStateAndScreenshot();
  assert.equal(f.images.length, 1);
  assert.match(f.text.at(-1), /view only/);
  await assert.rejects(app.click([5, 6]), { category: 'unsupported_capability' });
  await app.setValue(index(state, 'Document'), 'available through UIA');
  assert.equal(f.calls.at(-1)[0], 'set-value');
});

test('a failed input invalidates the observation without injecting a second action', async () => {
  const f = fixture();
  const app = await bind(f);
  await app.getScreenshot();
  f.settings.failure = 'click';
  await assert.rejects(app.click([1, 2]), /injected failure/);
  await assert.rejects(app.click([1, 2]), { category: 'stale_observation' });
  assert.equal(f.calls.filter(call => call[0] === 'click').length, 1);
});

test('selection is explicit with multiple instances; switching expires window bindings', async () => {
  const f = fixture();
  f.settings.environments = [];
  assert.deepEqual(await f.cua.getState(), { apps: [], browsers: [] });
  f.settings.environments = [{ Id: id }, { Id: otherId }];
  await assert.rejects(f.cua.getState(), { category: 'sandbox_selection_required' });
  await f.cua.sandbox.select(id);
  const app = await bind(f);
  await f.cua.sandbox.select(otherId);
  await assert.rejects(app.pressKey('Return'), { category: 'stale_window' });
  await bind(f);
  assert.equal(f.calls.at(-1)[2], otherId);
});

test('native commands work without WinApp, preserve arguments and share read-only by default', async () => {
  const f = fixture();
  await f.cua.sandbox.exec({ command: 'tool.exe "space and 中文" & literal', cwd: 'C:\\Work Space' });
  assert.deepEqual(f.calls.map(c => c[0]), ['sandbox-list', 'sandbox-exec']);
  assert.ok(f.calls[1].includes('--command=tool.exe "space and 中文" & literal'));
  assert.ok(f.calls[1].includes('--cwd=C:\\Work Space'));
  for (const allowWrite of [undefined, true]) {
    await f.cua.sandbox.share({ hostPath: 'work/input', sandboxPath: 'C:\\Input', allowWrite });
    assert.equal(f.calls.at(-1).includes('--allow-write'), allowWrite === true);
  }
});

test('batches prevalidate all requests and stop at the first failure', async () => {
  const f = fixture();
  await assert.rejects(f.cua.sandbox.execMany(['first.exe', { command: 'x', timeout: Infinity }]), /timeout/);
  assert.equal(f.calls.filter(c => c[0] === 'sandbox-exec').length, 0);
  f.settings.failure = 'sandbox-exec';
  await assert.rejects(f.cua.sandbox.execMany(['first.exe', 'second.exe']), error => {
    assert.equal(error.failedIndex, 0);
    assert.deepEqual(error.completed, []);
    return true;
  });
  assert.equal(f.calls.filter(c => c[0] === 'sandbox-exec').length, 1);
});

test('only one operation may use the Sandbox session at a time', async () => {
  const f = fixture();
  const app = await bind(f);
  let release;
  f.settings.gate = new Promise(resolve => { release = resolve; });
  const pending = app.getAXState();
  await assert.rejects(app.pressKey('Return'), { category: 'operation_in_progress' });
  release();
  await pending;
});
