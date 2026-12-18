"""Regression tests for jsonl_search.

Every test works on generated files in a temporary folder; nothing touches
real data.  Run with:  python -m unittest discover -s tests -v
"""

import gzip
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import jsonl_search as js  # noqa: E402
from rich.console import Console  # noqa: E402


def quiet_console() -> io.StringIO:
    buf = io.StringIO()
    js.console = Console(file=buf, width=160, force_terminal=False, color_system=None)
    return buf


# Lines that real exports contain, each with a reason it could be missed.
TRICKY_LINES = [
    b'\xef\xbb\xbf{"id": "A1", "name": "\xc3\x85ngstr\xc3\xb6m", "email": "First@Example.COM", '
    b'"phone": "06-12 34 56 78"}\r\n',                                         # BOM + CRLF
    b'{"id": "A2", "name": "\xd0\x98\xd0\xb2\xd0\xb0\xd0\xbd \xd0\x9f\xd0\xb5\xd1\x82\xd1\x80\xd0\xbe\xd0\xb2", '
    b'"address": {"city": "Utrecht", "zip": "3511 AB"}, "tags": ["vip", "beta"], '
    b'"age": 42, "active": true, "score": 1.5}\n',                              # Cyrillic, nesting, numbers
    b'\n',                                                                      # blank line
    b'{"id": "A3", "name": "Caf\xe9 M\xfcller", "note": "[/] [bold]x[/bold] 50% a_b"}\n',  # cp1252, markup
    b'this is not json\n',                                                      # garbage
    b'[1, 2, 3]\n',                                                             # not an object
    b'{"id": "A4", "orders": [{"sku": "X-1"}, {"sku": "Y-2"}], "birthdate": "15-07-1990", '
    b'"photo_url": "http://x/y.png", "user": {"recordId": "R-9"}}\n',            # arrays of objects
    b'{"id": "A5", "late_field": "only here", "blob": "' + b"x" * 2000 + b'"}',  # late field, no final newline
]


class TempDirTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)          # runs after the state.close cleanups below
        self.dir = Path(tmp.name)
        self.out = quiet_console()

    def write(self, name: str, data: bytes) -> Path:
        path = self.dir / name
        path.write_bytes(data)
        return path

    def build(self, path: Path, workers: int = 1, **opts) -> js.AppState:
        index = path.with_name(path.name + ".idx")
        self.assertTrue(js.build_index(path, index, workers, **opts), self.out.getvalue())
        state = js.AppState(path, index)
        state.load_fields()
        self.addCleanup(state.close)
        return state

    def ids(self, state: js.AppState, query: str, fuzzy: bool = False) -> list[str]:
        terms = js.parse_terms(query)
        self.assertIsInstance(terms, list, terms)
        if fuzzy:
            terms = [(f, v, True) for f, v, _ in terms]
        return [r.get("id") for r in state.fetch_offsets(state.query(terms))]


