#!/usr/bin/env python3
import json, os, subprocess, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tok_lsp

SRC = """// Adds two numbers.
fn add(a:i64, b:i64) -> i64 {
ret a + b
}
struct Point { x:i64, y:i64 }
enum Shape { Circle(i64), Empty }
fn main() !io {
p := Point{x:1, y:2}
print(add(p.x, 2))
}
"""
URI = "file:///tmp/test.tok"

class Unit(unittest.TestCase):
    def test_symbols(self):
        syms = tok_lsp.parse_symbols(SRC)
        self.assertEqual([s.name for s in syms], ["add", "Point", "Shape", "main"])
        self.assertEqual([c.name for c in syms[1].children], ["x", "y"])
        self.assertEqual([c.name for c in syms[2].children], ["Circle", "Empty"])
        self.assertIn("Adds two", syms[0].doc)

    def test_document_symbol_selection_ranges_are_contained(self):
        # Regression: VS Code rejects document symbols when selectionRange
        # falls outside range, as it did for one-line struct/enum/global
        # declarations whose full range ended at character 0.
        src = SRC + """answer := 42
struct Multi {
  first:i64,
  second:i64
}
enum Choice {
  Yes,
  No
}
fn one() -> i64 { ret 1 }
"""
        def pos(p):
            return p["line"], p["character"]
        def check(sym):
            self.assertLessEqual(pos(sym["range"]["start"]),
                                 pos(sym["selectionRange"]["start"]), sym)
            self.assertLessEqual(pos(sym["selectionRange"]["end"]),
                                 pos(sym["range"]["end"]), sym)
            for child in sym["children"]:
                check(child)
        symbols = [s.to_lsp() for s in tok_lsp.parse_symbols(src)]
        for sym in symbols:
            check(sym)
        by_name = {s["name"]: s for s in symbols}
        self.assertEqual(
            [c["selectionRange"]["start"]["line"]
             for c in by_name["Multi"]["children"]],
            [by_name["Multi"]["range"]["start"]["line"] + 1,
             by_name["Multi"]["range"]["start"]["line"] + 2])
        self.assertEqual(
            [c["selectionRange"]["start"]["line"]
             for c in by_name["Choice"]["children"]],
            [by_name["Choice"]["range"]["start"]["line"] + 1,
             by_name["Choice"]["range"]["start"]["line"] + 2])

    def test_format(self):
        out = tok_lsp.format_text(SRC)
        self.assertIn("\n  ret a + b\n", out)
        self.assertTrue(out.endswith("\n"))
        self.assertEqual(tok_lsp.format_text(out), out)  # idempotent

    def test_format_keeps_strings(self):
        src = 'fn main() !io {\nprint("} not a brace")\n}\n'
        self.assertIn('print("} not a brace")', tok_lsp.format_text(src))

    def test_diagnostics_good_and_bad(self):
        self.assertEqual(tok_lsp.diagnostics(URI, SRC), [])
        if tok_lsp.load_tokc() is not None:
            # Real compiler present: undefined name is a tokc error.
            bad = tok_lsp.diagnostics(URI, "fn main() !io {\n  print(nope)\n}\n")
            self.assertTrue(bad and bad[0]["severity"] == 1)
            self.assertEqual(bad[0]["source"], "tokc")
            self.assertEqual(bad[0]["range"]["start"]["line"], 1)
        else:
            # Clean clone without tokc: fallback checker catches
            # unbalanced delimiters and labels itself tok-lsp.
            bad = tok_lsp.diagnostics(URI, "fn main() !io {\n  print(1)\n")
            self.assertTrue(bad and bad[0]["severity"] == 1)
            self.assertEqual(bad[0]["source"], "tok-lsp")

    def test_apply_change(self):
        text = "abc\ndef\n"
        ch = {"range": {"start": {"line": 0, "character": 1},
                        "end": {"line": 1, "character": 1}}, "text": "X"}
        self.assertEqual(tok_lsp.apply_change(text, ch), "aXef\n")

