"""Tests for tests/verify.py against a stub server. Run them with: python3 tests/verify_test.py

Each case copies realm.yml, the battery, its library and the expected rows into a fresh temporary
folder, changes the copy when the case needs it, serves stub view answers on a local port, and
runs the battery there. Each test is named with the guarantee it proves (E1 to E5, I1) or its
case number (V1 to V10, and R1 to R12 for realm.yml text a YAML loader reads differently).
"""
import http.server
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COPIED = ["realm.yml", "tests/verify.py", "tests/lib/short.py", "tests/fixtures/expected-rows.json"]
INVOKE = re.compile(r"^/api/v1/views/([^/]+)/invoke$")

# The rows the three diagnosed views answer by default: a row that matches nothing, then the
# PetClinic diagnosis with more keys than the expected row lists. Written out here on purpose,
# so a wrong expected-rows.json cannot pass by agreeing with itself.
UNRELATED = {"frame": "x.Y.z", "line": 1, "commit": "0000000"}
DIAGNOSIS = {
    "exception": "java.lang.NullPointerException",
    "frame": "org.springframework.samples.petclinic.owner.OwnerController.processFindForm",
    "path": "src/main/java/org/springframework/samples/petclinic/owner/OwnerController.java",
    "line": 100,
    "commit": "f1eaae6",
    "author": "Rod Johnson",
    "pullRequest": 1,
}
DIAGNOSED = ("WhichChange", "FailuresAndTheirChanges", "WhatBrokeFromLogs")

ENV = {
    "AUTH": "u:p",
    "NAMESPACE": "clinic",
    "APP": "petclinic",
    "REPO": "embabel-worlds/petclinic-proof",
    "SERVICE": "petclinic",
    "PROJECT": "https://github.com/embabel-worlds/petclinic-proof@0000000000000000000000000000000000000000",
    "FINGERPRINT": "abc123",
}

REQUIRES = [
    ("code-model", "[0.1.0,1.0.0)"),
    ("dev-vocabulary", "[0.4.0,1.0.0)"),
    ("elastic-logs", "[0.1.3,1.0.0)"),
    ("git", "[0.1.4,1.0.0)"),
    ("github", "[0.9.4,1.0.0)"),
    ("java-project", "[0.1.1,1.0.0)"),
    ("jvm-logs", "[0.1.1,1.0.0)"),
    ("kubernetes", "[0.2.5,1.0.0)"),
    ("polyglot-code", "[0.1.4,1.0.0)"),
]

REALM_OK = "  ok   realm.yml: version 0.1.4, 9 requires entries"


