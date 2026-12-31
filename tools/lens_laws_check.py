#!/usr/bin/env python3
"""Exhaustive finite-model check of the LutaML lens laws.

This script is the executable counterpart of the finite model described in
LutaML TR 1 (sources/lens-laws.adoc). It models two attributes, the tri-state
value lattice (absent, null, empty) plus two values, residue sequences, and
document feature variants (clean, residue, empty, null, omitted, reordered).

For every profile in tools/fixtures/lens_laws_model.json it computes the
outcome of the five laws exhaustively over the profile's finite domain and
compares the outcome with the declared expectation and opt-out clause. A
mismatch fails the run. The checker also verifies that the expected clauses
belong to the opt-out snapshot in tools/fixtures/lens_law_optouts.json and
that every clause in the snapshot appears in sources/lens-laws.adoc.

This is an abstract finite model. It does not execute the Ruby or Rust
implementations and is not a proof.
"""
from __future__ import annotations

import argparse
import itertools
import json
import pathlib
import sys
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODEL_FIXTURE = ROOT / "tools/fixtures/lens_laws_model.json"
OPTOUT_FIXTURE = ROOT / "tools/fixtures/lens_law_optouts.json"
REPORT = ROOT / "sources/lens-laws.adoc"

LAWS = ("get_put", "put_get", "put_put", "edit_aware_put", "complement_stability")
OUTCOMES = ("satisfied", "violated")


@dataclass(frozen=True)
class Model:
    a: str
    b: str
    order: str
    residue: Tuple[str, ...]

    def state(self, attr: str) -> str:
        return self.a if attr == "a" else self.b

    def with_state(self, attr: str, value: str) -> "Model":
        if attr == "a":
            return Model(value, self.b, self.order, self.residue)
        return Model(self.a, value, self.order, self.residue)


@dataclass(frozen=True)
class Doc:
    a: str
    b: str
    order: str
    residue: Tuple[str, ...]

    def state(self, attr: str) -> str:
        return self.a if attr == "a" else self.b

    def present_count(self) -> int:
        return sum(1 for value in (self.a, self.b) if value != "absent")

    def normalized(self) -> "Doc":
        order = "reversed" if self.order == "reversed" and self.present_count() == 2 else "canonical"
        return Doc(self.a, self.b, order, self.residue)


def as_dict(obj) -> Dict[str, object]:
    return {
        "a": obj.a,
        "b": obj.b,
        "order": obj.order,
        "residue": list(obj.residue),
    }


def residue_sequences(tokens: Sequence[str], max_length: int, include_empty: bool):
    sequences: List[Tuple[str, ...]] = [()] if include_empty else []
    for length in range(1, max_length + 1):
        sequences.extend(itertools.product(tokens, repeat=length))
    return sequences


def feature_docs(feature: str, domain: Dict[str, object]) -> List[Doc]:
    tokens = tuple(domain["tokens"])
    max_length = int(domain["residue_max_length"])
    clean_states = (("alpha", "beta"), ("beta", "alpha"))

    if feature == "clean":
        return [Doc(a, b, "canonical", ()).normalized() for a, b in clean_states]
    if feature == "residue":
        sequences = residue_sequences(tokens, max_length, include_empty=False)
        return [
            Doc(a, b, "canonical", residue).normalized()
            for a, b in clean_states
            for residue in sequences
        ]
    if feature == "empty":
        states = (
            ("empty", "alpha"),
            ("alpha", "empty"),
            ("empty", "beta"),
            ("beta", "empty"),
            ("empty", "empty"),
        )
        return [Doc(a, b, "canonical", ()).normalized() for a, b in states]
    if feature == "null":
        states = (
            ("null", "alpha"),
            ("alpha", "null"),
            ("null", "beta"),
            ("beta", "null"),
            ("null", "null"),
        )
        return [Doc(a, b, "canonical", ()).normalized() for a, b in states]
    if feature == "omitted":
        states = (
            ("absent", "alpha"),
            ("alpha", "absent"),
            ("absent", "beta"),
            ("beta", "absent"),
            ("absent", "absent"),
        )
        return [Doc(a, b, "canonical", ()).normalized() for a, b in states]
    if feature == "reordered":
        return [Doc(a, b, "reversed", ()).normalized() for a, b in clean_states]
    raise ValueError(f"unknown document feature: {feature}")


