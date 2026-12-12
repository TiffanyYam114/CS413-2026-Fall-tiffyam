// Editor state is independent of the DOM and HTTP details.
const emptyCase = () => ({name: '', source: '', expected: {kind: 'value', value: ''}, description: ''});
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export class EditorState {
  constructor(kind) { this.kind = kind; this.reset(); }
  metadata(record) {
    return {name: record?.name || '', ...(this.kind === 'program' ? {source: record?.source || ''} : {}), description: record?.description || ''};
  }
  reset() {
    this.record = null;
    this.etag = undefined;
    this.draft = this.metadata(null);
    this.conflict = false;
    this.selectCase(null);
  }
  load({record, etag}) {
    this.record = structuredClone(record);
    this.etag = etag;
    this.draft = this.metadata(record);
    this.conflict = false;
    this.selectCase(null);
  }
  selectCase(id) {
    this.caseId = id;
    const testCase = this.record?.cases?.find(item => item.id === id);
    this.caseDraft = testCase ? {name: testCase.name, source: testCase.source, expected: structuredClone(testCase.expected), description: testCase.description} : emptyCase();
    this.caseBaseline = structuredClone(this.caseDraft);
  }
  acceptMetadata({record, etag}) {
    // Saving collection metadata must not discard an unfinished case draft.
    this.record = structuredClone(record);
    this.etag = etag;
    this.draft = this.metadata(record);
    this.conflict = false;
  }
  acceptCases({record, etag}, caseId = null) {
    // Saving a case must not discard unfinished collection metadata.
    this.record = structuredClone(record);
    this.etag = etag;
    this.conflict = false;
    this.selectCase(caseId);
  }
  get metadataDirty() { return !same(this.draft, this.metadata(this.record)); }
  get caseDirty() { return !same(this.caseDraft, this.caseBaseline); }
  get dirty() { return this.metadataDirty || (this.kind === 'collection' && this.caseDirty); }
}
