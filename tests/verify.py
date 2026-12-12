"""realm-which-change battery (see tests/verify.sh for the environment).

First, L0 checks that realm.yml declares version 0.1.4 and the nine realms its views read under
requires. Next it checks that every fixture variable the views need is set and that
tests/fixtures/expected-rows.json is in place. Either check stops the run with exit 1 before any
view is called. Last, L1 calls every view by name, and three of them, WhichChange,
FailuresAndTheirChanges and WhatBrokeFromLogs, must also return their expected diagnosis row
from that file.

L0 compares realm.yml with the copy of the version and requires map kept in this file as VERSION
and REQUIRES, so when a view starts reading a new realm's labels, both need updating.
"""
import base64, json, os, re, sys, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APPLIANCE = os.environ.get("APPLIANCE", "http://127.0.0.1:11043").rstrip("/")


def env(name):
    """The variable with surrounding whitespace removed, or None when that leaves nothing."""
    value = os.environ.get(name, "").strip()
    return value or None


failures = 0

# What realm.yml must declare. These must match realm.yml, so change the two together.
VERSION = "0.1.4"
REQUIRES = {
    "code-model": "[0.1.0,1.0.0)",
    "dev-vocabulary": "[0.4.0,1.0.0)",
    "elastic-logs": "[0.1.3,1.0.0)",
    "git": "[0.1.4,1.0.0)",
    "github": "[0.9.4,1.0.0)",
    "java-project": "[0.1.1,1.0.0)",
    "jvm-logs": "[0.1.1,1.0.0)",
    "kubernetes": "[0.2.5,1.0.0)",
    "polyglot-code": "[0.1.4,1.0.0)",
}

# Every view the battery calls, in the order it calls them: the name, the arguments, and the
# environment variables those arguments come from.
VIEWS = [
    ("WatchedServices", {}, []),
    ("WhatBrokeInProduction", {"namespace": env("NAMESPACE"), "app": env("APP"), "repo": env("REPO")}, ["NAMESPACE", "APP", "REPO"]),
    ("RunningVersions", {"namespace": env("NAMESPACE"), "app": env("APP"), "repo": env("REPO")}, ["NAMESPACE", "APP", "REPO"]),
]
for v in ("WhatBrokeFromLogs", "StartupFailureFromLogs", "PoolExhaustionCause"):
    VIEWS.append((v, {"service": env("SERVICE"), "repo": env("REPO")}, ["SERVICE", "REPO"]))
for v in ("ConnectionHeldAcrossRemoteCall", "StartupFailureCause", "FailuresAndTheirChanges"):
    VIEWS.append((v, {"project": env("PROJECT")}, ["PROJECT"]))
VIEWS.append(("WhichChange", {"fingerprint": env("FINGERPRINT"), "project": env("PROJECT")}, ["FINGERPRINT", "PROJECT"]))

# The variables the views read, in the order the battery reports them. AUTH comes first and is
# checked on its own, since every view needs it and EMBABEL_AUTH can stand in for it.
VARIABLES = ["NAMESPACE", "APP", "REPO", "SERVICE", "PROJECT", "FINGERPRINT"]
# The views that must return a known diagnosis row, read from tests/fixtures/expected-rows.json.
DIAGNOSED = ("WhichChange", "FailuresAndTheirChanges", "WhatBrokeFromLogs")
EXPECTED_ROWS = os.path.join(HERE, "fixtures", "expected-rows.json")
REALM_YML = os.path.join(HERE, "..", "realm.yml")