class Stub:
    """A view server on 127.0.0.1 that answers every view as whole and records each request."""

    def __init__(self, rows):
        self.paths, self.auth = [], []
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                stub.paths.append(self.path)
                stub.auth.append(self.headers.get("Authorization"))
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                m = INVOKE.match(self.path)
                if not m:
                    self.send_error(404)
                    return
                data = rows.get(m.group(1), [{"n": 1}])
                body = json.dumps({"status": "SUCCEEDED", "outcome": "OK", "data": data, "warnings": []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                stub.paths.append(self.path)
                self.send_error(404)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class BatteryTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="verify-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for rel in COPIED:
            os.makedirs(os.path.dirname(os.path.join(self.tmp, rel)), exist_ok=True)
            shutil.copyfile(os.path.join(REPO_ROOT, rel), os.path.join(self.tmp, rel))

    # Helpers that change the copy.

    def path(self, rel):
        return os.path.join(self.tmp, rel)

    def realm_lines(self):
        with open(self.path("realm.yml"), encoding="utf-8") as f:
            return f.read().splitlines()

    def write_realm(self, lines):
        with open(self.path("realm.yml"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def replace_realm_line(self, old, new_lines):
        """Swap the one line equal to old for new_lines, failing the test if old is not there once."""
        lines = self.realm_lines()
        self.assertEqual(lines.count(old), 1, old)
        i = lines.index(old)
        self.write_realm(lines[:i] + new_lines + lines[i + 1:])

    def line_starting(self, prefix):
        found = [line for line in self.realm_lines() if line.startswith(prefix)]
        self.assertEqual(len(found), 1, prefix)
        return found[0]

    def without_requires_block(self):
        lines = self.realm_lines()
        start = lines.index("requires:")
        end = start + 1
        while end < len(lines) and (not lines[end].strip() or lines[end][0].isspace()):
            end += 1
        return lines[:start] + lines[end:], start

    # Running the battery.

    def run_battery(self, env=None, unset=(), rows=None):
        """Run the copied battery against a fresh stub and give back (exit code, output lines, stub).

        Every case runs through here, so every case also checks E5: no line says SKIP.
        """
        served = {name: [UNRELATED, DIAGNOSIS] for name in DIAGNOSED}
        served.update(rows or {})
        stub = Stub(served)
        self.addCleanup(stub.stop)
        environment = dict(ENV, PATH=os.environ["PATH"], APPLIANCE=f"http://127.0.0.1:{stub.port}")
        environment.update(env or {})
        for name in unset:
            environment.pop(name, None)
        done = subprocess.run(["python3", self.path("tests/verify.py")], env=environment,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                              timeout=120)
        lines = done.stdout.splitlines()
        self.assertEqual([line for line in lines if "SKIP" in line], [], done.stdout)
        return done.returncode, lines, stub

    def assert_l0_fails(self, expected_line, env=None):
        code, lines, stub = self.run_battery(env=env)
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertIn(expected_line, lines)
        self.assertEqual(lines[-1], "DRIFT FOUND: realm.yml does not declare what the views read")
        self.assertEqual(stub.paths, [])
        return lines

    def assert_passes(self, env=None, unset=()):
        code, lines, stub = self.run_battery(env=env, unset=unset)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertEqual(lines[-1], "ALL CHECKS PASS")
        return lines, stub

    # The cases.

    def test_V1_repo_realm_and_every_variable_set_passes(self):
        lines, stub = self.assert_passes()
        self.assertEqual(len(stub.paths), 10)
        self.assertEqual(set(stub.auth), {"Basic dTpw"})
        self.assertIn(REALM_OK, lines)
        self.assertIn("  ok   every fixture variable is set", lines)
        for name in DIAGNOSED:
            self.assertIn(f"  ok   {name} returns its expected row", lines)

    def test_E1_wrong_version_fails_before_any_view(self):
        self.replace_realm_line("version: 0.1.4", ["version: 0.1.3"])
        self.assert_l0_fails("  FAIL realm.yml: version is 0.1.3, expected 0.1.4")

    def test_E1b_missing_version_fails_before_any_view(self):
        self.replace_realm_line("version: 0.1.4", [])
        self.assert_l0_fails("  FAIL realm.yml: version is missing, expected 0.1.4")

    def test_V3_missing_requires_entry(self):
        self.replace_realm_line(self.line_starting("  kubernetes:"), [])
        self.assert_l0_fails("  FAIL realm.yml: requires has no kubernetes (expected [0.2.5,1.0.0))")

    def test_V4_different_range(self):
        git = self.line_starting("  git:")
        self.replace_realm_line(git, [git.replace('"[0.1.4,1.0.0)"', '"[0.1.5,1.0.0)"')])
        self.assert_l0_fails("  FAIL realm.yml: requires git is [0.1.5,1.0.0), expected [0.1.4,1.0.0)")

    def test_V5_unexpected_requires_entry(self):
        last = self.line_starting("  polyglot-code:")
        self.replace_realm_line(last, [last, '  sonar: "[0.1.0,1.0.0)"'])
        self.assert_l0_fails("  FAIL realm.yml: requires sonar is not one the battery expects")

    def test_V6_no_requires_block(self):
        lines, _ = self.without_requires_block()
        self.write_realm(lines)
        out = self.assert_l0_fails("  FAIL realm.yml: requires has no git (expected [0.1.4,1.0.0))")
        self.assertEqual(len([line for line in out if "requires has no" in line]), 9)

    def test_V7_single_quotes_no_inline_comments_and_comment_lines_pass(self):
        lines, start = self.without_requires_block()
        block = ["requires:  # every realm a view reads"]
        for key, rng in REQUIRES:
            block += [f"  {key}: '{rng}'", "  # a comment line between entries", ""]
        self.write_realm(lines[:start] + block + lines[start:])
        out, _ = self.assert_passes()
        self.assertIn(REALM_OK, out)

    def test_I1_indented_version_in_description_is_ignored(self):
        self.replace_realm_line("description: |", ["description: |", "  version: 9.9.9"])
        out, _ = self.assert_passes()
        self.assertIn(REALM_OK, out)

    def test_V8_duplicate_requires_entry(self):
        git = self.line_starting("  git:")
        self.replace_realm_line(git, [git, '  git: "[0.1.4,1.0.0)"'])
        self.assert_l0_fails("  FAIL realm.yml: requires lists git twice")

    def test_V2_line_not_understood(self):
        last = self.line_starting("  polyglot-code:")
        self.replace_realm_line(last, [last, "  - a list item"])
        self.assert_l0_fails("  FAIL realm.yml: requires line not understood: - a list item")

    def test_E1c_wrong_realm_reports_problems_in_order(self):
        self.replace_realm_line("version: 0.1.4", ["version: '0.1.3'"])
        git = self.line_starting("  git:")
        self.replace_realm_line(git, [git, "  ? odd", git])
        self.replace_realm_line(self.line_starting("  kubernetes:"), ['  sonar: "x"'])
        out = self.assert_l0_fails("  FAIL realm.yml: version is 0.1.3, expected 0.1.4")
        self.assertEqual([line for line in out if line.startswith("  FAIL")], [
            "  FAIL realm.yml: version is 0.1.3, expected 0.1.4",
            "  FAIL realm.yml: requires line not understood: ? odd",
            "  FAIL realm.yml: requires lists git twice",
            "  FAIL realm.yml: requires has no kubernetes (expected [0.2.5,1.0.0))",
            "  FAIL realm.yml: requires sonar is not one the battery expects",
        ])

    def test_E1d_wrong_realm_with_every_variable_set_calls_no_view(self):
        git = self.line_starting("  git:")
        self.replace_realm_line(git, [git.replace("0.1.4", "0.1.5")])
        # The full environment is set; the realm check alone must stop the run.
        code, lines, stub = self.run_battery()
        self.assertEqual(code, 1)
        self.assertNotIn("== L1: every view answers by name ==", lines)
        self.assertEqual(stub.paths, [])

    def test_E2_unset_variable_fails_naming_it_before_any_view(self):
        code, lines, stub = self.run_battery(unset=["NAMESPACE"])
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertIn("  FAIL NAMESPACE is not set (needed by WhatBrokeInProduction, RunningVersions)", lines)
        self.assertEqual(lines[-1], "DRIFT FOUND: 1 fixture problem(s)")
        self.assertEqual(stub.paths, [])

    def test_E2b_empty_variable_counts_as_unset(self):
        code, lines, stub = self.run_battery(env={"NAMESPACE": ""})
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertIn("  FAIL NAMESPACE is not set (needed by WhatBrokeInProduction, RunningVersions)", lines)
        self.assertEqual(stub.paths, [])

    def test_V9_unset_auth(self):
        code, lines, stub = self.run_battery(unset=["AUTH", "EMBABEL_AUTH"])
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertIn("  FAIL AUTH is not set (needed by every view)", lines)
        self.assertEqual(stub.paths, [])

    def test_V10_embabel_auth_stands_in_for_auth(self):
        _, stub = self.assert_passes(env={"EMBABEL_AUTH": "u:p"}, unset=["AUTH"])
        self.assertEqual(set(stub.auth), {"Basic dTpw"})

    def test_E3_missing_expected_rows_file(self):
        os.remove(self.path("tests/fixtures/expected-rows.json"))
        code, lines, stub = self.run_battery()
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertIn("  FAIL tests/fixtures/expected-rows.json: missing", lines)
        self.assertEqual(stub.paths, [])

    def test_E3b_expected_rows_without_one_view(self):
        rel = "tests/fixtures/expected-rows.json"
        with open(self.path(rel), encoding="utf-8") as f:
            data = json.load(f)
        del data["rows"]["WhatBrokeFromLogs"]
        with open(self.path(rel), "w", encoding="utf-8") as f:
            json.dump(data, f)
        code, lines, stub = self.run_battery()
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertIn("  FAIL tests/fixtures/expected-rows.json: no expected row for WhatBrokeFromLogs", lines)
        self.assertEqual(stub.paths, [])

    def test_E3c_expected_rows_not_json(self):
        with open(self.path("tests/fixtures/expected-rows.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        code, lines, stub = self.run_battery()
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertIn("  FAIL tests/fixtures/expected-rows.json: not valid JSON", lines)
        self.assertEqual(stub.paths, [])

    def test_E4_no_matching_row_fails(self):
        code, lines, _ = self.run_battery(rows={"WhichChange": [UNRELATED]})
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertTrue(any(line.startswith("  FAIL WhichChange: no row matches ") for line in lines), lines)
        self.assertIn("  ok   FailuresAndTheirChanges returns its expected row", lines)
        self.assertEqual(lines[-1], "DRIFT FOUND: 1 view(s) failed")

    def test_E4b_empty_data_fails(self):
        code, lines, _ = self.run_battery(rows={"WhatBrokeFromLogs": []})
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertTrue(any(line.startswith("  FAIL WhatBrokeFromLogs: no row matches ") for line in lines), lines)

    def test_E4c_string_value_does_not_match_number(self):
        code, lines, _ = self.run_battery(rows={"FailuresAndTheirChanges": [dict(DIAGNOSIS, line="100")]})
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertTrue(any(line.startswith("  FAIL FailuresAndTheirChanges: no row matches ") for line in lines), lines)

    def test_E4d_row_missing_one_key_fails(self):
        partial = {k: v for k, v in DIAGNOSIS.items() if k != "pullRequest"}
        code, lines, _ = self.run_battery(rows={"WhichChange": [partial]})
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertTrue(any(line.startswith("  FAIL WhichChange: no row matches ") for line in lines), lines)

    def test_E4e_boolean_does_not_match_number(self):
        # Python counts True as 1, so an equal-only check would take this row.
        code, lines, _ = self.run_battery(rows={"WhichChange": [dict(DIAGNOSIS, pullRequest=True)]})
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertTrue(any(line.startswith("  FAIL WhichChange: no row matches ") for line in lines), lines)

    def test_E4f_float_does_not_match_integer(self):
        code, lines, _ = self.run_battery(rows={"FailuresAndTheirChanges": [dict(DIAGNOSIS, line=100.0)]})
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertTrue(any(line.startswith("  FAIL FailuresAndTheirChanges: no row matches ") for line in lines), lines)

    def test_E5_every_variable_unset_names_each_in_order_and_never_skips(self):
        code, lines, stub = self.run_battery(unset=list(ENV))
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertEqual([line.split(" is not set")[0] for line in lines if line.startswith("  FAIL")], [
            "  FAIL AUTH", "  FAIL NAMESPACE", "  FAIL APP", "  FAIL REPO", "  FAIL SERVICE",
            "  FAIL PROJECT", "  FAIL FINGERPRINT",
        ])
        self.assertIn("  FAIL REPO is not set (needed by WhatBrokeInProduction, RunningVersions, "
                      "WhatBrokeFromLogs, StartupFailureFromLogs, PoolExhaustionCause)", lines)
        self.assertEqual(lines[-1], "DRIFT FOUND: 7 fixture problem(s)")
        self.assertEqual(stub.paths, [])

    # R1 to R8: realm.yml text a YAML loader reads differently from L0, and blank variables.

    def test_R1_unquoted_range_is_not_understood(self):
        self.replace_realm_line(self.line_starting("  git:"), ["  git: [0.1.4,1.0.0)"])
        self.assert_l0_fails("  FAIL realm.yml: requires line not understood: git: [0.1.4,1.0.0)")

    def test_R2_tab_indented_entry_is_not_understood(self):
        git = self.line_starting("  git:")
        self.replace_realm_line(git, ["\t" + git[2:]])
        out = self.assert_l0_fails("  FAIL realm.yml: requires has no git (expected [0.1.4,1.0.0))")
        self.assertTrue(any(line.startswith("  FAIL realm.yml: requires line not understood: ") for line in out), out)

    def test_R3_entry_indented_deeper_than_the_others_is_not_understood(self):
        self.replace_realm_line(self.line_starting("  git:"), ['    git: "[0.1.4,1.0.0)"'])
        self.assert_l0_fails('  FAIL realm.yml: requires line not understood: git: "[0.1.4,1.0.0)"')

    def test_R4_second_version_line_fails(self):
        self.write_realm(self.realm_lines() + ["version: 0.1.4"])
        self.assert_l0_fails("  FAIL realm.yml: version appears more than once")

    def test_R5_second_requires_block_fails(self):
        self.write_realm(self.realm_lines() + ["requires:", '  git: "[0.1.4,1.0.0)"'])
        self.assert_l0_fails("  FAIL realm.yml: requires appears more than once")

    def test_R6_version_with_trailing_comment_passes(self):
        self.replace_realm_line("version: 0.1.4", ["version: 0.1.4  # bump"])
        out, _ = self.assert_passes()
        self.assertIn(REALM_OK, out)

    def test_R7_column_0_comment_inside_requires_passes(self):
        first = self.line_starting("  code-model:")
        self.replace_realm_line(first, [first, "# a note"])
        out, _ = self.assert_passes()
        self.assertIn(REALM_OK, out)

    def test_R8_variable_of_only_spaces_counts_as_unset(self):
        code, lines, stub = self.run_battery(env={"NAMESPACE": "   "})
        self.assertEqual(code, 1, "\n".join(lines))
        self.assertIn("  FAIL NAMESPACE is not set (needed by WhatBrokeInProduction, RunningVersions)", lines)
        self.assertEqual(stub.paths, [])

    # R9 to R12: a requires key repeated with a value on its line, and keys with no space after the colon.

    def test_R9_second_requires_key_with_null_value_fails(self):
        # A YAML loader keeps the last requires, so the install would declare none.
        self.write_realm(self.realm_lines() + ["requires: ~"])
        self.assert_l0_fails("  FAIL realm.yml: requires appears more than once")

    def test_R10_second_requires_key_with_empty_map_fails(self):
        self.write_realm(self.realm_lines() + ["requires: {}"])
        self.assert_l0_fails("  FAIL realm.yml: requires appears more than once")

    def test_R11_version_with_no_space_after_the_colon_fails(self):
        self.replace_realm_line("version: 0.1.4", ["version:0.1.4"])
        self.assert_l0_fails("  FAIL realm.yml: version is missing, expected 0.1.4")

    def test_R12_requires_entry_with_no_space_after_the_colon_is_not_understood(self):
        self.replace_realm_line(self.line_starting("  git:"), ['  git:"[0.1.4,1.0.0)"'])
        self.assert_l0_fails('  FAIL realm.yml: requires line not understood: git:"[0.1.4,1.0.0)"')


if __name__ == "__main__":
    unittest.main(verbosity=2)
