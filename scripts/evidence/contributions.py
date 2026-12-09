"""Per-member contribution snapshot of the repository at one commit (LOG-01, NFR-114).

Standard library only:

    uv run --no-project python scripts/evidence/contributions.py [--commit origin/main] [--no-api]
        [--out docs/ai-evidence/contributions.md]

Sources:
- git history reachable from --commit;
- commit trailers (`Agent:`, `Human-Intervention:`);
- merge commits "Merge pull request #N from <owner>/<branch>";
- docs/ai-evidence/log.csv at that commit;
- optionally the public GitHub REST API, to map commit authors to GitHub handles and to list PR authors and
  reviews. A GITHUB_TOKEN in the environment raises the rate limit; without the API, authors are mapped only from
  GitHub no-reply addresses.

Members are shown by GitHub handle. E-mail addresses and author names are used only in memory to group commits
and are never written: an author that cannot be mapped to a handle is shown as `unmapped-<n>`. The output is checked
for e-mail addresses before it is written.

Effort: log.csv `human_minutes` is reported as recorded ("not recorded" when `unknown`). Nothing is estimated.
"""

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = "https://api.github.com/repos/ASE2627-MetroIsJustABus/MetroIsJustABus"
REPO_URL = "https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus"
TASK_RE = re.compile(r"\bMET-\d+\b", re.IGNORECASE)
MERGE_RE = re.compile(r"^Merge pull request #(\d+) from [^/\s]+/(\S+)")
NOREPLY_RE = re.compile(r"^(?:\d+\+)?([A-Za-z0-9-]+)@users\.noreply\.github\.com$")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
SEP = "\x1f"


def git(*args: str) -> str:
    return subprocess.run(("git", "-C", str(ROOT), *args), capture_output=True, text=True, check=True).stdout


@dataclass
class Commit:
    sha: str
    author_key: str  # name + e-mail, in memory only
    name: str  # in memory only, never written
    email: str
    date: str
    parents: list[str]
    subject: str
    body: str
    agent: str
    intervention: str


@dataclass
class Member:
    handle: str
    commits: list[Commit] = field(default_factory=list)
    prs: list[int] = field(default_factory=list)
    tasks: set[str] = field(default_factory=set)
    reviews: Counter = field(default_factory=Counter)
    log_rows: list[dict[str, str]] = field(default_factory=list)


class GitHub:
    """Minimal REST client that stops politely when the rate limit runs out."""

    def __init__(self, enabled: bool, cache: Path | None = None) -> None:
        self.enabled = enabled
        self.token = os.environ.get("GITHUB_TOKEN", "")
        self.remaining: int | None = None
        self.notes: list[str] = []
        self.cache_path = cache
        self.cache: dict[str, object] = (
            json.loads(cache.read_text(encoding="utf-8")) if cache and cache.exists() else {}
        )
        self.cache_hits = 0

    @staticmethod
    def _trim(value: object) -> object:
        """Keep only the fields this script uses, so no e-mail address or other personal data is cached."""
        if not isinstance(value, list):
            return value
        keep = []
        for item in value:
            if not isinstance(item, dict):
                continue
            slim: dict[str, object] = {}
            for key in ("sha", "number", "state"):
                if key in item:
                    slim[key] = item[key]
            for key in ("author", "user"):
                if isinstance(item.get(key), dict) and "login" in item[key]:
                    slim[key] = {"login": item[key]["login"]}
            keep.append(slim)
        return keep

    def save(self) -> None:
        if self.cache_path:
            self.cache_path.write_text(json.dumps(self.cache), encoding="utf-8")

    def get(self, path: str) -> object | None:
        if path in self.cache:
            self.cache_hits += 1
            return self.cache[path]
        if not self.enabled:
            return None
        if self.remaining is not None and self.remaining <= 1:
            return None
        request = urllib.request.Request(API + path, headers={"Accept": "application/vnd.github+json"})
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310  # fixed https API URL
                self.remaining = int(response.headers.get("X-RateLimit-Remaining", "0"))
                value = self._trim(json.loads(response.read().decode()))
                self.cache[path] = value
                return value
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            self.notes.append(f"GitHub API request failed ({type(error).__name__}); later API data skipped.")
            self.enabled = False
            return None

    def paged(self, path: str, limit: int) -> list[dict]:
        items: list[dict] = []
        page = 1
        while len(items) < limit:
            joiner = "&" if "?" in path else "?"
            batch = self.get(f"{path}{joiner}per_page=100&page={page}")
            if not isinstance(batch, list) or not batch:
                break
            items += batch
            page += 1
        return items