# Python here has no YAML module, so realm.yml is read line by line. Only column-0 lines can be
# the version or start the requires block, so text indented inside the description never counts.
# The reading is strict on purpose: anything a YAML loader might read differently, such as a
# second version line, an unquoted range or an entry out of line with the others, fails L0.
# YAML also needs a space or tab after a key's colon, so a line without one is not read either.
VERSION_LINE = re.compile(r"^version:[ \t]+(\S+)\s*(#.*)?$")
VERSION_KEY = re.compile(r"^version:")
REQUIRES_KEY = re.compile(r"^requires:")
REQUIRES_START = re.compile(r"^requires:\s*(#.*)?$")
REQUIRES_ENTRY = re.compile(r"""^\s+([A-Za-z0-9][A-Za-z0-9-]*):[ \t]+(["'])([^"'#]*?)\2\s*(#.*)?$""")


def view(name, args):
    req = urllib.request.Request(f"{APPLIANCE}/api/v1/views/{name}/invoke", json.dumps({"args": args}).encode(), HDR)
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read().decode()[:300]}"}

# Whether an answer is the whole truth is the engine's to say, beside the rows: short() from the
# battery library (tests/lib, pinned from embabel-worlds/realm-spec) is None when it is, else the
# line to print in place of the figure, `REFUSED: <why>` or `PARTIAL <figure>: <the engine's reason>`.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from short import short  # noqa: E402


def unquote(text):
    """The text with one pair of matching single or double quotes around it removed."""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def read_realm(lines):
    """Pull the version and the requires entries out of realm.yml's lines.

    Gives back the version (None when no column-0 version line exists), the requires entries as
    (key, range) pairs in file order, the lines inside the block that are not entries, and the
    keys, version or requires, that appear more than once in column 0.
    """
    version = None
    for line in lines:
        m = VERSION_LINE.match(line)
        if m:
            version = unquote(m.group(1))
            break
    # A YAML loader keeps the last of two equal keys and this reader takes the first, so a
    # repeated key fails L0. A second requires counts even with a value on its line, such as
    # `requires: ~`, since the loader would keep that one and the install would require nothing.
    repeated = []
    if sum(1 for line in lines if VERSION_KEY.match(line)) > 1:
        repeated.append("version")
    if sum(1 for line in lines if REQUIRES_KEY.match(line)) > 1:
        repeated.append("requires")
    entries, not_understood = [], []
    inside = False
    indent = None
    for line in lines:
        if not inside:
            inside = bool(REQUIRES_START.match(line))
            continue
        stripped = line.strip()
        # Blank lines and comment lines, even ones starting in column 0, do not end the block.
        if not stripped or stripped.startswith("#"):
            continue
        # Otherwise the block ends at the first line that has text in column 0.
        if not line[0].isspace():
            break
        # Every entry is indented with spaces only, by as many as the first one. YAML rejects
        # a tab there and an entry deeper than the others, so they are not understood.
        lead = line[:len(line) - len(line.lstrip())]
        if indent is None and "\t" not in lead:
            indent = lead
        m = REQUIRES_ENTRY.match(line)
        if m and lead == indent:
            entries.append((m.group(1), m.group(3)))
        else:
            not_understood.append(stripped)
    return version, entries, not_understood, repeated


