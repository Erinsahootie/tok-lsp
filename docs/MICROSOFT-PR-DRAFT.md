# Microsoft LSP implementers list — PR draft (NOT submitted)

Status: **draft only.** Do not submit without the maintainer's explicit word.
Prerequisites before submitting:

1. ~~Public GitHub repo~~ Done 2026-12-25: Created
   `<owner>/tok-lsp` and this code, README and LICENSE were
   pushed to `main` (v0.1.2).
2. Confirm the row's repository link resolves and the server runs
   from a clean clone (`python3 tok_lsp.py --version`) — verified
   from the pushed tree before this draft is used.
3. the maintainer's go-ahead on the exact row text below.

## Where it goes

Repo: `microsoft/language-server-protocol`
File: the implementers servers page source (the markdown behind
<https://microsoft.github.io/language-server-protocol/implementors/servers/> —
"Language Servers" table: Language | Maintainer | Repository |
Implementation Language). Insert in alphabetical order by language
name (Tok, among the T entries).

## Row to add

```markdown
| Tok | the project maintainer | [tok-lsp](https://github.com/Erinsahootie/tok-lsp) | Python |
```

Adjust the maintainer cell to whatever name/handle The maintainer wants public.

## PR title

```
Add Tok language server (tok-lsp)
```

## PR body

```markdown
Adds tok-lsp, a Language Server Protocol server for the Tok
programming language (https://github.com/Erinsahootie/tok-lang).

- Implementation: Python 3, standard library only, LSP over stdio.
- Features: compiler diagnostics (via the Tok compiler), completion,
  hover, go-to-definition, references, document/workspace symbols,
  formatting.
- Licence: GPL-3.0-or-later.
- Repo: https://github.com/Erinsahootie/tok-lsp
```

## Notes

- There is no registration form or account at Microsoft for this;
  the implementers list is a community-edited markdown table and a
  pull request is the registration.
- Keep the claim honest: v0.1.2, features as listed in the README,
  no rename/semantic-tokens/signature-help yet.