class Protocol(unittest.TestCase):
    def run_server(self, messages):
        proc = subprocess.Popen(
            [sys.executable, os.path.join(os.path.dirname(__file__), "..", "tok_lsp.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        payload = b""
        for m in messages:
            body = json.dumps(m).encode()
            payload += b"Content-Length: %d\r\n\r\n" % len(body) + body
        out, _ = proc.communicate(payload, timeout=20)
        msgs, rest = [], out
        while rest:
            head, rest = rest.split(b"\r\n\r\n", 1)
            n = int(head.split(b":")[1])
            msgs.append(json.loads(rest[:n])); rest = rest[n:]
        return proc.returncode, msgs

    def test_full_session(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "initialized", "params": {}},
            {"jsonrpc": "2.0", "method": "textDocument/didOpen",
             "params": {"textDocument": {"uri": URI, "languageId": "tok",
                                         "version": 1, "text": SRC}}},
            {"jsonrpc": "2.0", "id": 2, "method": "textDocument/completion",
             "params": {"textDocument": {"uri": URI},
                        "position": {"line": 8, "character": 2}}},
            {"jsonrpc": "2.0", "id": 3, "method": "textDocument/hover",
             "params": {"textDocument": {"uri": URI},
                        "position": {"line": 8, "character": 7}}},  # add
            {"jsonrpc": "2.0", "id": 4, "method": "textDocument/definition",
             "params": {"textDocument": {"uri": URI},
                        "position": {"line": 8, "character": 7}}},
            {"jsonrpc": "2.0", "id": 5, "method": "textDocument/documentSymbol",
             "params": {"textDocument": {"uri": URI}}},
            {"jsonrpc": "2.0", "id": 6, "method": "textDocument/formatting",
             "params": {"textDocument": {"uri": URI},
                        "options": {"tabSize": 2, "insertSpaces": True}}},
            {"jsonrpc": "2.0", "id": 7, "method": "shutdown", "params": None},
            {"jsonrpc": "2.0", "method": "exit"},
        ]
        code, replies = self.run_server(msgs)
        self.assertEqual(code, 0)
        by_id = {r["id"]: r.get("result") for r in replies if "id" in r}
        caps = by_id[1]["capabilities"]
        for k in ("completionProvider", "hoverProvider", "definitionProvider",
                  "documentSymbolProvider", "documentFormattingProvider"):
            self.assertIn(k, caps)
        labels = [i["label"] for i in by_id[2]["items"]]
        for want in ("fn", "print", "add", "Point", "i64", "sqrt"):
            self.assertIn(want, labels)
        self.assertIn("fn add", by_id[3]["contents"]["value"])
        self.assertEqual(by_id[4]["range"]["start"]["line"], 1)
        self.assertEqual([s["name"] for s in by_id[5]],
                         ["add", "Point", "Shape", "main"])
        def check_contained(sym):
            start = (sym["range"]["start"]["line"],
                     sym["range"]["start"]["character"])
            sel_start = (sym["selectionRange"]["start"]["line"],
                         sym["selectionRange"]["start"]["character"])
            sel_end = (sym["selectionRange"]["end"]["line"],
                       sym["selectionRange"]["end"]["character"])
            end = (sym["range"]["end"]["line"],
                   sym["range"]["end"]["character"])
            self.assertLessEqual(start, sel_start, sym)
            self.assertLessEqual(sel_end, end, sym)
            for child in sym["children"]:
                check_contained(child)
        for sym in by_id[5]:
            check_contained(sym)
        self.assertIn("  ret a + b", by_id[6][0]["newText"])
        diags = [r for r in replies
                 if r.get("method") == "textDocument/publishDiagnostics"]
        self.assertTrue(diags and diags[0]["params"]["diagnostics"] == [])

if __name__ == "__main__":
    unittest.main(verbosity=2)
