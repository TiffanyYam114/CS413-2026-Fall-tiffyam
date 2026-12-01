import {StorageAdapter} from './storage-adapter.mjs';
import {ExecutionClient, runCollection} from './execution-client.mjs';
import {EditorState} from './editor-state.mjs';

const storage = new StorageAdapter();
const execution = new ExecutionClient();
const program = new EditorState('program');
const collection = new EditorState('collection');
const $ = id => document.getElementById(id);
let busy = false;
let running = false;

function notify(message, error = false) {
  $('notice').textContent = message;
  $('notice').dataset.error = String(error);
}

function status(editor, prefix) {
  const state = $(prefix + '-state');
  state.textContent = editor.dirty ? 'Unsaved edits' : editor.record ? `Saved · revision ${editor.record.revision}` : `New ${prefix}`;
  state.dataset.dirty = String(editor.dirty);
  $(prefix + '-conflict').hidden = !editor.conflict;
}

function render() {
  for (const [prefix, editor] of [['program', program], ['collection', collection]]) {
    for (const [field, value] of Object.entries(editor.draft)) $(prefix + '-' + field).value = value;
    $(prefix + '-fields').disabled = busy;
    for (const action of ['list', 'open', 'new', 'refresh']) $(prefix + '-' + action).disabled = busy;
    $(prefix + '-reload').disabled = busy || !editor.record;
    $(prefix + '-delete').disabled = busy || !editor.record;
    status(editor, prefix);
  }
  $('case-fields').disabled = busy || !collection.record;
  $('case-delete').disabled = busy || !collection.caseId;
  $('case-save').textContent = collection.caseId ? 'Save case' : 'Add case';
  for (const field of ['name', 'source', 'description']) $('case-' + field).value = collection.caseDraft[field];
  const expected = collection.caseDraft.expected;
  $('case-kind').value = expected.kind === 'value' ? 'value' : expected.category;
  $('case-value').value = expected.kind === 'value' ? expected.value : '';
  $('case-value-wrap').hidden = expected.kind !== 'value';
  $('case-state').textContent = !collection.record ? 'Save a collection first' : collection.caseDirty ? 'Unsaved case edits' : collection.caseId ? 'Saved case' : 'New case';
  $('case-state').dataset.dirty = String(collection.caseDirty);
  $('run-collection').disabled = busy || running || !collection.record;
  $('run-collection').textContent = running ? 'Running…' : 'Run saved cases';
}

function options(id, records, placeholder, selected = null) {
  const select = $(id);
  const previous = selected ?? select.value;
  select.replaceChildren(new Option(placeholder, ''));
  for (const record of records) select.add(new Option(record.name, record.id));
  select.value = records.some(record => record.id === previous) ? previous : '';
}

function caseOptions() {
  options('case-list', collection.record?.cases || [], 'New case', collection.caseId || '');
}

async function refresh(kind) {
  const isProgram = kind === 'program';
  const records = await (isProgram ? storage.listPrograms() : storage.listCollections());
  options(kind + '-list', records, `Choose a ${kind}`, (isProgram ? program : collection).record?.id);
}

async function action(editor, operation) {
  if (busy) return;
  busy = true;
  notify('Working…');
  render();
  try { await operation(); }
  catch (error) {
    if (error.code === 'revision_conflict' && editor) editor.conflict = true;
    notify(error.message || 'The operation failed. Your edits are still here.', true);
  } finally { busy = false; render(); }
}

function discard(editor, message) {
  return !editor.dirty || window.confirm(message || 'Discard unsaved edits and continue?');
}

for (const [prefix, editor] of [['program', program], ['collection', collection]]) {
  $(prefix + '-form').addEventListener('input', () => {
    for (const field of Object.keys(editor.draft)) editor.draft[field] = $(prefix + '-' + field).value;
    status(editor, prefix);
  });
  $(prefix + '-refresh').addEventListener('click', () => action(editor, async () => {
    await refresh(prefix); notify('Saved list refreshed. Editor contents were kept.');
  }));
  $(prefix + '-new').addEventListener('click', () => {
    if (!discard(editor)) return;
    editor.reset();
    $(prefix + '-list').value = '';
    if (prefix === 'collection') caseOptions();
    render(); notify(`New ${prefix}. Fill in its fields and save it.`);
  });
  const open = async id => {
    editor.load(await (prefix === 'program' ? storage.getProgram(id) : storage.getCollection(id)));
    $(prefix + '-list').value = editor.record.id;
    if (prefix === 'collection') caseOptions();
    notify(`${prefix === 'program' ? 'Program' : 'Collection'} loaded from the service.`);
  };
  $(prefix + '-open').addEventListener('click', () => {
    const id = $(prefix + '-list').value;
    if (!id) { notify(`Choose a saved ${prefix} first.`, true); return; }
    if (discard(editor)) action(editor, () => open(id));
  });
  $(prefix + '-reload').addEventListener('click', () => {
    if (discard(editor, 'Discard unsaved edits and reload the server copy?')) action(editor, () => open(editor.record.id));
  });
  $(prefix + '-form').addEventListener('submit', event => {
    event.preventDefault();
    action(editor, async () => {
      const result = await (prefix === 'program'
        ? storage.saveProgram(editor.record?.id, editor.draft, editor.etag)
        : storage.saveCollection(editor.record?.id, editor.draft, editor.etag));
      editor.acceptMetadata(result);
      // A list refresh failure must not turn a successful write into a failed save.
      try { await refresh(prefix); }
      catch { notify(`${prefix} saved, but the list could not refresh. Use Refresh list.`, true); return; }
      notify(`${prefix === 'program' ? 'Program' : 'Collection'} saved.`);
    });
  });
  $(prefix + '-delete').addEventListener('click', () => {
    const record = editor.record;
    if (!record || !window.confirm(`Delete “${record.name}”?${prefix === 'collection' ? ' Its saved cases will also be deleted.' : ''}${editor.dirty ? ' Unsaved edits will be discarded.' : ''}`)) return;
    action(editor, async () => {
      await (prefix === 'program' ? storage.deleteProgram(record.id, editor.etag) : storage.deleteCollection(record.id, editor.etag));
      editor.reset();
      if (prefix === 'collection') caseOptions();
      try { await refresh(prefix); }
      catch { notify(`${prefix} deleted, but the list could not refresh. Use Refresh list.`, true); return; }
      notify(`${prefix === 'program' ? 'Program' : 'Collection'} deleted.`);
    });
  });
}

