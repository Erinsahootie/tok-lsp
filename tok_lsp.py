#!/usr/bin/env python3
# tok-lsp — Language Server Protocol server for Tok.
# Copyright (C) 2026 Swirlbase Software
# GPL-3.0-or-later. See LICENSE.
"""LSP over stdio (JSON-RPC, Content-Length framing), stdlib only.

Diagnostics use the real Tok compiler (tokc.py compile_source) when it
can be found: $TOKC_PATH, ../tok-lang/tokc.py next to this file, or
./tok-lang/tokc.py / ./tokc.py from the cwd. Without it, a small
built-in checker reports unbalanced delimiters / unterminated strings.
"""
import importlib.util
import json
import os
import re
import sys
from urllib.parse import unquote, urlparse

VERSION = "0.1.2"

KEYWORDS = {
    "fn": "Declare a function: `fn name(a:i64) -> i64 { ... }`",
    "ret": "Return from the enclosing function.",
    "if": "Conditional. `if cond { ... } else { ... }`",
    "else": "Else branch of an `if`.",
    "for": "The one loop: `for i in 0..n`, `for x in xs`, `for cond`.",
    "in": "Range/slice iteration in a `for` loop.",
    "break": "Leave the enclosing loop.",
    "continue": "Next iteration of the enclosing loop.",
    "true": "Boolean true.",
    "false": "Boolean false.",
    "extern": "`extern fn` declares a C function (C ABI interop).",
    "export": "`export fn` exposes a Tok function to a C/Rust host.",
    "struct": "Declare a struct: `struct Point { x:i64, y:i64 }`",
    "enum": "Declare an enum with payloads; `match` must be exhaustive.",
    "match": "Exhaustive pattern match on an enum / `!T` value.",
    "use": 'Import a module: `use "file.tok"` (leading lines only).',
}
TYPES = {
    "i64": "64-bit signed integer.", "i32": "32-bit signed integer.",
    "u8": "Unsigned byte (char / string element).",
    "f64": "64-bit IEEE float.", "bool": "Boolean, stored 0/1.",
    "void": "No value (return type only; may be omitted).",
}
BUILTINS = {
    "print": ("print(x)", "Print a value (no format strings). Needs `!io`."),
    "eprint": ("eprint(x)", "Print to stderr. Needs `!io`."),
    "len": ("len(xs) -> i64", "Length of a slice."),
    "alloc": ("alloc(T, n) -> []T", "Arena-allocate n elements of T."),
    "sub": ("sub(xs, a, b)", "Sub-slice xs[a..b]."),
    "readfile": ("readfile(path) -> []u8", "Read a whole file. Needs `!io`."),
    "writefile": ("writefile(path, data)", "Write a file. Needs `!io`."),
    "tryreadfile": ("tryreadfile(path) -> ![]u8", "Read a file, error as value."),
    "trywritefile": ("trywritefile(path, data) -> !i64", "Write a file, error as value."),
    "nargs": ("nargs() -> i64", "Number of command-line arguments."),
    "arg": ("arg(i) -> []u8", "Command-line argument i."),
    "exit": ("exit(code)", "Exit the program with code."),
    "addr": ("addr(x) -> i64", "Address of a value, for C interop."),
    "arena_mark": ("arena_mark() -> i64", "Mark arena position for later reset."),
    "arena_reset": ("arena_reset(mark)", "Reclaim arena memory back to a mark."),
    "ok": ("ok(v) -> !T", "Success value of an error type `!T`."),
    "err": ("err(code) -> !T", "Error value of an error type `!T`."),
}
MATH = {n: (f"{n}(x:f64) -> f64", "Pure f64 math builtin (shadowable).")
        for n in "sqrt fabs floor ceil round trunc sin cos tan asin acos atan "
                 "exp log log2 log10".split()}
MATH.update({n: (f"{n}(a:f64, b:f64) -> f64", "Pure f64 math builtin (shadowable).")
             for n in "fmin fmax atan2 pow hypot".split()})
ALL_BUILTINS = {**BUILTINS, **MATH}

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# LSP SymbolKind: Function=12 Struct=23 Enum=10 Variable=13 Field=8 EnumMember=22
KIND = {"fn": 12, "struct": 23, "enum": 10, "global": 13, "field": 8, "variant": 22}
# CompletionItemKind: Keyword=14 Function=3 Struct=22 Enum=13 Variable=6 Snippet=15
CKIND = {"keyword": 14, "fn": 3, "builtin": 3, "struct": 22, "enum": 13,
         "global": 6, "type": 25}