def read_commits(commit: str) -> list[Commit]:
    fmt = SEP.join(
        [
            "%H",
            "%an%x00%ae",
            "%ae",
            "%ad",
            "%P",
            "%s",
            "%b",
            "%(trailers:key=Agent,valueonly,separator=;)",
            "%(trailers:key=Human-Intervention,valueonly,separator=;)",
        ]
    )
    raw = git("log", commit, "--date=short", f"--format={fmt}%x1e")
    commits = []
    for record in raw.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        parts = record.split(SEP)
        commits.append(
            Commit(
                sha=parts[0],
                author_key=parts[1],
                name=parts[1].split("\x00", 1)[0],
                email=parts[2].lower(),
                date=parts[3],
                parents=parts[4].split(),
                subject=parts[5],
                body=parts[6],
                agent=parts[7].strip() or "(no trailer)",
                intervention=parts[8].strip() or "(no trailer)",
            )
        )
    return commits


ALIASES_FILE = ROOT / "docs/ai-evidence/author-handles.json"


def load_aliases() -> dict[str, str]:
    """Team-maintained mapping of git author names and log.csv labels to GitHub handles."""
    if not ALIASES_FILE.exists():
        return {}
    data = json.loads(ALIASES_FILE.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_") and "@" not in k and "@" not in v}


def build(commit: str, use_api: bool, cache: Path | None) -> tuple[str, str, dict[str, Member], GitHub, list[str]]:
    sha = git("rev-parse", commit).strip()
    commits = read_commits(sha)
    gh = GitHub(use_api, cache)

    # log.csv at the same commit; its `member` values are GitHub handles by definition (README).
    log_rows: list[dict[str, str]] = []
    log_missing = False
    try:
        log_rows = list(csv.DictReader(io.StringIO(git("show", f"{sha}:docs/ai-evidence/log.csv"))))
    except subprocess.CalledProcessError:
        log_missing = True

    # Author -> handle. With the API: GitHub's own login per commit. From git data:
    # 1. a GitHub no-reply address gives the login;
    # 2. an author name equal to a known handle (no-reply login, fork owner in a merge subject, log.csv member);
    # 3. an author name also used with a no-reply address takes that login.
    login_by_sha: dict[str, str] = {}
    for item in gh.paged(f"/commits?sha={sha}", limit=len(commits)):
        login = (item.get("author") or {}).get("login")
        if login:
            login_by_sha[item["sha"]] = login
    login_by_name: dict[str, str] = {}
    for c in commits:
        if match := NOREPLY_RE.match(c.email):
            login_by_name.setdefault(c.name, match.group(1))
    fork_owners = {
        m.group(1) for c in commits if (m := re.match(r"^Merge pull request #\d+ from ([^/\s]+)/", c.subject))
    }
    known_handles = set(login_by_name.values()) | fork_owners | {r["member"] for r in log_rows}
    handle_by_author: dict[str, str] = {}
    for c in commits:
        if c.sha in login_by_sha:
            handle_by_author.setdefault(c.author_key, login_by_sha[c.sha])
        elif match := NOREPLY_RE.match(c.email):
            handle_by_author.setdefault(c.author_key, match.group(1))
    for c in commits:
        if c.author_key in handle_by_author:
            continue
        if c.name in known_handles:
            handle_by_author[c.author_key] = c.name
        elif c.name in login_by_name:
            handle_by_author[c.author_key] = login_by_name[c.name]
    # 4. the team-maintained alias file (git author name or log.csv label -> handle).
    aliases = load_aliases()
    for c in commits:
        if c.author_key not in handle_by_author and c.name in aliases:
            handle_by_author[c.author_key] = aliases[c.name]
    # A label that is itself an alias (e.g. a log.csv label used as a git name) resolves to its handle.
    handle_by_author = {k: aliases.get(v, v) for k, v in handle_by_author.items()}
    unmapped: dict[str, str] = {}

    def handle_of(c: Commit) -> str:
        if c.author_key in handle_by_author:
            return handle_by_author[c.author_key]
        return unmapped.setdefault(c.author_key, f"unmapped-{len(unmapped) + 1}")

    members: dict[str, Member] = {}

    def member(handle: str) -> Member:
        return members.setdefault(handle, Member(handle))

    by_sha = {c.sha: c for c in commits}
    for c in commits:
        if len(c.parents) > 1:
            continue
        m = member(handle_of(c))
        m.commits.append(c)
        m.tasks.update(t.upper() for t in TASK_RE.findall(c.subject + "\n" + c.body))

    # PRs from merge commits. Author: the PR's GitHub author (API); from git data, the member with most commits on the
    # merged branch (merge^1..merge^2), else the author of the branch tip. The "<owner>/" in a merge subject names the
    # repository the branch lived in (the team's earlier repository, judigive-prog/...), not the PR author.
    pr_authors = {p["number"]: p["user"]["login"] for p in gh.paged("/pulls?state=all", limit=1000) if p.get("user")}
    # A PR merged more than once (stacked bases) counts once.
    merges: dict[int, list[tuple[Commit, str, str]]] = {}
    for c in commits:
        match = MERGE_RE.match(c.subject)
        if not match or len(c.parents) < 2:
            continue
        owner = c.subject.split(" from ", 1)[1].split("/", 1)[0]
        merges.setdefault(int(match.group(1)), []).append((c, owner, match.group(2)))
    merged_prs = sorted(merges)
    for number, entries in merges.items():
        merge = entries[-1][0]
        tip = by_sha.get(merge.parents[1])
        branch_shas = git("rev-list", "--no-merges", f"{merge.parents[0]}..{merge.parents[1]}").split()
        counts = Counter(handle_of(by_sha[x]) for x in branch_shas if x in by_sha)
        author = pr_authors.get(number) or (
            counts.most_common(1)[0][0] if counts else (handle_of(tip) if tip else "unknown")
        )
        m = member(author)
        m.prs.append(number)
        for _, _, branch in entries:
            m.tasks.update(t.upper() for t in TASK_RE.findall(branch))

    # Reviews per reviewer, newest merged PRs first, while the rate limit allows.
    notes = list(gh.notes)
    reviewed = 0
    for number in sorted(merged_prs, reverse=True):
        reviews = gh.get(f"/pulls/{number}/reviews")
        if not isinstance(reviews, list):
            break
        reviewed += 1
        for review in reviews:
            reviewer = (review.get("user") or {}).get("login")
            if reviewer:
                member(reviewer).reviews[review.get("state", "UNKNOWN")] += 1
    if not use_api:
        notes.append(
            "Generated from git data only (--no-api): commits, merge commits, trailers and log.csv. PR reviews are "
            "not read; see docs/ai-evidence/human-intervention.md. PR authorship is the member with most commits on "
            "the merged branch, else the author of the branch tip."
        )
    elif reviewed < len(merged_prs):
        notes.append(
            f"PR reviews read for {reviewed} of {len(merged_prs)} merged PRs (newest first): the GitHub API rate "
            "limit ran out. Set GITHUB_TOKEN to read all of them."
        )

    for row in log_rows:
        member(aliases.get(row["member"], row["member"])).log_rows.append(row)
    if log_missing:
        notes.append("docs/ai-evidence/log.csv does not exist at this commit.")
    gh.save()
    if gh.cache_hits:
        notes.append(f"{gh.cache_hits} GitHub API answers came from the --api-cache file of an earlier run.")
    if unmapped:
        notes.append(
            f"{len(unmapped)} commit author identit{'y' if len(unmapped) == 1 else 'ies'} could not be mapped to a "
            "GitHub handle and are shown as unmapped-<n> (names and e-mail addresses are not printed)."
        )
    return sha, git("log", "-1", "--format=%ad", "--date=short", sha).strip(), members, gh, notes


def render(sha: str, commit_date: str, members: dict[str, Member], gh: GitHub, notes: list[str]) -> str:
    today = datetime.now(UTC).date().isoformat()
    out = [
        "<!-- GENERATED by scripts/evidence/contributions.py; do not edit by hand above the END GENERATED marker. -->",
        "# Contributions snapshot (LOG-01)",
        "",
        f"- Snapshot date: {today}",
        f"- Source commit: [`{sha[:12]}`]({REPO_URL}/commit/{sha}) ({commit_date})",
        f"- GitHub API: {'used' if gh.remaining is not None or gh.cache_hits else 'not used or not reachable'}"
        + (f"; requests left after the run: {gh.remaining}" if gh.remaining is not None else ""),
        "- Effort: `human_minutes` in `log.csv` is shown as recorded; **not recorded** means `unknown`. No estimate "
        "exists in any source, so the estimate column is empty by design.",
        "",
        "## Per member",
        "",
        "| Member (GitHub handle) | Commits (non-merge) | First | Last | PRs merged (authored) | log.csv rows | "
        "Recorded effort (human_minutes) | Estimated effort | PR reviews given |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    def sort_key(m: Member) -> tuple[int, str]:
        return (-len(m.commits), m.handle.lower())

    for m in sorted(members.values(), key=sort_key):
        dates = sorted(c.date for c in m.commits)
        minutes = [r["human_minutes"] for r in m.log_rows if r["human_minutes"] != "unknown"]
        effort = (
            f"{sum(int(x) for x in minutes)} min in {len(minutes)} row(s)"
            if minutes
            else ("not recorded" if m.log_rows else "—")
        )
        reviews = (
            ", ".join(f"{k.lower()} {v}" for k, v in sorted(m.reviews.items())) or "—"
            if gh.remaining is not None or gh.cache_hits
            else "see [human-intervention.md](human-intervention.md) (API rate-limited)"
        )
        out.append(
            f"| {m.handle} | {len(m.commits)} | {dates[0] if dates else '—'} | {dates[-1] if dates else '—'} | "
            f"{len(m.prs)} | {len(m.log_rows)} | {effort} | — | {reviews} |"
        )

    out += ["", "## Linked artefacts per member", ""]
    for m in sorted(members.values(), key=sort_key):
        if not (m.commits or m.prs or m.log_rows):
            continue
        prs = ", ".join(f"[#{n}]({REPO_URL}/pull/{n})" for n in sorted(m.prs)) or "—"
        tasks = ", ".join(sorted(m.tasks, key=lambda t: int(t.split("-")[1]))) or "—"
        out += [f"### {m.handle}", "", f"- PRs merged: {prs}", f"- Tasks (MET-…) in commits and branches: {tasks}"]
        if m.commits:
            agents = Counter(c.agent for c in m.commits)
            interventions = Counter(c.intervention for c in m.commits if c.agent not in ("(no trailer)", "none"))
            out.append("- Commits by `Agent:` trailer: " + ", ".join(f"`{k}` {v}" for k, v in agents.most_common()))
            if interventions:
                out.append(
                    "- `Human-Intervention:` on AI-assisted commits: "
                    + ", ".join(f"`{k}` {v}" for k, v in interventions.most_common())
                )
        if m.log_rows:
            rows = Counter(f"{r['tool']}/{r['model']}" for r in m.log_rows)
            autonomy = Counter(r["autonomy"] for r in m.log_rows)
            out.append("- log.csv rows by tool/model: " + ", ".join(f"`{k}` {v}" for k, v in rows.most_common()))
            out.append("- log.csv autonomy: " + ", ".join(f"`{k}` {v}" for k, v in sorted(autonomy.items())))
        out.append("")

    out += ["## Notes", ""]
    out += [f"- {note}" for note in notes] or ["- none"]
    members_in_log = sorted({h for h, m in members.items() if m.log_rows and not m.commits and not m.prs})
    if members_in_log:
        out.append(
            "- log.csv `member` values with no commit or PR under that handle: "
            + ", ".join(f"`{h}`" for h in members_in_log)
            + ". The README asks for a GitHub handle; the mapping of these values is not recorded."
        )
    out += ["", "<!-- END GENERATED -->", ""]
    text = "\n".join(out)
    if EMAIL_RE.search(text):
        raise SystemExit("Refusing to write: the snapshot contains an e-mail address.")
    return text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--commit", default="origin/main")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/ai-evidence/contributions.md")
    parser.add_argument("--no-api", action="store_true", help="Do not call the GitHub API.")
    parser.add_argument(
        "--api-cache",
        type=Path,
        help="JSON file (outside the repository) that keeps GitHub API answers between runs; only logins, "
        "SHAs, PR numbers and review states are stored.",
    )
    args = parser.parse_args()
    sha, commit_date, members, gh, notes = build(args.commit, use_api=not args.no_api, cache=args.api_cache)
    generated = render(sha, commit_date, members, gh, notes)
    # Keep any hand-written text below the generated block.
    tail = ""
    if args.out.exists():
        existing = args.out.read_text(encoding="utf-8")
        marker = "<!-- END GENERATED -->"
        if marker in existing:
            tail = existing.split(marker, 1)[1].lstrip("\n")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(generated + ("\n" + tail if tail else ""), encoding="utf-8", newline="\n")
    print(f"Wrote {args.out.relative_to(ROOT)} from {sha[:12]}", file=sys.stderr)


if __name__ == "__main__":
    main()