class Lane:
    """A lane with the capabilities of one profile."""

    def __init__(self, capabilities: Dict[str, object]):
        self.order = str(capabilities["order"])
        self.drop_residue = bool(capabilities["drop_residue"])
        self.omit_empty = bool(capabilities["omit_empty"])
        self.omit_null = bool(capabilities["omit_null"])
        self.materialize_absent = bool(capabilities["materialize_absent"])
        self.strict_attrs = tuple(sorted(str(x) for x in capabilities["strict_attrs"]))
        if self.order not in ("preserve", "canonical"):
            raise ValueError(f"unknown order capability: {self.order}")

    def get(self, doc: Doc) -> Model:
        order = doc.order if self.order == "preserve" else "canonical"
        return Model(doc.a, doc.b, order, doc.residue)

    def _wire_state(self, state: str) -> str:
        if state == "absent":
            return "null" if self.materialize_absent else "absent"
        if state == "null":
            return "absent" if self.omit_null else "null"
        if state == "empty":
            return "absent" if self.omit_empty else "empty"
        return state

    def put(self, model: Model) -> Doc:
        wire_a = self._wire_state(model.a)
        wire_b = self._wire_state(model.b)
        order = model.order if self.order == "preserve" else "canonical"
        residue = () if self.drop_residue else model.residue
        return Doc(wire_a, wire_b, order, residue).normalized()

    def observe(self, state: str, strict: bool) -> object:
        if strict:
            return state
        if state in ("absent", "null"):
            return None
        if state == "empty":
            return ""
        return state

    def model_equivalent(self, left: Model, right: Model, strict: bool) -> bool:
        for attr in ("a", "b"):
            use_strict = strict and attr in self.strict_attrs
            if self.observe(left.state(attr), use_strict) != self.observe(right.state(attr), use_strict):
                return False
        return True


def docs_equal(left: Doc, right: Doc) -> bool:
    return (left.a, left.b, left.order, left.residue) == (
        right.a,
        right.b,
        right.order,
        right.residue,
    )


def build_models(selected_docs: Sequence[Doc]) -> List[Model]:
    states = sorted({doc.a for doc in selected_docs} | {doc.b for doc in selected_docs})
    models = []
    for a_state, b_state in itertools.product(states, repeat=2):
        models.append(Model(a_state, b_state, "canonical", ()))
    return models


def projected(lane: Lane, output: Doc, attr: str, value: str) -> bool:
    return lane._wire_state(value) == output.state(attr)


def unexpected_paths(
    lane: Lane, original: Model, reparsed: Model, edited_attr: str
) -> List[str]:
    unexpected = []
    for attr in ("a", "b"):
        if attr == edited_attr:
            continue
        if lane.observe(original.state(attr), False) != lane.observe(reparsed.state(attr), False):
            unexpected.append(attr)
    return unexpected


def edits_for(model: Model, edit_values: Sequence[str]):
    for attr in ("a", "b"):
        current = model.state(attr)
        for value in edit_values:
            if value != current:
                yield attr, value


def check_get_put(lane: Lane, docs: Sequence[Doc]):
    failures = []
    for doc in docs:
        output = lane.put(lane.get(doc))
        if not docs_equal(doc, output):
            failures.append({"document": as_dict(doc), "output": as_dict(output)})
    return failures


def check_put_get(lane: Lane, docs: Sequence[Doc], models: Sequence[Model]):
    failures = []
    for doc in docs:
        model = lane.get(doc)
        reparsed = lane.get(lane.put(model))
        if not lane.model_equivalent(model, reparsed, strict=True):
            failures.append(
                {
                    "document": as_dict(doc),
                    "model": as_dict(model),
                    "reparsed": as_dict(reparsed),
                }
            )
    for model in models:
        reparsed = lane.get(lane.put(model))
        if not lane.model_equivalent(model, reparsed, strict=True):
            failures.append(
                {
                    "model": as_dict(model),
                    "reparsed": as_dict(reparsed),
                }
            )
    return failures