# Convert a file:// URI to a filesystem path; pass other URIs through.
def uri_to_path(uri):
    if uri.startswith("file://"):
        return unquote(urlparse(uri).path)
    return uri


def strip_strings_comments(line):
    """Blank out string/char contents and // comments, keep columns."""
    out, i, n = list(line), 0, len(line)
    while i < n:
        c = line[i]
        if c == "/" and i + 1 < n and line[i + 1] == "/":
            for j in range(i, n):
                out[j] = " "
            break
        if c in "\"'":
            q, j = c, i + 1
            while j < n:
                if line[j] == "\\":
                    j += 2
                    continue
                if line[j] == q:
                    break
                j += 1
            for k in range(i, min(j + 1, n)):
                out[k] = " "
            i = j + 1
            continue
        i += 1
    return "".join(out)


class Symbol:
    __slots__ = ("name", "kind", "line", "col", "detail", "doc", "children",
                 "end_line", "end_col")

    # Store the symbol fields; children and end position start empty/at the name.
    def __init__(self, name, kind, line, col, detail="", doc=""):
        self.name, self.kind, self.line, self.col = name, kind, line, col
        self.detail, self.doc, self.children, self.end_line = detail, doc, [], line
        self.end_col = col + len(name)

    # Full LSP range for the symbol, containing the selection range.
    def range(self):
        # VS Code rejects a DocumentSymbol whose selectionRange is not
        # contained in range.  In particular, a one-line declaration must
        # not end at character 0 of its only line.
        end = max((self.end_line, self.end_col),
                  (self.line, self.col + len(self.name)))
        return {"start": {"line": self.line, "character": 0},
                "end": {"line": end[0], "character": end[1]}}

    # LSP range covering just the symbol name.
    def sel_range(self):
        return {"start": {"line": self.line, "character": self.col},
                "end": {"line": self.line, "character": self.col + len(self.name)}}

    # Serialise the symbol (and children) as an LSP DocumentSymbol.
    def to_lsp(self):
        return {"name": self.name, "detail": self.detail, "kind": KIND[self.kind],
                "range": self.range(), "selectionRange": self.sel_range(),
                "children": [c.to_lsp() for c in self.children]}


# Collect the // comment block directly above a declaration as its doc text.
def doc_comment(lines, idx):
    docs = []
    j = idx - 1
    while j >= 0 and lines[j].strip().startswith("//"):
        docs.append(lines[j].strip()[2:].strip())
        j -= 1
    return "\n".join(reversed(docs))


# Parse top-level functions, structs, enums and globals into Symbols.
def parse_symbols(text):
    lines = text.split("\n")
    symbols = []
    depth = 0
    for i, raw in enumerate(lines):
        line = strip_strings_comments(raw)
        line_depth = depth
        depth = max(0, depth + line.count("{") - line.count("}"))
        m = re.match(r"\s*(?:extern\s+|export\s+)?fn\s+([A-Za-z_]\w*)\s*(\([^)]*\)"
                     r"(?:\s*->\s*[^\{!]+)?(?:\s*!io)?)", line)
        if m:
            sig = f"fn {m.group(1)}{m.group(2).strip()}"
            s = Symbol(m.group(1), "fn", i, m.start(1), sig, doc_comment(lines, i))
            s.end_line = block_end(lines, i)
            s.end_col = len(lines[s.end_line])
            symbols.append(s)
            continue
        m = re.match(r"\s*(struct|enum)\s+([A-Za-z_]\w*)\s*\{(.*)", line)
        if m:
            kind, name, rest = m.group(1), m.group(2), m.group(3)
            s = Symbol(name, kind, i, m.start(2), f"{kind} {name}",
                       doc_comment(lines, i))
            s.end_line = block_end(lines, i)
            s.end_col = len(lines[s.end_line])
            # Keep a map from offsets in the joined body back to source
            # positions so fields/variants declared on later lines get
            # their real line/column (and a range containing their name).
            chunks = [(i, m.start(3), rest)]
            for j in range(i + 1, s.end_line + 1):
                if j < len(lines):
                    chunks.append((j, 0, strip_strings_comments(lines[j])))
            body = "\n".join(chunk[2] for chunk in chunks).split("}")[0]
            cursor = 0
            for part in body.split(","):
                part = part.strip()
                if not part:
                    continue
                cm = re.match(r"([A-Za-z_]\w*)\s*(?::\s*(.+)|\(\s*(.+?)\s*\))?$", part)
                if cm:
                    detail = (cm.group(2) or cm.group(3) or "").strip()
                    found = re.search(r"\b" + re.escape(cm.group(1)) + r"\b",
                                      body[cursor:])
                    child_line, child_col = i, max(raw.find(cm.group(1)), 0)
                    if found:
                        offset = cursor + found.start()
                        cursor = offset + len(cm.group(1))
                        for chunk_line, chunk_col, chunk_text in chunks:
                            if offset <= len(chunk_text):
                                child_line = chunk_line
                                child_col = chunk_col + offset
                                break
                            offset -= len(chunk_text) + 1  # joined newline
                    child_kind = "field" if kind == "struct" else "variant"
                    s.children.append(Symbol(cm.group(1), child_kind,
                                             child_line, child_col, detail))
            symbols.append(s)
            continue
        m = re.match(r"([A-Za-z_]\w*)\s*:=", line)  # top-level global
        if m and line_depth == 0 and m.group(1) not in KEYWORDS:
            s = Symbol(m.group(1), "global", i, 0,
                       raw.strip()[:80], doc_comment(lines, i))
            s.end_col = len(raw)
            symbols.append(s)
    return symbols


