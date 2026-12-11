"""Requirement-to-release traceability matrix (TRACE-01, NFR-087). Standard library only.

    uv run --no-project python scripts/traceability/build_matrix.py [--commit origin/main]
    uv run --no-project python scripts/traceability/build_matrix.py --check

Inputs:
- docs/traceability/linear-issues.json: the Linear snapshot, the list of requirements (FR, NFR) and decisions (A-xx);
- the repository **at the source commit** (default origin/main), read with git, so the result depends only on that
  commit and the snapshot. Files read: test files, specs, decisions, evidence docs, commit trailers, merges, ci.yml,
  the Swarm stack files (deployment configuration) and committed NFR-094 deployment records (deployed version).

Outputs: docs/traceability/matrix.md and matrix.csv. `--check` rebuilds both for the source commit named in the
committed matrix.md and fails if they differ (hand edits, a changed snapshot or generator). It also prints how many
commits HEAD is ahead of that source; regenerating is then a deliberate step (README).
"""

import argparse
import ast
import csv
import io
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs/traceability"
SNAPSHOT = OUT_DIR / "linear-issues.json"
REPO_URL = "https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus"
ACTIONS_URL = f"{REPO_URL}/actions/workflows/ci.yml"
ID_RE = re.compile(r"(?<![A-Za-z0-9])(?:FR|NFR)-\d{3}(?!\d)|(?<![A-Za-z0-9])A-\d{2}(?!\d)")
TITLE_RE = re.compile(r"^((?:FR|NFR)-\d{3}|A-\d{2})\b")
PR_RE = re.compile(r"^Merge pull request #(\d+) from ")
PRIORITIES = {"M": "Must", "S": "Should", "C": "Could"}
COMPONENT_LABELS = {
    "Core Backend": "core-backend",
    "Ticketing and Validation Service": "ticketing-service",
    "Notification Service": "notification-service",
    "Occupancy Service": "occupancy-service",
    "Web Application": "web",
    "Simulators": "simulators",
}
# Which CI job runs the tests under a path, and which markers it excludes (.github/workflows/ci.yml).
TEST_JOBS = [
    ("contracts/deployed/tests/", "deployed-contracts", set()),
    ("tests/system/tests/test_data01_safety.py", "deployed-contracts", set()),
    ("apps/core-backend/", "test-core", {"integration", "system"}),
    ("apps/notification-service/", "test-notification", {"integration", "system"}),
    ("apps/ticketing-service/", "test-ticketing", {"system"}),
    ("apps/occupancy-service/", "test-occupancy", {"system"}),
    ("simulators/payment-sim/", "test-payment-sim", {"system"}),
    ("simulators/disruption-sim/", "test-disruption-sim", {"integration", "system"}),
    ("simulators/validator-sim/", "test-validator-sim", {"integration", "system"}),
    ("packages/metro_common/", "test-metro-common", {"integration", "system"}),
]
# Images built by the build-images job, by the path prefix of the component.
BUILT_IMAGES = {
    "apps/core-backend/": "core-backend",
    "apps/ticketing-service/": "ticketing-service",
    "apps/notification-service/": "notification-service",
    "apps/occupancy-service/": "occupancy-service",
    "simulators/payment-sim/": "payment-sim",
}
LABEL_IMAGE = {
    "core-backend": "core-backend",
    "ticketing-service": "ticketing-service",
    "notification-service": "notification-service",
    "occupancy-service": "occupancy-service",
}
DESIGN_PATHS = (".ai/sdd/specs", ".ai/steering/decisions", "docs/decisions")
DEV_STACK, PROD_OVERRIDE = "deploy/stack/dev.yml", "deploy/stack/prod.override.yml"
STACK_IMAGE_RE = re.compile(r"^    image: ghcr\.io/\$\{REPO\}/([a-z0-9-]+):\$\{TAG\}\s*$")
SIMULATOR_IMAGES = {"payment-sim", "validator-sim", "disruption-sim"}
# Requirements that are never deployed, with the reason written in the deployment-config column (NFR-087).
AI_EVIDENCE = {f"NFR-{n}" for n in range(110, 115)}
DEPLOYED_ENVIRONMENTS = ("prod", "dev")  # NFR-094 records of these environments count; local runs do not
STATES = ("Done-with-evidence", "Implemented-no-evidence", "Tests-only", "Pending")


