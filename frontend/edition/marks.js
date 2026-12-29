// Marked words never change the outgoing query or persisted response.
export const markControl = (saved = false) => `    <section class="marking" ${saved ? 'hidden' : ''}>
      <label for="phrase">Find up to three phrases in the result</label>
      <div class="addTerm"><input type="search" id="phrase" placeholder="A name, phrase or number" maxlength="150" autocomplete="off"><button type="button" id="addPhrase">Mark +</button></div>
      <div id="terms" class="savedTerms" aria-live="polite"></div>
      <p class="muted">Only searches the returned text. Your request stays the same.</p>
    </section>
`;
export function bindMarks(container, run = { marks: [] }) {
  const $ = (id) => container.querySelector('#' + id);
  const field = $('phrase'),
    terms = $('terms');
  field.value = run.draft || '';
  function selectedTerms() {
    const result = run.marks.slice(),
      draft = field.value.trim();
    if (draft && result.length < 3 && !result.some((x) => x.toLowerCase() === draft.toLowerCase()))
      result.push(draft);
    return result;
  }
  function renderTerms() {
    field.disabled = $('addPhrase').disabled = run.marks.length === 3;
    terms.replaceChildren(
      ...run.marks.map((word, i) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.textContent = word + ' ×';
        btn.setAttribute('aria-label', 'Remove ' + word);
        btn.onclick = () => {
          run.marks.splice(i, 1);
          renderTerms();
          field.focus();
        };
        return btn;
      }),
    );
  }
  function mark() {
    run.marks = selectedTerms();
    field.value = '';
    renderTerms();
    if (field.disabled) terms.lastChild.focus();
    else field.focus();
  }
  $('addPhrase').onclick = mark;
  field.onkeydown = (e) => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      mark();
    }
  };
  renderTerms();

  return selectedTerms;
}