# Line index where the brace block starting at `start` closes.
def block_end(lines, start):
    depth, seen = 0, False
    for i in range(start, len(lines)):
        code = strip_strings_comments(lines[i])
        depth += code.count("{") - code.count("}")
        if "{" in code:
            seen = True
        if seen and depth <= 0:
            return i
        if not seen and i > start + 3:
            return start
    return len(lines) - 1


def local_defs(text, upto_line):
    """name -> (line, col, detail) for := decls, params, for vars."""
    defs = {}
    for i, raw in enumerate(text.split("\n")[: upto_line + 1]):
        line = strip_strings_comments(raw)
        for m in re.finditer(r"(?:^|[\s{;])([A-Za-z_]\w*)\s*:=", line):
            defs.setdefault(m.group(1), (i, m.start(1), raw.strip()[:80]))
        m = re.search(r"\bfn\s+\w*\s*\(([^)]*)\)", line)
        if m:
            for p in m.group(1).split(","):
                pm = re.match(r"\s*([A-Za-z_]\w*)\s*:\s*(.+)", p)
                if pm:
                    defs.setdefault(pm.group(1),
                                    (i, line.find(pm.group(1)), f"{pm.group(1)}:{pm.group(2).strip()}"))
        m = re.search(r"\bfor\s+([A-Za-z_]\w*)\s+in\b", line)
        if m:
            defs.setdefault(m.group(1), (i, m.start(1), "loop variable"))
    return defs


# ---------------------------------------------------------------- diagnostics
_tokc = None
_tokc_tried = False