def git(*args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(ROOT), *args), capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout


@dataclass
class Row:
    rid: str
    issue: str
    url: str
    title: str
    priority: str
    components: list[str]
    status: str
    design: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)
    tests_ci: dict[str, str] = field(default_factory=dict)  # path -> job
    tests_not_ci: dict[str, str] = field(default_factory=dict)  # path -> reason
    commits: list[tuple[str, str]] = field(default_factory=list)  # (short sha, date)
    prs: set[str] = field(default_factory=set)  # "#N" or "merge <sha>"
    evidence: list[str] = field(default_factory=list)
    images: set[str] = field(default_factory=set)
    latest_full: str | None = None  # full SHA of the latest Req: commit
    deployment: str = "Pending"  # where the requirement's components are deployed, or N/A: <reason>
    deployed: str = "Pending"  # environment and revision from a committed NFR-094 deployment record

    @property
    def state(self) -> str:
        tests = len(self.tests_ci) + len(self.tests_not_ci)
        if tests and self.evidence:
            return "Done-with-evidence"
        if self.commits:
            return "Implemented-no-evidence"
        if tests:
            return "Tests-only"
        return "Pending"


def mentions(sha: str, paths: tuple[str, ...]) -> dict[str, set[str]]:
    """ID -> files (at `sha`) under `paths` that mention it."""
    out: dict[str, set[str]] = defaultdict(set)
    try:
        raw = git("grep", "-I", "-o", "-E", r"(FR|NFR)-[0-9]{3}|A-[0-9]{2}", sha, "--", *paths)
    except subprocess.CalledProcessError:
        return out
    for line in raw.splitlines():
        _, path, match = line.split(":", 2)
        for rid in ID_RE.findall(match):
            out[rid].add(path)
    return out


def file_level_marks(sha: str, path: str) -> set[str]:
    """Markers in a module-level `pytestmark` assignment (integration/system), read with ast."""
    try:
        tree = ast.parse(git("show", f"{sha}:{path}"))
    except (SyntaxError, subprocess.CalledProcessError):
        return set()
    marks: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            text = ast.unparse(node.value)
            marks |= {m for m in ("integration", "system") if f"mark.{m}" in text}
    return marks


def classify_test(sha: str, path: str) -> tuple[bool, str]:
    """(in CI, job or reason). A file counts as in CI when its job runs at least some of it (file-level marks)."""
    for prefix, job, excluded in TEST_JOBS:
        if path == prefix or path.startswith(prefix):
            hit = file_level_marks(sha, path) & excluded
            if hit:
                return False, f"{job} excludes {'/'.join(sorted(hit))}"
            return True, job
    if path.startswith("tests/architecture/"):
        return False, "tests/architecture: no CI job"
    if path.startswith("tests/system/"):
        return False, "system test: no CI pytest job"
    return False, "no CI job for this path"


def req_markers(sha: str) -> dict[str, set[str]]:
    """ID -> test files at `sha` with @pytest.mark.req(...) naming it."""
    out: dict[str, set[str]] = defaultdict(set)
    try:
        raw = git("grep", "-n", "-E", r"mark\.req\(", sha, "--", "*.py")
    except subprocess.CalledProcessError:
        return out
    for line in raw.splitlines():
        _, path, _, text = line.split(":", 3)
        for args in re.findall(r"mark\.req\(([^)]*)\)", text):
            for rid in ID_RE.findall(args):
                out[rid].add(path)
    return out


def req_commits(sha: str) -> tuple[dict[str, list[tuple[str, str, str]]], dict[str, str]]:
    """ID -> [(full sha, short sha, date)] of non-merge commits whose `Req:` trailer names it.

    Also commit -> how it reached main: "#<PR>" for a "Merge pull request #N" merge on main's first-parent line, or
    "merge <short sha>" for a merge whose message names no PR (GitHub merges with an edited title).
    """
    fmt = "%H%x1f%h%x1f%ad%x1f%(trailers:key=Req,valueonly,separator=;)%x1e"
    by_id: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for record in git("log", sha, "--no-merges", "--date=short", f"--format={fmt}").split("\x1e"):
        parts = record.strip("\n").split("\x1f")
        if len(parts) < 4:
            continue
        for rid in sorted(set(ID_RE.findall(parts[3]))):
            by_id[rid].append((parts[0], parts[1], parts[2]))
    pr_of: dict[str, str] = {}
    for line in git("log", sha, "--first-parent", "--merges", "--format=%H %P%x1f%s").splitlines():
        head, _, subject = line.partition("\x1f")
        match = PR_RE.match(subject)
        hashes = head.split()
        if len(hashes) < 3:
            continue
        via = f"#{match.group(1)}" if match else f"merge {hashes[0][:7]}"
        for commit in git("rev-list", hashes[2], f"^{hashes[1]}").split():
            pr_of.setdefault(commit, via)
    return by_id, pr_of