def check_put_put(lane: Lane, docs: Sequence[Doc], models: Sequence[Model]):
    failures = []
    for doc in docs:
        first = lane.put(lane.get(doc))
        second = lane.put(lane.get(first))
        if not docs_equal(first, second):
            failures.append(
                {
                    "document": as_dict(doc),
                    "first": as_dict(first),
                    "second": as_dict(second),
                }
            )
    for model in models:
        first = lane.put(model)
        second = lane.put(lane.get(first))
        if not docs_equal(first, second):
            failures.append(
                {
                    "model": as_dict(model),
                    "first": as_dict(first),
                    "second": as_dict(second),
                }
            )
    return failures


def check_edit_aware(lane: Lane, docs: Sequence[Doc], models: Sequence[Model], edit_values: Sequence[str]):
    failures = []
    for doc in docs:
        original = lane.get(doc)
        for attr, value in edits_for(original, edit_values):
            edited = original.with_state(attr, value)
            output = lane.put(edited)
            reparsed = lane.get(output)
            reasons = []
            if not lane.model_equivalent(edited, reparsed, strict=False):
                reasons.append("edited model differs after put/get")
            if not projected(lane, output, attr, value):
                reasons.append("edit value not projected")
            unexpected = unexpected_paths(lane, original, reparsed, attr)
            if unexpected:
                reasons.append(f"unexpected paths: {unexpected}")
            if reasons:
                failures.append(
                    {
                        "document": as_dict(doc),
                        "edit": {"attr": attr, "value": value},
                        "output": as_dict(output),
                        "reparsed": as_dict(reparsed),
                        "reasons": reasons,
                    }
                )
    for model in models:
        for attr, value in edits_for(model, edit_values):
            edited = model.with_state(attr, value)
            output = lane.put(edited)
            reparsed = lane.get(output)
            reasons = []
            if not lane.model_equivalent(edited, reparsed, strict=False):
                reasons.append("edited model differs after put/get")
            if not projected(lane, output, attr, value):
                reasons.append("edit value not projected")
            if reasons:
                failures.append(
                    {
                        "model": as_dict(model),
                        "edit": {"attr": attr, "value": value},
                        "output": as_dict(output),
                        "reparsed": as_dict(reparsed),
                        "reasons": reasons,
                    }
                )
    return failures


def check_complement(lane: Lane, docs: Sequence[Doc], edit_values: Sequence[str]):
    failures = []
    for doc in docs:
        if not doc.residue:
            continue
        original = lane.get(doc)
        for attr, value in edits_for(original, edit_values):
            edited = original.with_state(attr, value)
            output = lane.put(edited)
            reparsed = lane.get(output)
            reasons = []
            if not lane.model_equivalent(edited, reparsed, strict=False):
                reasons.append("edited model differs after put/get")
            if not projected(lane, output, attr, value):
                reasons.append("edit value not projected")
            for token in doc.residue:
                if token not in output.residue:
                    reasons.append(f"residue token {token!r} did not survive")
            unexpected = unexpected_paths(lane, original, reparsed, attr)
            if unexpected:
                reasons.append(f"unexpected paths: {unexpected}")
            if reasons:
                failures.append(
                    {
                        "document": as_dict(doc),
                        "edit": {"attr": attr, "value": value},
                        "output": as_dict(output),
                        "reparsed": as_dict(reparsed),
                        "reasons": reasons,
                    }
                )
    return failures