class ParseLineTests(unittest.TestCase):
    def test_accepts_real_world_variants(self):
        cases = {
            b'\xef\xbb\xbf{"a": 1}\r\n': {"a": 1},
            b'  {"a": 1},  ': {"a": 1},          # element of a one-per-line JSON array
            b'[{"a": 1},': {"a": 1},             # first element on the opening bracket line
            b'{"a": 1}]': {"a": 1},              # last element on the closing bracket line
            b'[{"a": 1}]': {"a": 1},
            b'{"a": "caf\xe9"}': {"a": "café"},  # Windows-1252
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(js.parse_line(raw)[0], expected)
        self.assertTrue(js.parse_line(b'{"a": "caf\xe9"}')[2])

    def test_no_data_lines_are_not_errors(self):
        for raw in (b"", b"\r\n", b"   ", b"[", b"]", b"\x00\x00\x00", b"\xef\xbb\xbf"):
            with self.subTest(raw=raw):
                self.assertEqual(js.parse_line(raw)[:2], (None, None))

    def test_errors_carry_a_reason(self):
        for raw in (b"not json", b"[1, 2]", b'"text"', b'{"a": }'):
            with self.subTest(raw=raw):
                obj, error, _ = js.parse_line(raw)
                self.assertIsNone(obj)
                self.assertTrue(error)

    def test_sniff_format_rejects_unreadable_containers(self):
        with tempfile.TemporaryDirectory() as tmp:
            gz = Path(tmp, "a.jsonl.gz")
            with gzip.open(gz, "wb") as fh:
                fh.write(b'{"a": 1}\n')
            u16 = Path(tmp, "b.jsonl")
            u16.write_text('{"a": 1}\n', encoding="utf-16")
            ok = Path(tmp, "c.jsonl")
            ok.write_bytes(b'{"a": 1}\n')
            self.assertIn("gzip", js.sniff_format(gz))
            self.assertIn("UTF-16", js.sniff_format(u16))
            self.assertIsNone(js.sniff_format(ok))


class FlattenTests(unittest.TestCase):
    def test_iter_values_covers_every_scalar(self):
        rec = {"a": "x", "n": 3, "f": 1.5, "b": False, "none": None,
               "o": {"p": {"q": "deep"}}, "l": ["u", {"v": "w"}], "empty": []}
        self.assertEqual(sorted(js.iter_values(rec)), sorted([
            ("a", "x"), ("n", "3"), ("f", "1.5"), ("b", "false"),
            ("o.p.q", "deep"), ("l", "u"), ("l.v", "w"),
        ]))

    def test_redact_record_by_path(self):
        rec = {"email": "a@b", "address": {"city": "X", "zip": "1"}, "list": [{"email": "keep"}]}
        out = js.redact_record(rec, {"email", "address.city"})
        self.assertEqual(out, {"email": js.REDACTED, "address": {"city": js.REDACTED, "zip": "1"},
                               "list": [{"email": "keep"}]})


class NormalizerTests(unittest.TestCase):
    def test_text_keeps_non_latin_scripts(self):
        self.assertEqual(js.normalize("name", "Иван ПЕТРОВ"), "иван петров")
        self.assertEqual(js.normalize("name", "東京"), "東京")
        self.assertEqual(js.normalize("name", "Ångström  Café"), "angstrom cafe")

    def test_default_is_unicode_case_insensitive(self):
        self.assertEqual(js.normalize("note", "ÉCOLE Straße"), js.normalize("note", "école strasse"))

    def test_dates(self):
        for raw in ("15-07-1990", "1990-07-15", "19900715", "15/07/1990", "1990-7-15", "15.07.1990"):
            with self.subTest(raw=raw):
                self.assertEqual(js.normalize("birthdate", raw), "1990-07-15")
        self.assertEqual(js.normalize("birthdate", "1990-07-15T10:00Z"), "1990-07-15t10:00z")
        self.assertEqual(js.normalize("updated_by", "A-B-1234"), "a-b-1234")  # not a date

    def test_phone_and_ids(self):
        self.assertEqual(js.normalize("phone", "+31 (0)6-1234"), "+31061234")
        self.assertEqual(js.normalize("phone", "0031 6 12"), "+31612")
        self.assertEqual(js.normalize("passport_no", "ab 12-34"), "ab1234")

    def test_id_field_detection(self):
        for name in ("id", "Id", "record_id", "recordId", "UserID", "Id__c", "user.uuid", "api_key"):
            self.assertTrue(js._is_id_field(name), name)
        for name in ("valid", "paid", "provider", "width", "keyboard", "idea"):
            self.assertFalse(js._is_id_field(name), name)


class QueryParserTests(unittest.TestCase):
    def setUp(self):
        js.FIELD_ALIASES = js._make_aliases(["FirstName", "address.city", "user.city", "email", "note"])

    def test_aliases(self):
        self.assertEqual(js.resolve_field("first"), "FirstName")
        self.assertEqual(js.resolve_field("first_name"), "FirstName")
        self.assertEqual(js.resolve_field("address.city"), "address.city")
        self.assertEqual(js.resolve_field("city"), "address.city")      # first claim wins
        self.assertEqual(js.resolve_field("ANY"), js.ANY_FIELD)

    def test_terms(self):
        self.assertEqual(js.parse_terms('first:van der berg ~email:gmail address.city:"Den Haag"'), [
            ("FirstName", "van der berg", False), ("email", "gmail", True), ("address.city", "Den Haag", False)])
        self.assertEqual(js.parse_terms("note:http://x.y/z?a=1"), [("note", "http://x.y/z?a=1", False)])
        self.assertIn("Unknown field", js.parse_terms("nope:1"))
        self.assertIn("No valid terms", js.parse_terms("just words"))


class IndexTests(TempDirTest):
    def test_nothing_is_missed(self):
        state = self.build(self.write("t.jsonl", b"".join(TRICKY_LINES)), workers=2)
        cases = {
            "name:angstrom": ["A1"],
            "email:first@example.com": ["A1"],
            "phone:0612345678": ["A1"],
            "phone:+31 6 12345678": ["A1"],              # country code vs. local notation
            "name:иван петров": ["A2"],
            "name:cafe muller": ["A3"],                  # Windows-1252 line
            "address.city:UTRECHT": ["A2"],
            "city:utrecht": ["A2"],                      # leaf alias of a nested field
            "zip:3511 ab": ["A2"],
            "tags:beta": ["A2"],
            "age:42": ["A2"],
            "score:1.5": ["A2"],
            "active:true": ["A2"],
            "sku:Y-2": ["A4"],                           # array of objects
            "recordid:r-9": ["A4"],
            "birthdate:1990": ["A4"],                    # partial date
            "birthdate:1990-07-15": ["A4"],
            "photo_url:http://x/y.png": ["A4"],          # used to be skipped by name
            "late_field:only here": ["A5"],              # first seen on the last line
            "any:first@example.com": ["A1"],
            "any:only here": ["A5"],
            "id:A1 email:first@example.com": ["A1"],     # AND
            "id:A1 email:other@example.com": [],
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                self.assertEqual(self.ids(state, query), expected)

    def test_fuzzy_and_like_escaping(self):
        state = self.build(self.write("t.jsonl", b"".join(TRICKY_LINES)))
        self.assertEqual(self.ids(state, "note:50%", fuzzy=True), ["A3"])
        self.assertEqual(self.ids(state, "note:a_b", fuzzy=True), ["A3"])
        self.assertEqual(self.ids(state, "note:5_%", fuzzy=True), [])     # wildcards are literal
        self.assertEqual(self.ids(state, "phone:12 34", fuzzy=True), ["A1"])
        self.assertEqual(self.ids(state, "any:müller", fuzzy=True), ["A3"])
        self.assertEqual(state.count(js.parse_terms("tags:vip")), 1)

    def test_statistics_and_errors(self):
        state = self.build(self.write("t.jsonl", b"".join(TRICKY_LINES)))
        info = state.index_info()
        self.assertEqual(info["total_lines"], "5")
        self.assertEqual(info["errors"], "2")
        self.assertEqual(info["fallback_decoded"], "1")
        self.assertEqual(info["long_values"], "1")
        self.assertEqual([r for _, r in state.error_samples()],
                         ["invalid JSON: Expecting value", "not a JSON object (list)"])
        self.assertEqual(state.field_stats()["blob"], (0, 1))
        self.assertEqual(state.read_raw_line(state.error_samples()[0][0]), "this is not json")

    def test_value_length_limit_and_skip_patterns(self):
        path = self.write("t.jsonl", b"".join(TRICKY_LINES))
        state = self.build(path, max_value_len=0, skip_fields="photo*, ADDRESS.*")
        self.assertEqual(state.field_stats()["blob"], (1, 0))
        self.assertNotIn("photo_url", js.INDEXED_FIELDS)
        self.assertNotIn("address.city", js.INDEXED_FIELDS)
        self.assertIn("tags", js.INDEXED_FIELDS)

    def test_offsets_survive_chunk_boundaries(self):
        lines = []
        for i in range(3000):
            pad = "é" * (i % 37)                              # multi-byte, varying lengths
            lines.append(json.dumps({"id": f"r{i}", "pad": pad, "n": {"k": i}}, ensure_ascii=False))
        path = self.write("many.jsonl", ("\r\n".join(lines)).encode("utf-8"))   # CRLF, no final newline
        state = self.build(path, workers=4)
        self.assertEqual(state.index_info()["total_lines"], "3000")
        for i in (0, 1, 999, 1500, 2998, 2999):
            with self.subTest(i=i):
                self.assertEqual(self.ids(state, f"id:r{i}"), [f"r{i}"])
                self.assertEqual(self.ids(state, f"n.k:{i}"), [f"r{i}"])

    def test_one_object_per_line_json_array(self):
        state = self.build(self.write("a.json", b'[\n{"id": "B1"},\n{"id": "B2"}\n]\n'))
        self.assertEqual(state.index_info()["errors"], "0")
        self.assertEqual(self.ids(state, "id:b2"), ["B2"])

    def test_not_jsonl_is_explained(self):
        path = self.write("pretty.json", b'{\n  "id": "x",\n  "a": 1\n}\n')
        self.assertTrue(js.build_index(path, path.with_suffix(".idx"), 1))
        self.assertIn("No records were found", self.out.getvalue())
        gz = self.write("x.jsonl.gz", gzip.compress(b'{"a": 1}\n'))
        self.assertFalse(js.build_index(gz, gz.with_suffix(".idx"), 1))
        self.assertIn("gzip", self.out.getvalue())

    def test_failed_rebuild_keeps_the_old_index(self):
        path = self.write("t.jsonl", b'{"id": "old"}\n')
        index = path.with_name("t.jsonl.idx")
        self.build(path).close()
        before = index.read_bytes()
        path.write_bytes(b'{"id": "new"}\n')
        with mock.patch.object(js.os, "replace", side_effect=OSError("disk full")):
            self.assertFalse(js.build_index(path, index, 1))
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["t.jsonl", "t.jsonl.idx"])

    def test_old_index_format_asks_for_reindex(self):
        path = self.write("t.jsonl", b'{"id": "x"}\n')
        index = path.with_name("t.jsonl.idx")
        import sqlite3
        con = sqlite3.connect(index)
        con.execute("CREATE TABLE _meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute("INSERT INTO _meta VALUES ('fields', '[\"id\"]')")
        con.commit()
        con.close()
        state = js.AppState(path, index)
        self.addCleanup(state.close)
        self.assertIn("reindex", state.index_problem())


class StateTests(TempDirTest):
    def test_export_redacts_and_refuses_to_overwrite(self):
        state = self.build(self.write("t.jsonl", b"".join(TRICKY_LINES)))
        offsets = state.query(js.parse_terms("id:A2"))
        out = self.dir / "out.jsonl"
        self.assertEqual(state.export_offsets(offsets, out, redact={"address.city", "name"}), 1)
        rec = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(rec["address"], {"city": js.REDACTED, "zip": "3511 AB"})
        self.assertEqual(rec["name"], js.REDACTED)
        with self.assertRaises(FileExistsError):
            state.export_offsets(offsets, out)
        self.assertEqual(state.export_offsets(offsets, out, overwrite=True), 1)
        self.assertEqual(js._object_path("ADDRESS"), "address")
        self.assertIsNone(js._object_path("addr"))
        with self.assertRaises(OSError):
            state.export_offsets(offsets, state.data_path, overwrite=True)
        self.assertEqual([p.name for p in self.dir.glob(".*.tmp")], [])

    def test_random_offsets_point_at_records(self):
        state = self.build(self.write("t.jsonl", b"".join(TRICKY_LINES)))
        offsets = state.random_offsets(5)
        self.assertGreaterEqual(len(offsets), 3)
        self.assertEqual(len(state.fetch_offsets(offsets)), len(offsets))

    def test_rendering_never_interprets_data_as_markup(self):
        rec = {"id": "[/]", "name": "[bold]x[/", "nested": {"a": [1, "[red]"]}, "flag": True, "paid": False}
        js.console.print(js.render_summary_table([rec], title="t"))
        js.console.print(js.render_full_record(rec))
        text = self.out.getvalue()
        self.assertIn("[bold]x[/", text)
        self.assertIn("nested.a[1]", text)
        self.assertIn("true", text)
        self.assertIn("false", text)                # a false value is information, not noise


class CommandLineTests(TempDirTest):
    def run_tool(self, path: Path, commands: str, *extra: str) -> str:
        env = dict(os.environ, PYTHONIOENCODING="", COLUMNS="160")
        proc = subprocess.run(
            [sys.executable, str(ROOT / "jsonl_search.py"), str(path), "--workers", "2", *extra],
            input=commands.encode("utf-8"), capture_output=True, env=env, timeout=120, cwd=self.dir,
        )
        output = proc.stdout.decode("utf-8", errors="replace") + proc.stderr.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, output)
        self.assertNotIn("Traceback", output)
        return output

    def test_piped_session(self):
        path = self.write("t.jsonl", b"".join(TRICKY_LINES))
        out = self.run_tool(path, "\n".join([
            "index", "count name:иван петров", "search any:only here", "show 1",
            "fields", "errors", "info", "sample 2", "export --redact email e.jsonl", "bogus", "quit",
        ]) + "\n")
        self.assertIn("Indexed 5 records", out)
        self.assertRegex(out, r"1 match\(es\)")
        self.assertIn("late_field", out)
        self.assertIn("this is not json", out)
        self.assertIn("Unknown command", out)
        exported = json.loads((self.dir / "e.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(exported["id"], "A5")

    def test_version_without_dependencies_loaded(self):
        proc = subprocess.run([sys.executable, str(ROOT / "jsonl_search.py"), "--version"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.stdout.strip(), f"jsonl_search {js.__version__}")


class DemoDataTests(TempDirTest):
    def test_generated_demo_is_fully_indexed(self):
        sys.path.insert(0, str(ROOT / "demo"))
        self.addCleanup(sys.path.remove, str(ROOT / "demo"))
        import make_demo_data

        path = self.dir / "demo.jsonl"
        stats = make_demo_data.generate(path, 20_000, seed=3)
        self.assertGreater(stats["broken"] + stats["cp1252"], 0)
        state = self.build(path, workers=3)
        info = state.index_info()
        self.assertEqual(int(info["total_lines"]), stats["records"])
        self.assertEqual(int(info["errors"]), stats["broken"])
        # Truncated lines cut inside a multi-byte character are not valid UTF-8 either.
        self.assertGreaterEqual(int(info["fallback_decoded"]), stats["cp1252"])
        for field in ("loyalty_tier", "orders.sku", "orders.paid", "address.city", "credit_score"):
            self.assertIn(field, js.INDEXED_FIELDS)

        ex = stats["example"]
        digits = "".join(ch for ch in ex["phone"] if ch.isdigit())
        for query in (f"any:{ex['customer_id']}", f"phone:+316{digits[-8:]}",
                      f"email:{ex['email'].upper()}", f"customer_id:{ex['customer_id']} birthdate:{ex['birthdate']}"):
            with self.subTest(query=query):
                self.assertIn(ex["customer_id"], [r["customer_id"] for r in
                                                  state.fetch_offsets(state.query(js.parse_terms(query)))])
        self.assertGreater(state.count(js.parse_terms("lastname:muller")), 0)
        self.assertGreater(state.count(js.parse_terms("first:иван")), 0)
        self.assertGreater(state.count(js.parse_terms("city:liege")), 0)


class RepositoryTests(unittest.TestCase):
    def test_release_helper(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import release
        finally:
            sys.path.pop(0)
        self.assertEqual(release.check(f"v{js.__version__}"), js.__version__)
        self.assertIn("###", release.notes(js.__version__))
        with self.assertRaises(SystemExit):
            release.check("v0.0.0")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "release.zip"
        release.build_zip(out)
        import zipfile
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
            ps1 = zf.read(f"jsonl_search-v{js.__version__}/run.ps1")
        self.assertIn(f"jsonl_search-v{js.__version__}/jsonl_search.py", names)
        self.assertNotIn(b"\n", ps1.replace(b"\r\n", b""))    # CRLF only

    def test_launcher_dependencies_match_pyproject(self):
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        declared = re.search(r"dependencies = \[(.*?)\]", pyproject, re.S).group(1)
        wanted = sorted(re.findall(r'"([^"]+)"', declared))
        for launcher in ("run.ps1", "run.sh"):
            text = (ROOT / launcher).read_text(encoding="utf-8")
            line = next(ln for ln in text.splitlines() if re.match(r"^\s*\$?Dependencies\s*=|^DEPENDENCIES=", ln))
            with self.subTest(launcher=launcher):
                self.assertEqual(sorted(re.findall(r'"([^"]+)"', line)), wanted)

    def test_version_strings_agree(self):
        self.assertIn(f"## {js.__version__}", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_powershell_files_are_ascii(self):
        for name in ("run.ps1", "jsonl_search.cmd"):
            with self.subTest(name=name):
                (ROOT / name).read_bytes().decode("ascii")


if __name__ == "__main__":
    unittest.main()
