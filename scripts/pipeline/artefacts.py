"""Versioned artefact records for the CI pipeline (NFR-091). Standard library only.

    record   one image built by a build-images leg            -> artefact-<component>.json
    combine  every record of the run, validated               -> artefacts.json (status: created)
    promote  a manifest deployed to an environment            -> promotion-<env>.json (status: promoted)

Creation and promotion are separate records: a manifest is never rewritten when it is deployed.
Design: .ai/sdd/specs/pipeline-artefacts/design.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
SCHEMA_VERSION = 1


class ArtefactError(Exception):
    """A record set that must not be treated as a deployable artefact."""


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


def record(args: argparse.Namespace) -> int:
    published = args.published == "true"
    data = {
        "component": args.component,
        "image": args.image,
        "tag": args.revision,
        "reference": f"{args.image}:{args.revision}",
        # An image that was not pushed has no registry digest; never invent one.
        "digest": (args.digest or None) if published else None,
        "published": published,
        "dockerfile": args.dockerfile,
    }
    _write(Path(args.out), data)
    return 0


def _load_records(directory: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("artefact-*.json"))]


def validate(images: list[dict[str, Any]], expected: list[str], revision: str) -> None:
    names = [i["component"] for i in images]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    missing = sorted(set(expected) - set(names))
    unexpected = sorted(set(names) - set(expected))
    problems = []
    if duplicates:
        problems.append(f"duplicate components: {', '.join(duplicates)}")
    if missing:
        problems.append(f"missing components: {', '.join(missing)}")
    if unexpected:
        problems.append(f"unexpected components: {', '.join(unexpected)}")
    for image in images:
        if image["tag"] != revision:
            problems.append(f"{image['component']}: tag {image['tag']} is not revision {revision}")
        if image["published"] and not DIGEST.match(image.get("digest") or ""):
            problems.append(f"{image['component']}: published without a valid sha256 digest")
    if problems:
        raise ArtefactError("; ".join(problems))


def _table(images: list[dict[str, Any]]) -> str:
    rows = ["| Component | Reference | Digest | Published |", "|---|---|---|---|"]
    for i in images:
        digest = f"`{i['digest']}`" if i["digest"] else "none (not pushed)"
        rows.append(f"| {i['component']} | `{i['reference']}` | {digest} | {'yes' if i['published'] else 'no'} |")
    return "\n".join(rows) + "\n"


def combine(args: argparse.Namespace) -> int:
    images = sorted(_load_records(Path(args.records)), key=lambda i: i["component"])
    try:
        validate(images, args.expect.split(), args.revision)
    except ArtefactError as exc:
        print(f"::error title=Artefact manifest (NFR-091)::{exc}")
        return 1
    manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "requirement": "NFR-091",
        "status": "created",
        "revision": args.revision,
        "headRevision": args.head_revision,
        "ref": args.ref,
        "event": args.event,
        "run": {"id": args.run_id, "attempt": args.run_attempt, "url": args.run_url},
        "published": all(i["published"] for i in images),
        "images": images,
    }
    _write(Path(args.out), manifest)
    note = (
        "Published to the registry; not deployed by this record."
        if manifest["published"]
        else "Built and checked only; not published (images are pushed on push to `main`)."
    )
    _append(
        args.summary,
        f"## Artefacts created (NFR-091)\n\nStatus: **created** for revision `{args.revision}` "
        f"(head `{args.head_revision}`, {args.event}). {note}\n\n{_table(images)}\n",
    )
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


def promote(args: argparse.Namespace) -> int:
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if manifest.get("status") != "created" or not manifest.get("published"):
        print("::error title=Promotion (NFR-091)::manifest is not a published, created artefact set")
        return 1
    promotion = {
        "schemaVersion": SCHEMA_VERSION,
        "requirement": "NFR-091",
        "status": "promoted",
        "environment": args.environment,
        "revision": manifest["revision"],
        "promotedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "createdBy": manifest["run"],
        "promotedBy": {"id": args.run_id, "attempt": args.run_attempt, "url": args.run_url},
        "images": manifest["images"],
    }
    _write(Path(args.out), promotion)
    _append(
        args.summary,
        f"## Artefacts promoted to {args.environment} (NFR-091)\n\nStatus: **promoted** — revision "
        f"`{manifest['revision']}`, created by run {manifest['run']['id']}.\n\n{_table(manifest['images'])}\n",
    )
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    rec = sub.add_parser("record")
    for name in ("component", "image", "revision", "dockerfile", "out"):
        rec.add_argument(f"--{name}", required=True)
    rec.add_argument("--digest", default="")
    rec.add_argument("--published", choices=("true", "false"), required=True)
    rec.set_defaults(func=record)

    com = sub.add_parser("combine")
    for name in ("records", "expect", "revision", "head-revision", "ref", "event", "run-id", "run-attempt"):
        com.add_argument(f"--{name}", required=True)
    com.add_argument("--run-url", required=True)
    com.add_argument("--out", required=True)
    com.add_argument("--summary")
    com.set_defaults(func=combine)

    pro = sub.add_parser("promote")
    for name in ("manifest", "environment", "run-id", "run-attempt", "run-url", "out"):
        pro.add_argument(f"--{name}", required=True)
    pro.add_argument("--summary")
    pro.set_defaults(func=promote)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