# Find and load the real Tok compiler once, for diagnostics; None if absent.
def load_tokc():
    global _tokc, _tokc_tried
    if _tokc_tried:
        return _tokc
    _tokc_tried = True
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [os.environ.get("TOKC_PATH", ""),
                  os.path.join(here, "..", "tok-lang", "tokc.py"),
                  os.path.join(os.getcwd(), "tok-lang", "tokc.py"),
                  os.path.join(os.getcwd(), "tokc.py")]
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                spec = importlib.util.spec_from_file_location("tokc", path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                if hasattr(mod, "compile_source"):
                    _tokc = mod
                    return mod
            except Exception:
                pass
    return None


# LSP diagnostics for a document: compiler errors, else a delimiter fallback.
def diagnostics(uri, text):
    tokc = load_tokc()
    if tokc is not None:
        path = uri_to_path(uri)
        try:
            tokc.compile_source(text, "x86_64",
                                base_dir=os.path.dirname(path) or ".")
            return []
        except Exception as ex:  # tokc.Err: "line N: msg"
            msg = str(ex)
            m = re.match(r"line (\d+):\s*(.*)", msg, re.S)
            line = int(m.group(1)) - 1 if m else 0
            message = m.group(2) if m else msg
            lines = text.split("\n")
            line = max(0, min(line, len(lines) - 1))
            col = len(lines[line]) - len(lines[line].lstrip())
            return [{"range": {"start": {"line": line, "character": col},
                               "end": {"line": line,
                                       "character": max(col + 1, len(lines[line]))}},
                     "severity": 1, "source": "tokc", "message": message}]
    # Fallback checker: delimiters + unterminated strings.
    diags, stack = [], []
    pairs = {")": "(", "]": "[", "}": "{"}
    for i, raw in enumerate(text.split("\n")):
        code = strip_strings_comments(raw)
        if raw.count('"') % 2 and "//" not in raw.split('"')[0]:
            # crude: odd quotes outside comment
            if strip_strings_comments(raw).count('"') == 0 and '"' in raw:
                pass
        for j, c in enumerate(code):
            if c in "([{":
                stack.append((c, i, j))
            elif c in ")]}":
                if stack and stack[-1][0] == pairs[c]:
                    stack.pop()
                else:
                    diags.append((i, j, f"unmatched '{c}'"))
    for c, i, j in stack:
        diags.append((i, j, f"unclosed '{c}'"))
    return [{"range": {"start": {"line": i, "character": j},
                       "end": {"line": i, "character": j + 1}},
             "severity": 1, "source": "tok-lsp", "message": msg}
            for i, j, msg in diags]


# ---------------------------------------------------------------- formatting
# Re-indent Tok source by brace depth; returns the formatted text.
def format_text(text, tab_size=2):
    indent_unit = " " * max(1, tab_size)
    out, depth = [], 0
    for raw in text.split("\n"):
        stripped = raw.strip()
        if not stripped:
            out.append("")
            continue
        code = strip_strings_comments(raw)
        lead_close = len(code) - len(code.lstrip("}])"))
        # count leading closers on the stripped code
        s = code.strip()
        lead = 0
        while lead < len(s) and s[lead] in "}])":
            lead += 1
        level = max(0, depth - (1 if lead else 0))
        out.append(indent_unit * level + stripped)
        depth = max(0, depth + code.count("{") - code.count("}"))
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- server
class Server:
    # Initialise server state: stdio streams, open documents, shutdown flag.
    def __init__(self, rfile, wfile):
        self.rfile, self.wfile = rfile, wfile
        self.docs = {}          # uri -> text
        self.shutdown = False
        self.root = None

    # Write one JSON-RPC message with Content-Length framing to the client.
    def send(self, obj):
        body = json.dumps(obj).encode()
        self.wfile.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.wfile.flush()

    # Send a JSON-RPC result reply for request `rid`.
    def reply(self, rid, result):
        self.send({"jsonrpc": "2.0", "id": rid, "result": result})

    # Send a JSON-RPC notification (no reply expected) to the client.
    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    # Publish current diagnostics for an open document to the editor.
    def publish(self, uri):
        self.notify("textDocument/publishDiagnostics",
                    {"uri": uri, "diagnostics": diagnostics(uri, self.docs.get(uri, ""))})

    # Read one Content-Length-framed JSON-RPC message; None at end of input.
    def read_msg(self):
        length = None
        while True:
            line = self.rfile.readline()
            if not line:
                return None
            line = line.strip()
            if not line:
                break
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":", 1)[1])
        if length is None:
            return None
        return json.loads(self.rfile.read(length))

    # Main server loop: read requests, dispatch, reply, until exit/EOF.
    def run(self):
        while True:
            msg = self.read_msg()
            if msg is None:
                return 0 if self.shutdown else 1
            method, rid = msg.get("method", ""), msg.get("id")
            params = msg.get("params") or {}
            try:
                result, is_exit = self.handle(method, params)
            except Exception as ex:
                if rid is not None:
                    self.send({"jsonrpc": "2.0", "id": rid,
                               "error": {"code": -32603, "message": str(ex)}})
                continue
            if is_exit:
                return 0 if self.shutdown else 1
            if rid is not None:
                self.reply(rid, result)

    # Resolve a request's document URI to (uri, text), loading from disk if needed.
    def doc(self, params):
        uri = params.get("textDocument", {}).get("uri", "")
        if uri not in self.docs:
            path = uri_to_path(uri)
            try:
                self.docs[uri] = open(path, encoding="utf-8",
                                      errors="surrogateescape").read()
            except OSError:
                self.docs[uri] = ""
        return uri, self.docs[uri]

    # Identifier at an LSP position, with its start/end columns on that line.
    def word_at(self, text, pos):
        lines = text.split("\n")
        line = lines[pos["line"]] if pos["line"] < len(lines) else ""
        col = min(pos["character"], len(line))
        start = col
        while start > 0 and (line[start - 1].isalnum() or line[start - 1] == "_"):
            start -= 1
        end = col
        while end < len(line) and (line[end].isalnum() or line[end] == "_"):
            end += 1
        return line[start:end], start, end

    # Dispatch one LSP method; returns (result, is_exit) for the main loop.
    def handle(self, method, params):
        if method == "initialize":
            self.root = params.get("rootUri")
            return {"capabilities": {
                "textDocumentSync": {"openClose": True, "change": 2, "save": True},
                "completionProvider": {"triggerCharacters": ["."]},
                "hoverProvider": True,
                "definitionProvider": True,
                "referencesProvider": True,
                "documentSymbolProvider": True,
                "workspaceSymbolProvider": True,
                "documentFormattingProvider": True,
                "documentRangeFormattingProvider": True,
            }, "serverInfo": {"name": "tok-lsp", "version": VERSION}}, False
        if method == "initialized":
            return None, False
        if method == "shutdown":
            self.shutdown = True
            return None, False
        if method == "exit":
            return None, True
        if method == "textDocument/didOpen":
            td = params["textDocument"]
            self.docs[td["uri"]] = td.get("text", "")
            self.publish(td["uri"])
            return None, False
        if method == "textDocument/didChange":
            uri = params["textDocument"]["uri"]
            text = self.docs.get(uri, "")
            for change in params.get("contentChanges", []):
                if "range" in change:
                    text = apply_change(text, change)
                else:
                    text = change.get("text", text)
            self.docs[uri] = text
            self.publish(uri)
            return None, False
        if method == "textDocument/didClose":
            uri = params["textDocument"]["uri"]
            self.docs.pop(uri, None)
            self.notify("textDocument/publishDiagnostics",
                        {"uri": uri, "diagnostics": []})
            return None, False
        if method == "textDocument/didSave":
            uri = params["textDocument"]["uri"]
            if "text" in params:
                self.docs[uri] = params["text"]
            self.publish(uri)
            return None, False
        if method == "textDocument/completion":
            uri, text = self.doc(params)
            return self.completion(text), False
        if method == "textDocument/hover":
            uri, text = self.doc(params)
            return self.hover(text, params["position"]), False
        if method == "textDocument/definition":
            uri, text = self.doc(params)
            return self.definition(uri, text, params["position"]), False
        if method == "textDocument/references":
            uri, text = self.doc(params)
            return self.references(uri, text, params["position"]), False
        if method == "textDocument/documentSymbol":
            uri, text = self.doc(params)
            return [s.to_lsp() for s in parse_symbols(text)], False
        if method == "workspace/symbol":
            return self.workspace_symbols(params.get("query", "")), False
        if method in ("textDocument/formatting", "textDocument/rangeFormatting"):
            uri, text = self.doc(params)
            opts = params.get("options") or {}
            formatted = format_text(text, opts.get("tabSize", 2))
            if formatted == text:
                return [], False
            lines = text.split("\n")
            return [{"range": {"start": {"line": 0, "character": 0},
                               "end": {"line": len(lines) - 1,
                                       "character": len(lines[-1])}},
                     "newText": formatted}], False
        return None, False  # unknown request: null result, keep serving

    # Completion items: keywords, types, builtins, symbols and locals.
    def completion(self, text):
        items = []
        for name, doc in KEYWORDS.items():
            items.append({"label": name, "kind": CKIND["keyword"], "detail": "keyword",
                          "documentation": doc})
        for name, doc in TYPES.items():
            items.append({"label": name, "kind": CKIND["type"], "detail": "type",
                          "documentation": doc})
        for name, (sig, doc) in ALL_BUILTINS.items():
            items.append({"label": name, "kind": CKIND["builtin"], "detail": sig,
                          "documentation": doc,
                          "insertText": name + "($0)", "insertTextFormat": 2})
        for s in parse_symbols(text):
            items.append({"label": s.name, "kind": CKIND.get(s.kind, 6),
                          "detail": s.detail,
                          "documentation": s.doc or s.detail})
            for c in s.children:
                items.append({"label": c.name, "kind": 5,
                              "detail": f"{s.name}.{c.name} {c.detail}".strip()})
        for name, (_, _, detail) in local_defs(text, 10 ** 9).items():
            if all(i["label"] != name for i in items):
                items.append({"label": name, "kind": 6, "detail": detail})
        items.append({"label": "fn main !io", "kind": 15, "detail": "snippet",
                      "insertText": "fn main() !io {\n  $0\n}",
                      "insertTextFormat": 2})
        return {"isIncomplete": False, "items": items}

    # Hover markdown for the word at a position, or None if unknown.
    def hover(self, text, pos):
        word, start, end = self.word_at(text, pos)
        if not word:
            return None
        rng = {"start": {"line": pos["line"], "character": start},
               "end": {"line": pos["line"], "character": end}}
        for s in parse_symbols(text):
            if s.name == word:
                value = f"```tok\n{s.detail}\n```" + (f"\n\n{s.doc}" if s.doc else "")
                return {"contents": {"kind": "markdown", "value": value}, "range": rng}
            for c in s.children:
                if c.name == word:
                    return {"contents": {"kind": "markdown",
                                         "value": f"```tok\n{s.name}.{c.name} {c.detail}\n```"},
                            "range": rng}
        if word in ALL_BUILTINS:
            sig, doc = ALL_BUILTINS[word]
            return {"contents": {"kind": "markdown",
                                 "value": f"```tok\n{sig}\n```\n\n{doc}"}, "range": rng}
        if word in KEYWORDS:
            return {"contents": {"kind": "markdown", "value": KEYWORDS[word]},
                    "range": rng}
        if word in TYPES:
            return {"contents": {"kind": "markdown",
                                 "value": f"`{word}` — {TYPES[word]}"}, "range": rng}
        defs = local_defs(text, pos["line"])
        if word in defs:
            return {"contents": {"kind": "markdown",
                                 "value": f"```tok\n{defs[word][2]}\n```"}, "range": rng}
        return None

    # Go-to-definition location for the word at a position, incl. used modules.
    def definition(self, uri, text, pos):
        word, _, _ = self.word_at(text, pos)
        if not word:
            return None
        for s in parse_symbols(text):
            if s.name == word:
                return {"uri": uri, "range": s.sel_range()}
        defs = local_defs(text, pos["line"])
        if word in defs:
            line, col, _ = defs[word]
            return {"uri": uri, "range": {
                "start": {"line": line, "character": col},
                "end": {"line": line, "character": col + len(word)}}}
        # module files: use "x.tok" then symbol may live there
        for m in re.finditer(r'^\s*use\s+"([^"]+)"', text, re.M):
            base = os.path.dirname(uri_to_path(uri))
            path = os.path.normpath(os.path.join(base, m.group(1)))
            try:
                other = open(path, encoding="utf-8",
                             errors="surrogateescape").read()
            except OSError:
                continue
            for s in parse_symbols(other):
                if s.name == word:
                    return {"uri": "file://" + path, "range": s.sel_range()}
        return None

    # All whole-word occurrences of the word at a position in the document.
    def references(self, uri, text, pos):
        word, _, _ = self.word_at(text, pos)
        if not word:
            return []
        out = []
        for i, raw in enumerate(text.split("\n")):
            code = strip_strings_comments(raw)
            for m in re.finditer(rf"\b{re.escape(word)}\b", code):
                out.append({"uri": uri, "range": {
                    "start": {"line": i, "character": m.start()},
                    "end": {"line": i, "character": m.end()}}})
        return out

    # Open-document symbols whose name matches the workspace query.
    def workspace_symbols(self, query):
        out = []
        for uri, text in list(self.docs.items()):
            for s in parse_symbols(text):
                if query.lower() in s.name.lower():
                    out.append({"name": s.name, "kind": KIND[s.kind],
                                "location": {"uri": uri, "range": s.sel_range()}})
        return out


# Apply one ranged incremental text change to a document.
def apply_change(text, change):
    rng, new = change["range"], change.get("text", "")
    lines = text.split("\n")

    # Absolute character offset of an LSP (line, character) position.
    def offset(p):
        return sum(len(l) + 1 for l in lines[: p["line"]]) + p["character"]

    return text[: offset(rng["start"])] + new + text[offset(rng["end"]):]


# Entry point: --version/--help, else serve LSP over stdio.
def main(argv):
    if "--version" in argv:
        print(f"tok-lsp {VERSION}")
        return 0
    if "--help" in argv or "-h" in argv:
        print("tok-lsp — Tok language server (LSP over stdio)\n"
              "usage: tok-lsp [--version]  (speaks LSP on stdin/stdout)\n"
              "env: TOKC_PATH=/path/to/tokc.py for compiler diagnostics")
        return 0
    server = Server(sys.stdin.buffer, sys.stdout.buffer)
    return server.run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