function readCase() {
  for (const field of ['name', 'source', 'description']) collection.caseDraft[field] = $('case-' + field).value;
  const kind = $('case-kind').value;
  collection.caseDraft.expected = kind === 'value' ? {kind: 'value', value: $('case-value').value} : {kind: 'error', category: kind};
  $('case-value-wrap').hidden = kind !== 'value';
  status(collection, 'collection');
  $('case-state').textContent = collection.caseDirty ? 'Unsaved case edits' : collection.caseId ? 'Saved case' : 'New case';
  $('case-state').dataset.dirty = String(collection.caseDirty);
}
$('case-form').addEventListener('input', readCase);
$('case-kind').addEventListener('change', readCase);

function chooseCase(id) {
  if (collection.caseDirty && !window.confirm('Discard unsaved case edits?')) return;
  collection.selectCase(id); caseOptions(); render();
}
$('case-open').addEventListener('click', () => chooseCase($('case-list').value || null));
$('case-new').addEventListener('click', () => chooseCase(null));
$('case-use-program').addEventListener('click', () => {
  $('case-source').value = program.draft.source;
  readCase();
  notify('Copied the current program source into this case. Save the case to keep its snapshot.');
});
$('case-form').addEventListener('submit', event => {
  event.preventDefault();
  action(collection, async () => {
    const oldIds = new Set(collection.record.cases.map(item => item.id));
    const result = collection.caseId
      ? await storage.updateCase(collection.record.id, collection.caseId, collection.caseDraft, collection.etag)
      : await storage.addCase(collection.record.id, collection.caseDraft, collection.etag);
    const id = collection.caseId || result.record.cases.find(item => !oldIds.has(item.id)).id;
    collection.acceptCases(result, id); caseOptions();
    notify('Case saved. Its source is independent of the program.');
  });
});
$('case-delete').addEventListener('click', () => {
  if (!collection.caseId || !window.confirm('Delete this saved case and discard its unsaved edits?')) return;
  action(collection, async () => {
    const result = await storage.deleteCase(collection.record.id, collection.caseId, collection.etag);
    collection.acceptCases(result); caseOptions(); notify('Case deleted.');
  });
});

function outcomeText(outcome) {
  if (outcome.kind === 'value') return JSON.stringify(outcome.value);
  if (outcome.kind === 'error') return `${outcome.category} error`;
  return outcome.message;
}

function appendResult(result) {
  const row = document.createElement('tr');
  for (const text of [result.name, outcomeText(result.expected), outcomeText(result.actual), result.passed ? 'PASS' : 'FAIL']) {
    const cell = document.createElement('td'); cell.textContent = text; row.append(cell);
  }
  row.children[3].className = result.passed ? 'passed' : 'failed';
  const cell = document.createElement('td');
  const details = document.createElement('details');
  const summary = document.createElement('summary'); summary.textContent = 'View snapshot';
  const snapshot = document.createElement('pre');
  snapshot.textContent = `Collection: ${result.collectionName}\nRevision: ${result.revision}\nCase ID: ${result.caseId}\n\n${result.source}`;
  details.append(summary, snapshot); cell.append(details); row.append(cell);
  $('results-body').append(row);
}

$('run-collection').addEventListener('click', async () => {
  if (busy || running || !collection.record) return;
  running = true; render();
  $('results-body').replaceChildren();
  $('run-status').textContent = 'Loading the saved collection…';
  try {
    const {record} = await storage.getCollection(collection.record.id);
    let completed = 0;
    let passed = 0;
    const label = `“${record.name}”, revision ${record.revision}`;
    $('run-status').textContent = `Running ${record.cases.length} saved cases from ${label}…`;
    await runCollection(record, execution, result => {
      appendResult(result); completed++; if (result.passed) passed++;
      $('run-status').textContent = `${label}: ${completed}/${record.cases.length} complete, ${passed} passed.`;
    });
    $('run-status').textContent = `${label}: ${passed} passed, ${completed - passed} failed (${completed} cases).${completed === 0 ? ' Add and save cases before running.' : ''}`;
  } catch (error) { $('run-status').textContent = `Could not run collection: ${error.message}`; }
  finally { running = false; render(); }
});

window.addEventListener('beforeunload', event => {
  if (program.dirty || collection.dirty) { event.preventDefault(); event.returnValue = ''; }
});

action(null, async () => {
  const outcomes = await Promise.allSettled([refresh('program'), refresh('collection')]);
  const failure = outcomes.find(item => item.status === 'rejected');
  if (failure) throw failure.reason;
  notify('Workspace ready. Create or open a program or collection.');
});