def named_docs(rid: str, paths: list[str]) -> set[str]:
    """Evidence docs named after the requirement: docs/testing/<id lowercase>*.md (FR-009 does not match fr-0091)."""
    name = re.compile(rf"^{re.escape(rid.lower())}(?![0-9])[^/]*\.md$")
    return {p for p in paths if p.startswith("docs/testing/") and name.match(p.removeprefix("docs/testing/"))}


def _top_level_block(text: str, key: str) -> list[str]:
    lines, inside = [], False
    for line in text.splitlines():
        if re.match(r"^[A-Za-z_][\w-]*:", line):
            inside = line.startswith(f"{key}:")
            continue
        if inside:
            lines.append(line)
    return lines


def stack_services(text: str) -> dict[str, str]:
    """Service -> image name for the services of a Swarm stack file that run an image built by this repository."""
    services: dict[str, str] = {}
    current = None
    for line in _top_level_block(text, "services"):
        name = re.match(r"^  ([a-z0-9-]+):\s*$", line)
        if name:
            current = name.group(1)
            continue
        image = STACK_IMAGE_RE.match(line)
        if image and current:
            services[current] = image.group(1)
    return services


def override_services(text: str) -> set[str]:
    """Services that the production override file changes."""
    return {m.group(1) for line in _top_level_block(text, "services") if (m := re.match(r"^  ([a-z0-9-]+):", line))}


def component_images(components: list[str], dev: dict[str, str]) -> set[str]:
    images = set(dev.values())
    wanted: set[str] = set()
    for component in components:
        wanted |= {i for i in images if i in SIMULATOR_IMAGES} if component == "simulators" else {component} & images
    return wanted


def deployment_config(rid: str, components: list[str], dev: dict[str, str], prod: set[str]) -> str:
    """Where the requirement's components are deployed, or N/A with the reason for requirements never deployed."""
    if rid.startswith("A-"):
        return "N/A: decision record (A-xx); it is applied through the requirements that cite it, not deployed"
    if rid in AI_EVIDENCE:
        return "N/A: AI-evidence process requirement (commit trailers, evidence log); nothing is deployed"
    images = component_images(components, dev)
    services = sorted(s for s, i in dev.items() if i in images)
    if not services:
        return "Pending"
    parts = [f"{DEV_STACK}: {', '.join(services)}"]
    if overridden := sorted(set(services) & prod):
        parts.append(f"{PROD_OVERRIDE}: {', '.join(overridden)}")
    parts += [".github/workflows/ci.yml (deploy-dev)", ".github/workflows/promote-prod.yml (deploy-prod)"]
    if "web" in images:
        parts.append("apps/web/nginx.conf")
    return "; ".join(parts)


def deployment_records(sha: str, environments: tuple[str, ...] | None = DEPLOYED_ENVIRONMENTS) -> list[dict]:
    """Committed NFR-094 deployment records (deployment-record.json) of the given environments (None: all), newest
    first."""
    records = []
    paths = git("ls-tree", "-r", "--name-only", sha).splitlines()
    for path in (p for p in paths if p.endswith("deployment-record.json")):
        try:
            data = json.loads(git("show", f"{sha}:{path}"))
        except (subprocess.CalledProcessError, ValueError):
            continue
        environment = str(data.get("environment", ""))
        if environments is not None and environment not in environments:
            continue
        revisions = {}
        for service in data.get("services", []):
            version = service.get("version") or {}
            revision = str(version.get("revision") or service.get("revisionLabel") or "")
            if re.fullmatch(r"[0-9a-f]{40}", revision):
                revisions[str(version.get("service") or service.get("service"))] = revision
        records.append({"environment": environment, "path": path, "revisions": revisions,
                        "recorded": str(data.get("recordedAt", ""))})  # fmt: skip
    return sorted(records, key=lambda r: r["recorded"], reverse=True)


