# Changelog

## 0.1.2
- Fix diagnostics test on a clean clone without a sibling tokc:
  exercise the fallback delimiter checker there instead of
  expecting compiler errors. Published to
  https://github.com/Erinsahootie/tok-lsp

## 0.1.1
- Fix documentSymbol ranges so selectionRange is contained in range
  (VS Code rejected one-line declarations); fields/variants on later
  lines now report their real positions.

## 0.1.0
- First release: LSP over stdio (JSON-RPC, Content-Length framing).
- Diagnostics via the real tokc compiler, completion, hover,
  definition (incl. use-module symbols), references, document and
  workspace symbols, formatting. GPL-3.0-or-later.
- Microsoft implementers-list PR drafted, not submitted.