def check_realm():
    """L0: exit 1 unless realm.yml declares VERSION and exactly the REQUIRES entries."""
    print(f"== L0: realm.yml declares version {VERSION} and the realms its views read ==")
    try:
        with open(REALM_YML, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError as e:
        print(f"  FAIL realm.yml: cannot be read ({e.strerror})")
        print("DRIFT FOUND: realm.yml does not declare what the views read")
        sys.exit(1)
    version, entries, not_understood, repeated = read_realm(lines)
    problems = []
    if version != VERSION:
        problems.append(f"version is {'missing' if version is None else version}, expected {VERSION}")
    problems += [f"{key} appears more than once" for key in repeated]
    problems += [f"requires line not understood: {line}" for line in not_understood]
    found, twice = {}, []
    for key, rng in entries:
        if key not in found:
            found[key] = rng
        elif key not in twice:
            twice.append(key)
    problems += [f"requires lists {key} twice" for key in twice]
    for key in sorted(REQUIRES):
        if key not in found:
            problems.append(f"requires has no {key} (expected {REQUIRES[key]})")
        elif found[key] != REQUIRES[key]:
            problems.append(f"requires {key} is {found[key]}, expected {REQUIRES[key]}")
    problems += [f"requires {key} is not one the battery expects" for key in sorted(set(found) - set(REQUIRES))]
    if problems:
        for problem in problems:
            print(f"  FAIL realm.yml: {problem}")
        print("DRIFT FOUND: realm.yml does not declare what the views read")
        sys.exit(1)
    print(f"  ok   realm.yml: version {VERSION}, {len(REQUIRES)} requires entries")


def load_expected_rows():
    """The expected row for each diagnosed view, and the problems found reading the file."""
    try:
        with open(EXPECTED_ROWS, encoding="utf-8") as f:
            loaded = json.load(f)
    except FileNotFoundError:
        return {}, ["missing"]
    except OSError as e:
        return {}, [f"cannot be read ({e.strerror})"]
    except ValueError:
        return {}, ["not valid JSON"]
    rows = loaded.get("rows") if isinstance(loaded, dict) else None
    if not isinstance(rows, dict):
        return {}, ["no rows object"]
    # An empty expected row would match any row at all, so it counts as no row.
    problems = [f"no expected row for {name}" for name in DIAGNOSED
                if not isinstance(rows.get(name), dict) or not rows.get(name)]
    return {name: rows[name] for name in DIAGNOSED if not problems}, problems


def check_fixtures():
    """Exit 1, before any view is called, when a variable is unset or the expected rows are missing."""
    print("== Fixtures: every variable the views need is set ==")
    problems = 0
    auth = env("AUTH") or env("EMBABEL_AUTH")
    if not auth:
        problems += 1
        print("  FAIL AUTH is not set (needed by every view)")
    for var in VARIABLES:
        if not env(var):
            problems += 1
            needed_by = ", ".join(name for name, _, needs in VIEWS if var in needs)
            print(f"  FAIL {var} is not set (needed by {needed_by})")
    expected, reasons = load_expected_rows()
    for reason in reasons:
        problems += 1
        print(f"  FAIL tests/fixtures/expected-rows.json: {reason}")
    if problems:
        print(f"DRIFT FOUND: {problems} fixture problem(s)")
        sys.exit(1)
    print("  ok   every fixture variable is set")
    return auth, expected


def has_row(data, expected):
    """Whether some row holds every key of the expected row with the same value of the same type.

    The type has to match because Python counts True as equal to 1 and 100.0 as equal to 100, and
    an answer that sends those has not returned the expected row.
    """
    return any(isinstance(row, dict)
               and all(key in row and type(row[key]) is type(value) and row[key] == value
                       for key, value in expected.items())
               for row in data)


def answers(name, args, expected):
    global failures
    body = view(name, args)
    why = "error" not in body and short(body, len(body.get("data") or []))
    if why:
        failures += 1
        print(f"  FAIL {name}: {why}")
    elif isinstance(body.get("data"), list):
        print(f"  ok   {name} answers by name: {len(body['data'])} rows")
        if expected is None:
            return
        if has_row(body["data"], expected):
            print(f"  ok   {name} returns its expected row")
        else:
            failures += 1
            print(f"  FAIL {name}: no row matches {json.dumps(expected, sort_keys=True)}")
    else:
        failures += 1
        print(f"  FAIL {name}: {json.dumps(body)[:400]}")


check_realm()
AUTH, EXPECTED = check_fixtures()
HDR = {"Authorization": "Basic " + base64.b64encode(AUTH.encode()).decode(), "Content-Type": "application/json"}

print("== L1: every view answers by name ==")
for name, args, _ in VIEWS:
    answers(name, args, EXPECTED.get(name))

if failures:
    print(f"DRIFT FOUND: {failures} view(s) failed")
    sys.exit(1)
print("ALL CHECKS PASS")