def contains(commit: str, revision: str) -> bool:
    """True when `revision` (a deployed source revision) includes `commit`."""
    done = subprocess.run(
        ("git", "-C", str(ROOT), "merge-base", "--is-ancestor", commit, revision), capture_output=True
    )
    return done.returncode == 0


def deployed_version(latest: str | None, images: list[str], records: list[dict], includes=contains) -> str:
    """'<environment> <revision> (<record>)' from the first prod, then dev record whose revision of one of the
    requirement's images contains its latest Req: commit; Pending without such a record."""
    if not latest:
        return "Pending"
    for environment in DEPLOYED_ENVIRONMENTS:
        for record in (r for r in records if r["environment"] == environment):
            for image in sorted(images):
                revision = record["revisions"].get(image)
                if revision and includes(latest, revision):
                    return f"{environment} {revision[:12]} ({record['path']})"
    return "Pending"


def build(sha: str) -> tuple[dict, list[Row]]:
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    design = mentions(sha, DESIGN_PATHS)
    evidence = mentions(sha, ("docs/testing/*.md",))
    testing_docs = git("ls-tree", "-r", "--name-only", sha, "--", "docs/testing").splitlines()
    dev = stack_services(git("show", f"{sha}:{DEV_STACK}"))
    try:
        prod = override_services(git("show", f"{sha}:{PROD_OVERRIDE}"))
    except subprocess.CalledProcessError:
        prod = set()
    records = deployment_records(sha)
    ignored = [f"{r['path']} ({r['environment']})" for r in deployment_records(sha, None)]
    markers = req_markers(sha)
    commits, pr_of = req_commits(sha)
    rows: list[Row] = []
    for issue in snapshot["issues"]:
        match = TITLE_RE.match(issue["title"])
        if not match:
            continue
        rid = match.group(1)
        labels = issue.get("labels", [])
        components = [COMPONENT_LABELS[label] for label in labels if label in COMPONENT_LABELS]
        row = Row(
            rid=rid,
            issue=issue["id"],
            url=issue["url"],
            title=issue["title"].split("·", 1)[-1].strip() if "·" in issue["title"] else issue["title"],
            priority=next((PRIORITIES[label] for label in labels if label in PRIORITIES), "not labelled"),
            components=components,
            status=issue.get("status", ""),
        )
        row.design = sorted(design.get(rid, ()))
        row.planned = [p for p in row.design if p.endswith(("/tasks.md", "/requirements.md"))]
        for path in sorted(markers.get(rid, ())):
            in_ci, how = classify_test(sha, path)
            (row.tests_ci if in_ci else row.tests_not_ci)[path] = how
            row.images |= {image for prefix, image in BUILT_IMAGES.items() if path.startswith(prefix)}
        for full, short, date in commits.get(rid, ()):
            row.latest_full = row.latest_full or full
            row.commits.append((short, date))
            if full in pr_of:
                row.prs.add(pr_of[full])
        # An image is an artefact of this requirement only when something implements or tests it.
        if row.commits or markers.get(rid):
            row.images |= {LABEL_IMAGE[c] for c in components if c in LABEL_IMAGE}
        else:
            row.images.clear()
        row.evidence = sorted(set(evidence.get(rid, ())) | named_docs(rid, testing_docs))
        tested = [c for prefix, c in (("apps/web/", "web"), ("simulators/", "simulators")) if any(
            p.startswith(prefix) for p in (*row.tests_ci, *row.tests_not_ci))]  # fmt: skip
        deploy_components = sorted({*row.components, *row.images, *tested})
        row.deployment = deployment_config(rid, deploy_components, dev, prod)
        if not row.deployment.startswith("N/A"):
            row.deployed = deployed_version(row.latest_full, sorted(component_images(deploy_components, dev)), records)
        rows.append(row)
    order = {"FR": 0, "NFR": 1, "A": 2}
    rows.sort(key=lambda r: (order[r.rid.split("-")[0]], int(r.rid.split("-")[1])))
    meta = {
        "source": sha,
        "source_short": sha[:12],
        "source_date": git("log", "-1", "--format=%ad", "--date=short", sha).strip(),
        "exported": snapshot.get("exported", "unknown"),
        "issues_in_snapshot": len(snapshot["issues"]),
        "deployment_records": [f"{r['path']} ({r['environment']})" for r in records],
        "other_records": [p for p in ignored if p.rsplit(" (", 1)[0] not in {r["path"] for r in records}],
    }
    return meta, rows


