#!/usr/bin/env python3
"""Validate the LutaML specification repository without third-party packages.

Checks performed:
  * spec-index.json matches the document headers, changelog tables, evidence
    identifiers, compatibility matrix, and spec-index.schema.json top level;
  * metanorma.yml lists every indexed source and nothing else;
  * README.adoc names every document number and source file;
  * explicit anchors are unique and every internal xref resolves to an
    explicit anchor or bibliography key outside literal/source blocks;
  * cross-document links to the published docs site name an indexed document
    and, when a fragment is present, an explicit anchor in that document;
  * every conformance section has its required anchor and every document has
    its status anchor;
  * every evidence identifier is defined in the evidence catalogue, every
    catalogue entry is referenced, and the catalogue is internally valid.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
INDEX_PATH = ROOT / "spec-index.json"
SCHEMA_PATH = ROOT / "spec-index.schema.json"
METANORMA_PATH = ROOT / "metanorma.yml"
README_PATH = ROOT / "README.adoc"

DOC_KINDS = {"standard", "policy", "technical-report"}
HEADER_STATUSES = {"published", "working-draft"}
STABILISATION = {
    "draft",
    "legacy-published",
    "stabilisation-candidate",
    "stable",
    "superseded",
    "retired",
}
EVIDENCE_KINDS = {
    "executable-test",
    "fixture-corpus",
    "vector-corpus",
    "property-suite",
    "manifest",
    "parity-harness",
    "reference-implementation",
    "validation-pipeline",
    "document-build",
}
EVIDENCE_ID = re.compile(r"E-[A-Z0-9]+(?:-[A-Z0-9]+)*")
SITE_LINK = re.compile(
    r"https://www\.lutaml\.org/docs/documents/([a-z0-9-]+)\.html(?:#([a-z0-9-]+))?"
)
BIB_ANCHOR = re.compile(r"\[\[\[([A-Za-z0-9_-]+)")
XREF = re.compile(r"<?<<([A-Za-z0-9_-]+)(?:,[^>]*)?>>")


def strip_non_content_blocks(text: str) -> str:
    """Blank out source, literal, comment, and fenced code blocks."""
    kept = []
    in_block = False
    delimiter = None
    for line in text.splitlines():
        stripped = line.strip()
        if not in_block:
            if re.fullmatch(r"-{4,}", stripped):
                in_block, delimiter = True, "----"
                kept.append("")
                continue
            if re.fullmatch(r"\.{4,}", stripped):
                in_block, delimiter = True, "...."
                kept.append("")
                continue
            if re.fullmatch(r"//{4,}", stripped):
                in_block, delimiter = True, "////"
                kept.append("")
                continue
            if stripped.startswith("```"):
                in_block, delimiter = True, "```"
                kept.append("")
                continue
            kept.append(line)
        else:
            if delimiter == "----" and re.fullmatch(r"-{4,}", stripped):
                in_block = False
            elif delimiter == "...." and re.fullmatch(r"\.{4,}", stripped):
                in_block = False
            elif delimiter == "////" and re.fullmatch(r"/{4,}", stripped):
                in_block = False
            elif delimiter == "```" and stripped.startswith("```"):
                in_block = False
            kept.append("")
    if in_block:
        # An unterminated block is reported by the caller through content
        # checks where relevant; keep the scan bounded and deterministic.
        pass
    return "\n".join(kept)


def parse_header(text: str):
    lines = text.splitlines()
    title = None
    attrs = {}
    for line in lines[:60]:
        if line.startswith("= ") and title is None:
            title = line[2:]
        match = re.match(r":([a-z0-9-]+):\s*(.*)$", line)
        if match:
            attrs[match.group(1)] = match.group(2).strip()
    return title, attrs


def parse_changelog(text: str):
    match = re.search(
        r'=== Changelog\s*\n\s*\[cols="1,1,4",options="header"\]\s*\n\|===\s*\n(.*?)\n\|===',
        text,
        re.S,
    )
    if not match:
        return None
    rows = []
    for line in match.group(1).splitlines():
        if line.startswith("| "):
            parts = [part.strip() for part in line[2:].split(" | ")]
            if len(parts) == 3 and parts[0] != "Date":
                rows.append({"date": parts[0], "edition": parts[1], "change": parts[2]})
    return rows


def parse_anchors(text: str):
    body = strip_non_content_blocks(text)
    anchors = []
    for line in body.splitlines():
        stripped = line.strip()
        match = re.fullmatch(r"\[\[([A-Za-z0-9_-]+)\]\]", stripped)
        if match:
            anchors.append(match.group(1))
        match = re.fullmatch(r"\[#([A-Za-z0-9_-]+)\]", stripped)
        if match:
            anchors.append(match.group(1))
    bibs = set(BIB_ANCHOR.findall(text))
    return anchors, bibs, body


def parse_metanorma_sources():
    text = METANORMA_PATH.read_text()
    return re.findall(r"^\s*-\s+(sources/[A-Za-z0-9_.-]+)\s*$", text, re.M)


def main() -> int:
    errors = []
    index = json.loads(INDEX_PATH.read_text())
    schema = json.loads(SCHEMA_PATH.read_text())

    # --- top level shape ---------------------------------------------------
    required_top = set(schema.get("required", []))
    if set(index.keys()) != required_top:
        errors.append(
            "spec-index.json top-level keys do not match schema required keys: "
            f"missing={sorted(required_top - set(index))} extra={sorted(set(index) - required_top)}"
        )
    if index.get("schema_version") != 1:
        errors.append("spec-index.json schema_version must be 1")

    documents = index.get("documents", [])
    evidence = index.get("evidence", {})
    repositories = index.get("repositories", {})

    docnumbers = set()
    slugs = {}
    evidence_referenced = set()

    for doc in documents:
        for field in (
            "docnumber",
            "kind",
            "slug",
            "source",
            "title",
            "edition",
            "header_status",
            "published_date",
            "stabilisation_status",
            "stabilisation_note",
            "status_anchor",
            "conformance_anchor",
            "evidence",
            "gaps",
            "deprecations",
            "supersedes",
            "superseded_by",
            "changelog",
        ):
            if field not in doc:
                errors.append(f"document {doc.get('docnumber')}: missing field {field}")
        if doc.get("docnumber") in docnumbers:
            errors.append(f"duplicate docnumber {doc.get('docnumber')}")
        docnumbers.add(doc.get("docnumber"))
        if doc.get("kind") not in DOC_KINDS:
            errors.append(f"document {doc.get('docnumber')}: invalid kind {doc.get('kind')!r}")
        if doc.get("header_status") not in HEADER_STATUSES:
            errors.append(
                f"document {doc.get('docnumber')}: invalid header_status {doc.get('header_status')!r}"
            )
        if doc.get("stabilisation_status") not in STABILISATION:
            errors.append(
                f"document {doc.get('docnumber')}: invalid stabilisation_status "
                f"{doc.get('stabilisation_status')!r}"
            )
        slug = doc.get("slug")
        if slug in slugs:
            errors.append(f"duplicate slug {slug}")
        slugs[slug] = doc

        source = ROOT / doc.get("source", "")
        if not source.is_file():
            errors.append(f"document {doc.get('docnumber')}: missing source {doc.get('source')}")
            continue
        if doc.get("source") != f"sources/{slug}.adoc":
            errors.append(
                f"document {doc.get('docnumber')}: source {doc.get('source')} does not match slug {slug}"
            )

        text = source.read_text()
        title, attrs = parse_header(text)
        if title != doc.get("title"):
            errors.append(
                f"{doc.get('source')}: title {title!r} != index title {doc.get('title')!r}"
            )
        if attrs.get("docnumber") != doc.get("docnumber"):
            errors.append(
                f"{doc.get('source')}: docnumber {attrs.get('docnumber')!r} != index {doc.get('docnumber')!r}"
            )
        if attrs.get("edition") != doc.get("edition"):
            errors.append(
                f"{doc.get('source')}: edition {attrs.get('edition')!r} != index {doc.get('edition')!r}"
            )
        if attrs.get("status") != doc.get("header_status"):
            errors.append(
                f"{doc.get('source')}: status {attrs.get('status')!r} != index {doc.get('header_status')!r}"
            )
        if attrs.get("published-date") != doc.get("published_date"):
            errors.append(
                f"{doc.get('source')}: published-date {attrs.get('published-date')!r} != index {doc.get('published_date')!r}"
            )

        anchors, bibs, body = parse_anchors(text)
        duplicates = sorted({anchor for anchor in anchors if anchors.count(anchor) > 1})
        if duplicates:
            errors.append(f"{doc.get('source')}: duplicate explicit anchors {duplicates}")
        anchor_set = set(anchors)

        if doc.get("status_anchor") not in anchor_set:
            errors.append(
                f"{doc.get('source')}: missing status anchor [[{doc.get('status_anchor')}]]"
            )
        conformance_anchor = doc.get("conformance_anchor")
        if doc.get("kind") == "standard":
            if not conformance_anchor:
                errors.append(f"document {doc.get('docnumber')}: standard requires conformance_anchor")
            elif conformance_anchor not in anchor_set:
                errors.append(
                    f"{doc.get('source')}: missing conformance anchor [[{conformance_anchor}]]"
                )
        elif conformance_anchor is not None:
            errors.append(
                f"document {doc.get('docnumber')}: non-standard documents must have null conformance_anchor"
            )

        # Internal xrefs resolve to an explicit anchor or a bibliography key.
        for target in XREF.findall(body):
            if target not in anchor_set and target not in bibs:
                errors.append(f"{doc.get('source')}: unresolved xref <<{target}>>")

        # Evidence identifiers in the source match the index exactly.
        found_evidence = set(EVIDENCE_ID.findall(text))
        declared_evidence = set(doc.get("evidence", []))
        if found_evidence != declared_evidence:
            errors.append(
                f"{doc.get('source')}: evidence mismatch; in source only={sorted(found_evidence - declared_evidence)} "
                f"in index only={sorted(declared_evidence - found_evidence)}"
            )
        evidence_referenced.update(declared_evidence)

        # Changelog table matches the index exactly.
        changelog = parse_changelog(text)
        if changelog is None:
            errors.append(f"{doc.get('source')}: missing changelog table")
        elif changelog != doc.get("changelog"):
            errors.append(f"{doc.get('source')}: changelog table differs from spec-index.json")

    # --- evidence catalogue ------------------------------------------------
    for eid, entry in evidence.items():
        if not EVIDENCE_ID.fullmatch(eid):
            errors.append(f"evidence id {eid!r} does not match E-<SPEC>-<NAME>")
        for field in ("repository", "paths", "kind", "description"):
            if field not in entry:
                errors.append(f"evidence {eid}: missing field {field}")
                continue
        if entry.get("repository") not in repositories:
            errors.append(f"evidence {eid}: unknown repository {entry.get('repository')!r}")
        if not isinstance(entry.get("paths"), list) or not entry.get("paths"):
            errors.append(f"evidence {eid}: paths must be a non-empty array")
        if entry.get("kind") not in EVIDENCE_KINDS:
            errors.append(f"evidence {eid}: invalid kind {entry.get('kind')!r}")
        if not entry.get("description"):
            errors.append(f"evidence {eid}: description must be non-empty")
        if entry.get("repository") == "docs":
            for path in entry.get("paths", []):
                if not (ROOT / path).exists():
                    errors.append(f"evidence {eid}: local path {path} does not exist")
    for eid in sorted(evidence_referenced - set(evidence)):
        errors.append(f"referenced evidence identifier {eid} is missing from the catalogue")
    for eid in sorted(set(evidence) - evidence_referenced):
        errors.append(f"evidence identifier {eid} is defined but never referenced")

    for name, repo in repositories.items():
        if not re.fullmatch(r"https://github\.com/lutaml/[a-z0-9-]+", repo.get("url", "")):
            errors.append(f"repository {name}: unexpected url {repo.get('url')!r}")

    # --- compatibility matrix ---------------------------------------------
    matrix = index.get("compatibility_matrix", [])
    matrix_docs = []
    for row in matrix:
        for field in (
            "edition",
            "documents",
            "stabilisation_status",
            "runtime_edition_declarations_applicable",
            "runtime_declarations_recorded",
        ):
            if field not in row:
                errors.append(f"compatibility row missing {field}")
        matrix_docs.extend(row.get("documents", []))
        if row.get("stabilisation_status") not in STABILISATION:
            errors.append(
                f"compatibility row has invalid stabilisation_status {row.get('stabilisation_status')!r}"
            )
    if len(matrix_docs) != len(set(matrix_docs)):
        errors.append("compatibility matrix lists a document more than once")
    if set(matrix_docs) != docnumbers:
        errors.append(
            f"compatibility matrix documents mismatch: missing={sorted(docnumbers - set(matrix_docs))} "
            f"extra={sorted(set(matrix_docs) - docnumbers)}"
        )
    for doc in documents:
        for row in matrix:
            if doc.get("docnumber") in row.get("documents", []):
                if row.get("edition") != doc.get("edition"):
                    errors.append(
                        f"compatibility edition mismatch for {doc.get('docnumber')}: "
                        f"{row.get('edition')} != {doc.get('edition')}"
                    )
                if row.get("stabilisation_status") != doc.get("stabilisation_status"):
                    errors.append(
                        f"compatibility stabilisation mismatch for {doc.get('docnumber')}"
                    )
    recorded_runtime = index.get("runtime_edition_declarations", {}).get("recorded", [])
    for row in matrix:
        if row.get("runtime_declarations_recorded") != len(recorded_runtime):
            errors.append("compatibility row runtime_declarations_recorded does not match recorded declarations")

    # --- site links across all documents ----------------------------------
    for doc in documents:
        source = ROOT / doc["source"]
        if not source.is_file():
            continue
        text = source.read_text()
        for slug, fragment in SITE_LINK.findall(text):
            target = slugs.get(slug)
            if target is None:
                errors.append(f"{doc['source']}: link to unknown document slug {slug}")
                continue
            if fragment:
                target_anchors, target_bibs, _ = parse_anchors((ROOT / target["source"]).read_text())
                if fragment not in set(target_anchors) and fragment not in target_bibs:
                    errors.append(
                        f"{doc['source']}: link to unknown anchor #{fragment} in {slug}"
                    )

    # --- metanorma.yml and README -----------------------------------------
    manifest_sources = set(parse_metanorma_sources())
    index_sources = {doc["source"] for doc in documents}
    if manifest_sources != index_sources:
        errors.append(
            f"metanorma.yml sources mismatch: missing={sorted(index_sources - manifest_sources)} "
            f"extra={sorted(manifest_sources - index_sources)}"
        )

    readme = README_PATH.read_text()
    for doc in documents:
        if doc["docnumber"] not in readme:
            errors.append(f"README.adoc does not name document {doc['docnumber']}")
        if pathlib.Path(doc["source"]).name not in readme:
            errors.append(f"README.adoc does not name source file {pathlib.Path(doc['source']).name}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print(f"FAIL: {len(errors)} error(s)")
        return 1

    print(
        "OK: "
        f"{len(documents)} documents, "
        f"{len(evidence)} evidence records, "
        f"{sum(len(doc.get('evidence', [])) for doc in documents)} evidence references, "
        f"{len(matrix)} compatibility rows verified"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
