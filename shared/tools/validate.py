"""
Validate every shared/ artifact against its JSON Schema.

Run in CI ahead of the Kotlin/Swift suites: if a vector stops matching the schema, both
native test suites are about to fail in a much less obvious way.

Usage:  python3 validate.py
Requires: jsonschema>=4.18 (for the `referencing` API)
"""

from __future__ import annotations

import glob
import json
import os
import sys
from typing import Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.normpath(os.path.join(HERE, ".."))
SCHEMA_DIR = os.path.join(SHARED, "schemas")


def load_registry():
    from referencing import Registry, Resource

    resources = []
    for path in sorted(glob.glob(os.path.join(SCHEMA_DIR, "*.json"))):
        schema = json.load(open(path, encoding="utf-8"))
        resource = Resource.from_contents(schema)
        # register under both the canonical $id and the bare filename, since the schemas
        # cross-reference each other by relative filename
        resources.append((schema["$id"], resource))
        resources.append((os.path.basename(path), resource))
    return Registry().with_resources(resources)


def validator_for(schema_name: str):
    from jsonschema import Draft202012Validator

    schema = json.load(open(os.path.join(SCHEMA_DIR, schema_name), encoding="utf-8"))
    return Draft202012Validator(schema, registry=load_registry())


def main() -> int:
    try:
        validator = validator_for("test-vector.schema.json")
    except ImportError:
        print("jsonschema>=4.18 not installed; skipping schema validation", file=sys.stderr)
        return 0

    failures: List[str] = []
    # index.json is the authoritative list, here and in both native parity suites. A glob would
    # also pick up whatever else lives in that directory — the backend's payload-example.json does
    # — and report it as a broken vector rather than as the unrelated file it is.
    vector_dir = os.path.join(SHARED, "test-vectors")
    index = json.load(open(os.path.join(vector_dir, "index.json"), encoding="utf-8"))
    paths = [os.path.join(vector_dir, f"{entry['name']}.json") for entry in index["vectors"]]
    for path in paths:
        if not os.path.isfile(path):
            print(f"FAIL index.json lists {os.path.basename(path)} but the file is missing")
            failures.append(os.path.basename(path))
    paths = [p for p in paths if os.path.isfile(p)]

    guard_violations: List[str] = []
    for path in paths:
        name = os.path.basename(path)
        vector = json.load(open(path, encoding="utf-8"))
        errors = sorted(validator.iter_errors(vector), key=lambda e: list(e.path))
        if errors:
            failures.append(name)
            print(f"FAIL {name}")
            for err in errors[:5]:
                print(f"     at {list(err.path)}: {err.message[:200]}")
            continue

        # The release gate that matters most: no false-positive guard may classify as
        # AUTOMATION. Checked here as data, independently of either native test suite.
        if vector.get("category") == "false-positive-guard":
            if vector["expected"]["classification"] == "AUTOMATION":
                guard_violations.append(name)
        print(f"ok   {name}")

    if guard_violations:
        print("\nFALSE-POSITIVE GATE VIOLATED -- these guard vectors expect AUTOMATION:")
        for name in guard_violations:
            print(f"  {name}")
        return 2

    if failures:
        print(f"\n{len(failures)} vector(s) failed schema validation")
        return 1

    print(f"\n{len(paths)} vectors valid; false-positive gate holds")
    return 0


if __name__ == "__main__":
    sys.exit(main())
