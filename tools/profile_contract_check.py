#!/usr/bin/env python3
"""Validate the canonical LML profile and interchange contract fixtures.

This is the executable counterpart of LutaML Profile 1
(sources/lml-profiles.adoc). It uses only the Python standard library and
checks the worked-example corpus under tools/fixtures/profiles/ against the
profile contract:

  * the reserved namespace table (primmel and selm) is present in the
    specification and matches every profile fixture;
  * every profile fixture declares a ``<prefix>::Profile`` manifest with the
    required fields, valid value shapes, sorted constructs, and constructs
    that resolve to classes declared in the profile model package;
  * every document fixture declares sorted ``require "<name>/<version>"``
    lines and namespace declarations that agree with the manifest, and every
    qualified instance type resolves to a profile construct class;
  * every ``ref:`` reference resolves to an instance of its collection;
  * the unknown-profile fixture names a profile that no fixture defines and
    carries the expected ensure-preserved/execution-refused diagnostic;
  * the fixture corpus uses only core LML keywords (grammar invariance);
  * the fixture corpus satisfies the canonical-form invariants stated in
    LutaML Profile 1 (prologue, ordering, layout, field order);
  * the specification states the grammar-unchanged rule, the four conformance
    classes, and the diagnostic codes.

This checker is a fixture and contract-invariant check in this repository. It
does not execute a full LML parser or serializer; cross-runtime load/dump/load
fixed-point evidence is tracked in lutaml/lutaml#2111 and
lutaml/lutaml-rs#205.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = ROOT / "sources/lml-profiles.adoc"
FIXTURES = ROOT / "tools/fixtures/profiles"

# Reserved namespaces fixed by LutaML Profile 1.
RESERVED = {
    "primmel": {"prefix": "primmel", "uri": "urn:primmel:vocab:"},
    "selm": {"prefix": "selm", "uri": "https://www.selagraph.org/ns/selm#"},
}

# Core LML keywords (RS 3001, RS 3010) only. A declaration line in the fixture
# corpus must start with one of these tokens; profiles add no new keyword.
CORE_KEYWORDS = {
    "lml", "require", "include", "namespace", "uri", "prefix", "models",
    "package", "class", "enum", "data_type", "primitive", "attribute",
    "definition", "mapping", "map", "map_element", "map_attribute",
    "map_content", "map_key", "map_value", "element", "mixed_content",
    "string_format", "artifact", "root", "value", "values", "cardinality",
    "default", "pattern", "derive", "isa", "instance", "instances",
    "association", "owner", "member", "owner_type", "member_type", "view",
    "import", "show", "hide", "grammar", "template", "from_table",
    "member_fields", "abstract", "visibility",
}

DIAGNOSTIC_CODES = {
    "LML-PROF-UNKNOWN-PROFILE",
    "LML-PROF-UNKNOWN-EVALUATOR",
    "LML-PROF-CONFLICT",
    "LML-PROF-MANIFEST-INVALID",
    "LML-PROF-CONSTRUCT-UNKNOWN",
}

CONFORMANCE_CLASSES = (
    "Core LML conformance",
    "Own-profile round-trip",
    "Foreign-profile preserve-and-round-trip",
    "Executable-semantics capability declaration",
)

NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)+$")
EVALUATOR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
REQUIRE_RE = re.compile(r"^require\s+\"([a-z][a-z0-9-]*)/([0-9]+(?:\.[0-9]+)+)\"$")
INSTANCE_RE = re.compile(
    r'^(\s*)instance\s+"([^"]+)"\s+([A-Za-z0-9_]+)::([A-Za-z0-9_]+)\s*\{'
)
REF_RE = re.compile(r"ref:\(([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)\)")


def strip_quoted(line: str) -> str:
    """Remove quoted strings so brace counting sees structural braces only."""
    return re.sub(r'"(?:[^"\\]|\\.)*"', '""', line)


def block_end(lines, start: int) -> int:
    depth = 0
    for i in range(start, len(lines)):
        stripped = strip_quoted(lines[i])
        depth += stripped.count("{") - stripped.count("}")
        if depth == 0 and i >= start:
            return i
    raise ValueError(f"unbalanced block starting at line {start + 1}")


def block_content(lines, start: int, end: int):
    return lines[start + 1:end]


def parse_namespaces(text: str):
    pattern = re.compile(
        r"namespace\s+([A-Za-z0-9_]+)\s*\{\s*"
        r'uri\s+"([^"]*)"\s+'
        r'prefix\s+"([^"]*)"\s*'
        r"\}",
        re.M,
    )
    return [
        {"name": m.group(1), "uri": m.group(2), "prefix": m.group(3)}
        for m in pattern.finditer(text)
    ]


def parse_model_classes(text: str):
    """Return {class_name: {"attributes": [...]}} for a models block."""
    lines = text.splitlines()
    classes = {}
    for i, line in enumerate(lines):
        m = re.match(r"^models\s+([A-Za-z0-9_]+)\s*\{", line)
        if not m:
            continue
        end = block_end(lines, i)
        inner = block_content(lines, i, end)
        j = 0
        while j < len(inner):
            cm = re.match(r"^\s{2}class\s+([A-Za-z0-9_]+)\s*\{", inner[j])
            if cm:
                cend = block_end(inner, j)
                attrs = []
                for cline in inner[j + 1:cend]:
                    am = re.match(r"^\s+attribute\s+([A-Za-z0-9_]+)\s*,", cline)
                    if am:
                        attrs.append(am.group(1))
                classes[cm.group(1)] = {"attributes": attrs}
                j = cend + 1
            else:
                j += 1
    return classes


def parse_manifest(text: str, prefix: str):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = INSTANCE_RE.match(line)
        if not m or m.group(3) != prefix or m.group(4) != "Profile":
            continue
        end = block_end(lines, i)
        fields = []
        for bline in lines[i + 1:end]:
            am = re.match(r"^\s+([A-Za-z0-9_]+)\s*=\s*(.+?)\s*$", bline)
            if not am:
                continue
            key, raw = am.group(1), am.group(2)
            if raw.startswith("[") and raw.endswith("]"):
                items = [
                    part.strip().strip('"')
                    for part in raw[1:-1].split(",")
                    if part.strip()
                ]
                value = items
            else:
                value = raw.strip('"')
            fields.append((key, value))
        return {
            "instance_name": m.group(2),
            "fields": fields,
            "field_map": dict(fields),
        }
    return None


def parse_instances(text: str):
    """Return list of (collection, instance_name, prefix, class_name)."""
    lines = text.splitlines()
    found = []
    for i, line in enumerate(lines):
        cm = re.match(r'^instances\s+"([^"]+)"\s*\{', line)
        if not cm:
            continue
        collection = cm.group(1)
        end = block_end(lines, i)
        j = i + 1
        while j < end:
            im = INSTANCE_RE.match(lines[j])
            if im:
                iend = block_end(lines, j)
                found.append((collection, im.group(2), im.group(3), im.group(4)))
                j = iend + 1
            else:
                j += 1
    return found


def check_layout(text: str, label: str, errors):
    lines = text.splitlines()
    if text.endswith("\n\n"):
        errors.append(f"{label}: more than one trailing newline")
    if not text.endswith("\n"):
        errors.append(f"{label}: missing trailing newline")
    for n, line in enumerate(lines, 1):
        if "\t" in line:
            errors.append(f"{label}:{n}: tab character")
        if line != line.rstrip():
            errors.append(f"{label}:{n}: trailing whitespace")
        indent = len(line) - len(line.lstrip(" "))
        if indent % 2:
            errors.append(f"{label}:{n}: indentation is not a multiple of two")
    if not lines or lines[0] != 'lml "1.0"':
        errors.append(f'{label}: first line must be the prologue lml "1.0"')


def check_requires(text: str, label: str, errors):
    lines = text.splitlines()
    requires = []
    n = 1
    while n < len(lines) and lines[n].startswith("require "):
        m = REQUIRE_RE.match(lines[n])
        if not m:
            errors.append(f"{label}:{n + 1}: malformed require line")
        else:
            requires.append((m.group(1), m.group(2)))
        n += 1
    if requires != sorted(requires):
        errors.append(f"{label}: require lines are not sorted ascending")
    if len(requires) != len(set(requires)):
        errors.append(f"{label}: duplicate require lines")
    for later in lines[n:]:
        if later.startswith("require "):
            errors.append(f"{label}: require line is not in the top require block")
            break
    return requires


def check_keywords(text: str, label: str, errors):
    for n, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("}", "]", "//", "*")):
            continue
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*=", stripped):
            continue
        token = re.split(r"[\s\"(]", stripped, maxsplit=1)[0]
        if token not in CORE_KEYWORDS:
            errors.append(f"{label}:{n}: non-core keyword {token!r}")


def load_known_profiles(errors):
    profiles = {}
    for directory, reserved in RESERVED.items():
        path = FIXTURES / directory / "profile.lml"
        if not path.is_file():
            errors.append(f"missing profile fixture {path}")
            continue
        text = path.read_text()
        label = str(path.relative_to(ROOT))
        check_layout(text, label, errors)
        requires = check_requires(text, label, errors)
        check_keywords(text, label, errors)
        if requires:
            errors.append(f"{label}: profile model file must not require profiles")
        namespaces = parse_namespaces(text)
        if len(namespaces) != 1:
            errors.append(f"{label}: expected exactly one namespace declaration")
        else:
            ns = namespaces[0]
            if ns["prefix"] != reserved["prefix"] or ns["uri"] != reserved["uri"]:
                errors.append(f"{label}: namespace does not match the reserved table")
        if f"models {directory} {{" not in text:
            errors.append(f"{label}: missing profile model package models {directory}")
        classes = parse_model_classes(text)
        if "Profile" not in classes:
            errors.append(f"{label}: profile model package lacks class Profile")
        else:
            required = {"name", "version", "namespace", "uri", "evaluator", "constructs"}
            missing = required - set(classes["Profile"]["attributes"])
            if missing:
                errors.append(f"{label}: Profile class lacks attributes {sorted(missing)}")
        manifest = parse_manifest(text, directory)
        if manifest is None:
            errors.append(f"{label}: missing {directory}::Profile manifest instance")
            continue
        keys = [key for key, _ in manifest["fields"]]
        expected_order = ["name", "version", "namespace", "uri", "evaluator", "constructs"]
        filtered = [key for key in expected_order if key in keys]
        if keys != filtered:
            errors.append(f"{label}: manifest fields are out of canonical order: {keys}")
        fields = manifest["field_map"]
        for key in ("name", "version", "namespace", "uri", "constructs"):
            if key not in fields:
                errors.append(f"{label}: manifest missing required field {key}")
        name = fields.get("name")
        version = fields.get("version")
        if name and not NAME_RE.match(name):
            errors.append(f"{label}: invalid profile name {name!r}")
        if version and not VERSION_RE.match(version):
            errors.append(f"{label}: invalid profile version {version!r}")
        if fields.get("namespace") != reserved["prefix"]:
            errors.append(f"{label}: manifest namespace does not match the reserved prefix")
        if fields.get("uri") != reserved["uri"]:
            errors.append(f"{label}: manifest uri does not match the reserved uri")
        evaluator = fields.get("evaluator")
        if evaluator is not None and not EVALUATOR_RE.match(evaluator):
            errors.append(f"{label}: invalid evaluator {evaluator!r}")
        constructs = fields.get("constructs")
        if not isinstance(constructs, list) or not constructs:
            errors.append(f"{label}: constructs must be a non-empty list")
            constructs = []
        if constructs != sorted(constructs):
            errors.append(f"{label}: constructs are not sorted ascending")
        if len(constructs) != len(set(constructs)):
            errors.append(f"{label}: duplicate constructs")
        for construct in constructs:
            cm = re.match(r"^([a-z][a-z0-9-]*)::([A-Za-z0-9_]+)$", construct)
            if not cm or cm.group(1) != directory:
                errors.append(f"{label}: construct {construct!r} is not {directory}::<Class>")
                continue
            if cm.group(2) not in classes:
                errors.append(f"{label}: construct {construct} does not resolve to a class")
        if "name" in fields and manifest["instance_name"] != fields["name"]:
            errors.append(f"{label}: manifest instance name must equal the profile name")
        profiles[name] = {
            "directory": directory,
            "prefix": directory,
            "version": version,
            "uri": reserved["uri"],
            "classes": classes,
            "constructs": constructs,
            "evaluator": evaluator,
            "label": label,
        }
    return profiles


def check_document(path: pathlib.Path, profiles, errors):
    text = path.read_text()
    label = str(path.relative_to(ROOT))
    check_layout(text, label, errors)
    requires = check_requires(text, label, errors)
    check_keywords(text, label, errors)
    namespaces = parse_namespaces(text)
    ns_by_prefix = {}
    for ns in namespaces:
        if ns["prefix"] in ns_by_prefix:
            errors.append(f"{label}: duplicate namespace prefix {ns['prefix']!r}")
        ns_by_prefix[ns["prefix"]] = ns
        if ns["prefix"] in {p["prefix"] for p in RESERVED.values()}:
            expected_uri = next(
                p["uri"] for p in RESERVED.values() if p["prefix"] == ns["prefix"]
            )
            if ns["uri"] != expected_uri:
                errors.append(f"{label}: reserved prefix bound to a different uri")
        if ns["name"] != ns["prefix"].capitalize() + "Namespace":
            errors.append(f"{label}: namespace block name is not canonical")

    known = {}
    for name, version in requires:
        if name not in profiles:
            continue
        profile = profiles[name]
        if profile["version"] != version:
            errors.append(f"{label}: require {name}/{version} does not match manifest version")
        known[name] = profile
        if profile["prefix"] not in ns_by_prefix:
            errors.append(f"{label}: missing namespace declaration for {profile['prefix']}")
        elif ns_by_prefix[profile["prefix"]]["uri"] != profile["uri"]:
            errors.append(f"{label}: namespace uri does not match manifest for {name}")

    for collection, inst_name, prefix, cls in parse_instances(text):
        profile = next((p for p in profiles.values() if p["prefix"] == prefix), None)
        if profile is None:
            continue  # unknown profile fixture; preservation only
        if cls not in profile["classes"]:
            errors.append(f"{label}: instance {inst_name} type {prefix}::{cls} is unknown")
        elif f"{prefix}::{cls}" not in profile["constructs"]:
            errors.append(
                f"{label}: instance {inst_name} uses {prefix}::{cls} not listed in constructs"
            )

    declared = {inst_name for _, inst_name, _, _ in parse_instances(text)}
    collections = set(re.findall(r'^instances\s+"([^"]+)"', text, re.M))
    for coll, member in REF_RE.findall(text):
        if coll not in collections:
            errors.append(f"{label}: reference to unknown collection {coll}")
        if member not in declared:
            errors.append(f"{label}: reference to unknown instance {member}")
    return requires, ns_by_prefix, declared


def main() -> int:
    errors = []
    spec_text = SPEC.read_text() if SPEC.is_file() else ""
    if not spec_text:
        errors.append(f"missing specification source {SPEC}")
    else:
        for reserved in RESERVED.values():
            if reserved["uri"] not in spec_text or "`%s`" % reserved["prefix"] not in spec_text:
                errors.append(
                    f"specification does not record reserved namespace {reserved['prefix']}"
                )
        for phrase in CONFORMANCE_CLASSES:
            if phrase not in spec_text:
                errors.append(f"specification lacks conformance class {phrase!r}")
        for code in sorted(DIAGNOSTIC_CODES):
            if code not in spec_text:
                errors.append(f"specification lacks diagnostic code {code}")
        if "adds no keyword, token, or production" not in spec_text:
            errors.append("specification lacks the grammar-unchanged statement")

    profiles = load_known_profiles(errors)

    for directory in ("primmel", "selm", "mixed"):
        path = FIXTURES / directory / "document.lml"
        if not path.is_file():
            errors.append(f"missing document fixture {path}")
            continue
        requires, ns_by_prefix, _ = check_document(path, profiles, errors)
        if directory in ("primmel", "selm"):
            expected_name = next(
                name for name, prof in profiles.items() if prof["directory"] == directory
            )
            if len(requires) != 1 or requires[0][0] != expected_name:
                errors.append(f"{path}: expected one require for {expected_name}")
        else:
            names = [name for name, _ in requires]
            if names != ["primmel", "selagraph"]:
                errors.append(f"{path}: expected requires for primmel and selagraph")

    unknown_path = FIXTURES / "unknown" / "document.lml"
    diag_path = FIXTURES / "unknown" / "expected-diagnostic.json"
    if unknown_path.is_file() and diag_path.is_file():
        requires, ns_by_prefix, _ = check_document(unknown_path, profiles, errors)
        if len(requires) != 1:
            errors.append(f"{unknown_path}: expected one require for the unknown profile")
        else:
            name, version = requires[0]
            if name in profiles:
                errors.append(f"{unknown_path}: unknown profile fixture names a known profile")
            diag = json.loads(diag_path.read_text())
            for field in (
                "code", "severity", "operation", "profile", "version",
                "namespace", "uri", "message",
            ):
                if field not in diag:
                    errors.append(f"expected-diagnostic.json: missing field {field}")
            if diag.get("code") not in DIAGNOSTIC_CODES:
                errors.append("expected-diagnostic.json: unknown diagnostic code")
            if diag.get("severity") != "error" or diag.get("operation") != "execute":
                errors.append("expected-diagnostic.json: must be an execution refusal")
            if diag.get("profile") != name or diag.get("version") != version:
                errors.append("expected-diagnostic.json: profile/version do not match require")
            if diag.get("namespace") not in ns_by_prefix:
                errors.append("expected-diagnostic.json: namespace is not declared")
            elif diag.get("uri") != ns_by_prefix[diag["namespace"]]["uri"]:
                errors.append("expected-diagnostic.json: uri does not match the namespace")
    else:
        errors.append("missing unknown-profile fixtures")

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print(f"FAIL: {len(errors)} error(s)")
        return 1

    print(
        "OK: "
        f"{len(profiles)} profile models, "
        "4 document fixtures, "
        f"{len(DIAGNOSTIC_CODES)} diagnostic codes, "
        f"{len(CONFORMANCE_CLASSES)} conformance classes verified"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