def validate_optouts(optouts: Dict[str, object], report_text: str) -> List[str]:
    errors: List[str] = []
    clauses = optouts["clauses"]
    if len(clauses) != 18:
        errors.append(f"expected 18 opt-out clauses, found {len(clauses)}")
    for name, entry in clauses.items():
        if not entry.get("text"):
            errors.append(f"clause {name} has no text")
        if not entry.get("fallback"):
            errors.append(f"clause {name} has no fallback assertion")
        if name not in report_text:
            errors.append(f"clause {name} is missing from sources/lens-laws.adoc")

    used_from_policies = {policy["clause"] for policy in optouts["policies"]}
    recorded_used = set(optouts["used_clauses"])
    if used_from_policies != recorded_used:
        errors.append(
            "used_clauses does not match policy clauses: "
            f"policies-only={sorted(used_from_policies - recorded_used)} "
            f"list-only={sorted(recorded_used - used_from_policies)}"
        )
    for policy in optouts["policies"]:
        if policy["clause"] not in clauses:
            errors.append(f"policy references unknown clause {policy['clause']}")
        if policy["law"] not in LAWS:
            errors.append(f"policy references unknown law {policy['law']}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verbose", action="store_true", help="print counterexamples")
    args = parser.parse_args()

    fixture = json.loads(MODEL_FIXTURE.read_text())
    optouts = json.loads(OPTOUT_FIXTURE.read_text())
    report_text = REPORT.read_text()

    errors: List[str] = []
    errors.extend(validate_optouts(optouts, report_text))

    domain = fixture["domain"]
    attrs = tuple(domain["attributes"])
    if attrs != ("a", "b"):
        errors.append(f"finite model expects attributes a and b, got {attrs}")
    if set(domain["states"]) != {"absent", "null", "empty", "alpha", "beta"}:
        errors.append("finite model expects states absent, null, empty, alpha, beta")
    edit_values = tuple(domain["edit_values"])
    if not set(edit_values) <= set(domain["states"]):
        errors.append("edit_values must be states")

    all_feature_docs = {
        feature: feature_docs(feature, domain)
        for feature in ("clean", "residue", "empty", "null", "omitted", "reordered")
    }

    report = {
        "model_version": fixture["model_version"],
        "profiles": {},
        "checks": 0,
        "status": "PASS",
    }

    for profile in fixture["profiles"]:
        profile_id = profile["id"]
        features = profile["document_features"]
        if not features:
            errors.append(f"profile {profile_id} has no document_features")
            continue
        unknown_features = [f for f in features if f not in all_feature_docs]
        if unknown_features:
            errors.append(f"profile {profile_id} has unknown features {unknown_features}")
            continue

        docs: List[Doc] = []
        for feature in features:
            docs.extend(all_feature_docs[feature])
        # Preserve deterministic order and remove duplicates.
        unique_docs = list(dict.fromkeys(docs))
        models = build_models(unique_docs)
        lane = Lane(profile["capabilities"])

        results = {
            "get_put": check_get_put(lane, unique_docs),
            "put_get": check_put_get(lane, unique_docs, models),
            "put_put": check_put_put(lane, unique_docs, models),
            "edit_aware_put": check_edit_aware(lane, unique_docs, models, edit_values),
            "complement_stability": check_complement(lane, unique_docs, edit_values),
        }

        expected = profile["expected"]
        clauses = profile.get("clauses", {})
        for law in LAWS:
            failures = results[law]
            actual = "violated" if failures else "satisfied"
            report["checks"] += 1
            if law not in expected:
                errors.append(f"profile {profile_id}: missing expected outcome for {law}")
                continue
            if expected[law] not in OUTCOMES:
                errors.append(f"profile {profile_id}: invalid expected outcome {expected[law]!r}")
                continue
            if actual != expected[law]:
                errors.append(
                    f"profile {profile_id} {law}: expected {expected[law]}, computed {actual} "
                    f"({len(failures)} counterexample(s))"
                )
            if actual == "violated":
                clause = clauses.get(law)
                if clause is None:
                    errors.append(f"profile {profile_id} {law}: violated but no clause declared")
                elif clause not in optouts["clauses"]:
                    errors.append(
                        f"profile {profile_id} {law}: clause {clause!r} is not in the opt-out vocabulary"
                    )
            elif law in clauses:
                errors.append(
                    f"profile {profile_id} {law}: clause {clauses[law]!r} declared for a satisfied law"
                )

        report["profiles"][profile_id] = {
            "documents": len(unique_docs),
            "models": len(models),
            "laws": {
                law: {
                    "outcome": "violated" if results[law] else "satisfied",
                    "counterexamples": len(results[law]),
                    "clause": clauses.get(law),
                }
                for law in LAWS
            },
        }
        if args.verbose:
            for law in LAWS:
                if results[law]:
                    print(
                        f"{profile_id} {law}: {len(results[law])} counterexample(s); "
                        f"first={json.dumps(results[law][0], sort_keys=True)}",
                        file=sys.stderr,
                    )

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        report["status"] = "FAIL"
        report["errors"] = errors
        print(json.dumps(report, indent=2, sort_keys=True))
        return 1

    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