def via_key(via: str) -> tuple[int, str]:
    return (0, f"{int(via[1:]):06d}") if via.startswith("#") else (1, via)


def via_link(via: str) -> str:
    if via.startswith("#"):
        return f"[{via}]({REPO_URL}/pull/{via[1:]})"
    short = via.split()[1]
    return f"merge [`{short}`]({REPO_URL}/commit/{short})"


def link(path: str, sha: str) -> str:
    return f"[{path.rsplit('/', 1)[-1]}]({REPO_URL}/blob/{sha}/{path})"


def deployed_line(meta: dict, rows: list[Row]) -> str:
    deployed = sum(r.deployed != "Pending" for r in rows)
    if meta["deployment_records"]:
        return (f"- Deployed version: {deployed} rows from the committed dev/prod deployment records "
                f"{', '.join(meta['deployment_records'])}; Pending where no record contains the latest Req: commit.")  # fmt: skip
    others = f" (other records: {', '.join(meta['other_records'])})" if meta["other_records"] else ""
    return ("- Deployed version: **Pending** for every row: no dev or prod NFR-094 deployment record is committed at "
            f"the source commit{others}.")  # fmt: skip


def render_md(meta: dict, rows: list[Row]) -> str:
    sha = meta["source"]
    kinds = Counter(r.rid.split("-")[0] for r in rows)
    out = [
        "<!-- GENERATED by scripts/traceability/build_matrix.py; do not edit by hand. -->",
        "# Requirement traceability matrix (TRACE-01)",
        "",
        f"- Source commit: [`{meta['source_short']}`]({REPO_URL}/commit/{sha}) ({meta['source_date']}); all repository "
        "facts are read at this commit",
        f"- Linear export: {meta['exported']} (`docs/traceability/linear-issues.json`, "
        f"{meta['issues_in_snapshot']} issues)",
        f"- Rows: {len(rows)} ({kinds['FR']} FR, {kinds['NFR']} NFR, {kinds['A']} decisions A-xx)",
        f"- Test execution: tests marked in CI are executed by the named job on every PR ([CI runs]({ACTIONS_URL})); "
        "this matrix records no pass/fail result.",
        deployed_line(meta, rows),
        "- Column meanings and the state rule: [README.md](README.md).",
        "",
        "## Summary",
        "",
        "| Priority | " + " | ".join(STATES) + " | Total |",
        "|---|" + "---|" * (len(STATES) + 1),
    ]
    for priority in ("Must", "Should", "Could", "not labelled"):
        group = [r for r in rows if r.priority == priority]
        if not group:
            continue
        counts = Counter(r.state for r in group)
        out.append(f"| {priority} | " + " | ".join(str(counts[s]) for s in STATES) + f" | {len(group)} |")
    totals = Counter(r.state for r in rows)
    out.append("| **All** | " + " | ".join(f"**{totals[s]}**" for s in STATES) + f" | **{len(rows)}** |")
    must = [r for r in rows if r.priority == "Must" and r.rid.split("-")[0] in ("FR", "NFR")]
    no_test = [r for r in must if not (r.tests_ci or r.tests_not_ci)]
    no_ci = [r for r in must if r.tests_not_ci and not r.tests_ci]
    no_doc = [r for r in must if not r.evidence]
    out += [
        "",
        f"- Must FR/NFR: {len(must)}; with no test at all: **{len(no_test)}**; with tests but none run in CI: "
        f"**{len(no_ci)}**; with no evidence document under docs/testing: **{len(no_doc)}**.",
        "",
        "Must FR/NFR with no test: " + (", ".join(f"[{r.rid}]({r.url})" for r in no_test) or "none") + ".",
        "",
        "Must FR/NFR with tests but none in CI: " + (", ".join(r.rid for r in no_ci) or "none") + ".",
        "",
        "## Matrix",
        "",
        "| ID | Linear | Title | Priority | Components | Linear status | Design / decision | Planned verification "
        "| Tests in CI | Tests not in CI | Commits (Req:) | PRs / merges | Evidence docs | Build artefact "
        "| Deployment config | Deployed | State |",
        "|---" * 17 + "|",
    ]
    for r in rows:
        design = "<br>".join(link(p, sha) for p in r.design) or "Pending"
        planned = "<br>".join(link(p, sha) for p in r.planned) or "Pending"
        ci = f"{len(r.tests_ci)}: " + "<br>".join(link(p, sha) for p in r.tests_ci) if r.tests_ci else "Pending"
        not_ci = (
            f"{len(r.tests_not_ci)}: " + "<br>".join(f"{link(p, sha)} ({why})" for p, why in r.tests_not_ci.items())
            if r.tests_not_ci
            else "—"
        )
        commits = f"{len(r.commits)} (latest `{r.commits[0][0]}`, {r.commits[0][1]})" if r.commits else "Pending"
        prs = ", ".join(via_link(v) for v in sorted(r.prs, key=via_key)) or "Pending"
        evidence = "<br>".join(link(p, sha) for p in r.evidence) or "Pending"
        images = (
            "<br>".join(f"`ghcr.io/<repo>/{i}:<sha>`" for i in sorted(r.images)) + " (build-images)"
            if r.images
            else "Pending"
        )
        title = r.title.replace("|", "\\|")
        out.append(
            f"| {r.rid} | [{r.issue}]({r.url}) | {title} | {r.priority} | {', '.join(r.components) or '—'} | "
            f"{r.status} | {design} | {planned} | {ci} | {not_ci} | {commits} | {prs} | {evidence} | {images} | "
            f"{r.deployment} | {r.deployed} | {r.state} |"
        )
    return "\n".join(out) + "\n"


