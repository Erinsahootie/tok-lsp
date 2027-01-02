# tok-lsp

Language Server Protocol (LSP) server for the
[Tok](https://github.com/Erinsahootie/tok-lang) programming language.
Any LSP editor — VS Code, Neovim, Emacs, Pulsar/Atom, RustyIDE —
gets Tok support by talking to this one server. That is the whole
point of LSP: one server per language, every editor reuses it.

**Version 0.1.2.** Python 3 standard library only, no dependencies.
GPL-3.0-or-later (see `LICENSE`).

## Features

- **Diagnostics** from the real Tok compiler: the server imports
  `tokc.py` (`compile_source`) and publishes its errors with line
  numbers on open/change/save. It looks for the compiler at
  `$TOKC_PATH`, `../tok-lang/tokc.py`, `./tok-lang/tokc.py`, then
  `./tokc.py`. With no compiler found it falls back to a small
  built-in checker (unbalanced delimiters) and says so in the
  diagnostic `source` field (`tokc` vs `tok-lsp`).
- **Completion**: keywords, types, all builtins + math builtins
  (with signatures/docs), your functions/structs/enums/globals,
  struct fields, enum variants, locals, and a `fn main !io` snippet.
- **Hover**: function signatures with their `//` doc comments,
  builtin signatures, keyword/type explanations, local declarations.
- **Go to definition**: top-level symbols, locals (`:=`, parameters,
  `for` variables), and symbols in `use "file.tok"` modules.
- **References**, **document symbols** (outline, with struct fields /
  enum variants as children), **workspace symbols** (open documents).
- **Formatting**: brace-based re-indent (2 spaces by default, editor
  `tabSize` honoured), trailing-whitespace trim, final newline.
  Strings/comments are never rewritten. Idempotent.
- Incremental text sync, `shutdown`/`exit` handled per spec.

Not yet: rename, semantic tokens, signature help, cross-file
references. Honest list, not silently absent.

## Run

```sh
python3 tok_lsp.py            # speaks LSP on stdin/stdout
python3 tok_lsp.py --version
TOKC_PATH=/path/to/tokc.py python3 tok_lsp.py
```

## Editor setup

**Neovim** (built-in LSP client):

```lua
vim.filetype.add({ extension = { tok = "tok" } })
vim.api.nvim_create_autocmd("FileType", {
  pattern = "tok",
  callback = function()
    vim.lsp.start({ name = "tok-lsp",
      cmd = { "python3", "/path/to/tok-lsp/tok_lsp.py" } })
  end,
})
```

**VS Code**: use a generic LSP client extension (e.g. "Generic LSP
Client") or a thin Tok extension that starts
`python3 /path/to/tok-lsp/tok_lsp.py` for language id `tok`,
files `*.tok`. A packaged VS Code extension is future work.

**Emacs** (Eglot):

```elisp
(add-to-list 'eglot-server-programs
  '(tok-mode . ("python3" "/path/to/tok-lsp/tok_lsp.py")))
```

**Pulsar/Atom**: install an LSP client package (`atom-ide` /
`pulsar-ide` family) and register the same command for `.tok`.

## Tests

```sh
python3 tests/test_tok_lsp.py
```

Unit tests (symbols, formatting, diagnostics against the real
compiler when present) plus a full protocol session over stdio:
initialize → didOpen → completion/hover/definition/symbols/
formatting → shutdown/exit.

## Registering with Microsoft

The official LSP implementers list lives at
<https://microsoft.github.io/language-server-protocol/implementors/servers/>
and is edited by pull request against
`microsoft/language-server-protocol`. A ready-to-send PR draft is in
[`docs/MICROSOFT-PR-DRAFT.md`](docs/MICROSOFT-PR-DRAFT.md) — drafted,
**not submitted**; that needs the maintainer's word and a public repo first.