def render_csv(meta: dict, rows: list[Row]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        ["id", "linear_issue", "linear_url", "title", "priority", "components", "linear_status", "design_links",
         "planned_verification", "tests_in_ci", "tests_not_in_ci", "commit_count", "latest_commit", "prs_or_merges",
         "evidence_docs", "build_artefact", "deployment_config", "deployed_version", "state", "source_commit"]
    )  # fmt: skip
    for r in rows:
        writer.writerow(
            [
                r.rid, r.issue, r.url, r.title, r.priority, ";".join(r.components), r.status, ";".join(r.design),
                ";".join(r.planned), ";".join(r.tests_ci), ";".join(f"{p} ({w})" for p, w in r.tests_not_ci.items()),
                len(r.commits), r.commits[0][0] if r.commits else "Pending", ";".join(sorted(r.prs, key=via_key)),
                ";".join(r.evidence),
                ";".join(f"ghcr.io/<repo>/{i}:<sha>" for i in sorted(r.images)) or "Pending",
                r.deployment, r.deployed, r.state, meta["source_short"],
            ]
        )  # fmt: skip
    return buffer.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--commit", default="origin/main", help="source commit (default origin/main)")
    parser.add_argument("--check", action="store_true", help="fail if the committed matrix differs from a rebuild")
    args = parser.parse_args()
    md_path, csv_path = OUT_DIR / "matrix.md", OUT_DIR / "matrix.csv"
    if args.check:
        if not md_path.exists():
            sys.exit("matrix.md does not exist; run without --check first")
        match = re.search(r"/commit/([0-9a-f]{40})\)", md_path.read_text(encoding="utf-8"))
        if not match:
            sys.exit("matrix.md names no source commit")
        sha = match.group(1)
    else:
        sha = git("rev-parse", args.commit).strip()
    meta, rows = build(sha)
    md, csv_text = render_md(meta, rows), render_csv(meta, rows)
    if args.check:
        stale = [
            p.name for p, text in ((md_path, md), (csv_path, csv_text))
            if not p.exists() or p.read_text(encoding="utf-8") != text
        ]  # fmt: skip
        ahead = git("rev-list", "--count", f"{sha}..HEAD").strip()
        if stale:
            sys.exit(f"Traceability matrix out of date for its source {sha[:12]}: {', '.join(stale)}. Regenerate it.")
        print(f"Traceability matrix matches its source {sha[:12]}; HEAD is {ahead} commit(s) ahead of that source.")
        return
    md_path.write_text(md, encoding="utf-8", newline="\n")
    csv_path.write_text(csv_text, encoding="utf-8", newline="\n")
    print(f"Wrote {md_path.relative_to(ROOT)} and {csv_path.name} from {sha[:12]} ({len(rows)} rows)", file=sys.stderr)


if __name__ == "__main__":
    main()
