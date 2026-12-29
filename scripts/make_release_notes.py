#!/usr/bin/env python3
"""
Generate formatted Gramps release notes from GitHub release data.

Fetches the release body and commit history via the gh CLI, finds the pull
request, bug numbers and author of each commit, then calls an LLM via litellm
to produce categorised release notes in the project's standard Markdown format.
The LLM only marks which commits each item covers; this script adds the links
and authors, so they do not depend on the model.

Fetched GitHub data is saved to RELEASE_DATA_<from>_to_<to>.json and reused on
subsequent runs, so re-runs with a different model or modified prompt skip
all GitHub API calls.  --from-tag may be omitted on a re-run if only one cache
file exists for --to-tag.  Use --no-cache to force a fresh fetch.

Optionally appends a section listing open PRs/issues targeted at a milestone
but not yet merged (--milestone <number>).

Requirements:
    gh CLI authenticated (gh auth login)
    pip install litellm
    ANTHROPIC_API_KEY or GOOGLE_API_KEY etc. set in environment

Usage:
    # First run — fetches from GitHub, saves cache, generates notes
    python3 scripts/make_release_notes.py --to-tag v6.1.0-beta1 --from-tag v6.0.7

    # --to-tag defaults to the latest tag in the same major.minor series
    python3 scripts/make_release_notes.py --from-tag v6.0.7

    # Re-run — loads cache automatically, no GitHub calls
    python3 scripts/make_release_notes.py --to-tag v6.1.0-beta1

    # Re-run with a different model
    python3 scripts/make_release_notes.py --to-tag v6.1.0-beta1 --model gemini/gemini-2.5-flash

    # Force re-fetch and overwrite cache
    python3 scripts/make_release_notes.py --to-tag v6.1.0-beta1 --from-tag v6.0.7 --no-cache

    # Write the raw data to a file instead of calling the LLM
    python3 scripts/make_release_notes.py --to-tag v6.1.0-beta1 --from-tag v6.0.7 --dump-only --output raw.txt

    # Notes between any two arbitrary tags
    python3 scripts/make_release_notes.py --from-tag v6.0.5 --to-tag v6.0.6

    # Wildcards work on both --from-tag and --to-tag
    python3 scripts/make_release_notes.py --from-tag "6.0.*" --to-tag "6.1.*"

    # Before a release exists: --to-ref gives the last commit to include, and
    # --to-tag only names the release
    python3 scripts/make_release_notes.py --from-tag v6.1.0-beta2 --to-tag v6.1.0-rc1 --to-ref maintenance/gramps61

    # Same, up to the newest commit in the local checkout that is on GitHub
    python3 scripts/make_release_notes.py --from-tag v6.1.0-beta2 --to-tag v6.1.0-rc1 --to-ref HEAD
"""

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path


def gh(*args):
    result = subprocess.run(
        ["gh"] + list(args),
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def get_release_body(tag, repo):
    return gh("release", "view", tag, "--repo", repo, "--json", "body", "--jq", ".body")


def find_github_commit(ref: str, repo: str) -> str | None:
    """Return the full SHA of a branch, tag or commit on GitHub, or None."""
    try:
        return gh("api", f"repos/{repo}/commits/{ref}", "--jq", ".sha")
    except subprocess.CalledProcessError as err:
        # GitHub answers 422 for an unknown ref, and 404 for an unknown repo.
        if "HTTP 422" in err.stderr:
            return None
        raise


def resolve_ref(ref: str, repo: str) -> str:
    """
    Return the full SHA of the commit on GitHub to use for ref.

    HEAD means the local checkout. Commits that are not on GitHub yet are
    skipped, up to MAX_UNPUSHED of them. Any other ref is looked up on GitHub.
    Raise ValueError if no commit is found.
    """
    if ref != "HEAD":
        sha = find_github_commit(ref, repo)
        if sha is None:
            raise ValueError(f"{ref!r} was not found on GitHub in {repo}")
        return sha

    result = subprocess.run(
        [
            "git",
            "log",
            "--first-parent",
            f"--max-count={MAX_UNPUSHED + 1}",
            "--format=%H %s",
            "HEAD",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise ValueError(f"cannot read the local HEAD: {result.stderr.strip()}")
    skipped = []
    for line in result.stdout.splitlines():
        sha, _, subject = line.partition(" ")
        if find_github_commit(sha, repo):
            for item in skipped:
                print(f"  Not on GitHub, left out: {item}", file=sys.stderr)
            return sha
        skipped.append(f"{sha[:8]} {subject}")
    raise ValueError(
        f"none of the last {len(skipped)} local commits are on GitHub in {repo}"
    )


def get_commits(from_tag, to_tag, repo):
    jq = (
        ".commits[] | "
        "{sha: .sha[0:8], "
        " author: .author.login, "
        ' message: (.commit.message | split("\\n")[0]), '
        " body: .commit.message}"
    )
    # Without pagination, GitHub returns at most 250 commits.
    output = gh(
        "api",
        "--paginate",
        f"repos/{repo}/compare/{from_tag}...{to_tag}?per_page=100",
        "--jq",
        jq,
    )
    commits = []
    for line in output.splitlines():
        line = line.strip()
        if line:
            commits.append(json.loads(line))
    return commits


# The Mantis BT keywords, e.g. "Fixes #12345, #12346."
BUG_KEYWORDS = re.compile(
    r"\b(?:Fixe[sd]|Resolve[sd]|Bugs?|Issues?|Reports?):?\s+"
    r"(#\d+(?:(?:,\s*|\s+and\s+|,\s*and\s+)#\d+)*)",
    re.IGNORECASE,
)
BUG_URL = re.compile(r"gramps-project\.org/bugs/view\.php\?id=(\d+)")


def find_bugs(message: str) -> list[int]:
    """Return the bug numbers that a commit message refers to."""
    numbers = [
        int(number)
        for group in BUG_KEYWORDS.findall(message)
        for number in re.findall(r"\d+", group)
    ]
    numbers += [int(number) for number in BUG_URL.findall(message)]
    return list(dict.fromkeys(numbers))


def find_pull_request(sha: str, repo: str) -> dict | None:
    """Return the number and author of the PR that first merged a commit."""
    output = gh(
        "api",
        f"repos/{repo}/commits/{sha}/pulls",
        "--jq",
        "[.[] | select(.merged_at and .base.repo.full_name == "
        f'"{repo}")] | sort_by(.merged_at) | .[0] '
        "| select(.) | {number, author: .user.login}",
    )
    return json.loads(output) if output else None


def resolve_links(commits: list[dict], repo: str) -> list[dict]:
    """Add the PR and bug numbers to each commit, and any missing author."""
    with ThreadPoolExecutor(max_workers=8) as executor:
        pulls = executor.map(lambda c: find_pull_request(c["sha"], repo), commits)
        for commit, pull in zip(commits, pulls):
            commit["pr"] = pull["number"] if pull else None
            commit["bugs"] = find_bugs(commit.pop("body"))
            if commit["author"] is None and pull:
                commit["author"] = pull["author"]
    return commits


SKIP_PATTERNS = re.compile(
    r"^(Merge (branch|pull request)|"
    r"Translated using Weblate|"
    r"Update translation files|"
    r"Set to development version|"
    r"Release Gramps|"
    r"Update (gramps\.pot|ChangeLog|NEWS|copyright)|"
    r"Unrelated formatting|"
    r"Fix code formatting|"
    r"Small one-line fixes|"
    r"Code improvements|"
    r"Remove out of date comments|"
    r"Fix spelling mistake)",
    re.IGNORECASE,
)


def filter_commits(commits):
    return [c for c in commits if not SKIP_PATTERNS.match(c["message"])]


def find_cache_path(
    from_tag: str | None, to_tag: str, to_sha: str | None = None
) -> Path | None:
    """
    Return the cache path for a tag range.

    With a to_sha, the name includes that commit, so that data fetched before
    a release is never reused for a later commit or for the release itself.

    Without a from_tag, return the only existing cache file for to_tag, or
    None if there isn't one. Raise ValueError if there are several.
    """
    to_version = to_tag.lstrip("v")
    if from_tag:
        suffix = f"_at_{to_sha[:8]}" if to_sha else ""
        return Path(f"RELEASE_DATA_{from_tag.lstrip('v')}_to_{to_version}{suffix}.json")
    matches = sorted(Path().glob(f"RELEASE_DATA_*_to_{to_version}.json"))
    if len(matches) > 1:
        names = ", ".join(str(match) for match in matches)
        raise ValueError(f"several cache files exist for {to_tag}: {names}")
    return matches[0] if matches else None


def save_cache(
    path, tag, from_tag, repo, release_date, release_body, commits, milestone_items
):
    """Save fetched GitHub data to a JSON file for later re-use."""
    data = {
        "tag": tag,
        "from_tag": from_tag,
        "repo": repo,
        "release_date": release_date,
        "release_body": release_body,
        "commits": commits,
        "milestone_items": milestone_items,
    }
    path.write_text(json.dumps(data, indent=2))
    print(f"Cache saved to {path}", file=sys.stderr)


def load_cache(path):
    """Load previously fetched GitHub data from a JSON file."""
    if not path.exists():
        print(f"ERROR: cache file not found: {path}", file=sys.stderr)
        sys.exit(1)
    data = json.loads(path.read_text())
    print(f"Loaded cache from {path}", file=sys.stderr)
    return data


EXAMPLE_OUTPUT = """
## New Features

### UI Enhancements
- **Favorites sidebar**: Add a favorites sidebar and persistent sidebar for all views {1a2b3c4d}

## Bug Fixes

### Data & Calculations
- **Sort keys**: Fix the sort order of names in several locales {5e6f7a8b, 9c0d1e2f}
""".strip()

DEFAULT_MODEL = "anthropic/claude-opus-4-7"

# How many unpushed local commits --to-ref HEAD may skip
MAX_UNPUSHED = 20

NO_RELEASE_BODY = "(Not released yet. Use only the commits below.)"


def format_credits(commits: list[dict], repo: str) -> str:
    """Return the PR links, bug links and authors of the given commits."""
    pulls = dict.fromkeys(c["pr"] for c in commits if c["pr"])
    bugs = dict.fromkeys(bug for c in commits for bug in c["bugs"])
    authors = dict.fromkeys(c["author"] for c in commits if c["author"])
    links = [f"[#{n}](https://github.com/{repo}/pull/{n})" for n in pulls]
    links += [
        f"[Bug #{n}](https://gramps-project.org/bugs/view.php?id={n})" for n in bugs
    ]
    if not links:
        links = [
            f"[{c['sha']}](https://github.com/{repo}/commit/{c['sha']})"
            for c in commits
        ]
    text = f" ({', '.join(links)})"
    if authors:
        text += " — " + ", ".join(f"***@{author}***" for author in authors)
    return text


def add_credits(notes: str, commits: list[dict], repo: str) -> str:
    """
    Replace the commit SHAs that the LLM put on each line with links and authors.

    Print a warning for items without a commit and for commits not mentioned.
    """
    by_sha = {c["sha"]: c for c in commits}
    if not by_sha:
        return notes
    # Models do not always keep to the {sha} form, so accept any brackets.
    wrap = r"[\s,;`\[\](){}]*"
    sha = rf"\b(?:{'|'.join(by_sha)})[0-9a-f]*\b"
    group = re.compile(rf"{wrap}{sha}(?:{wrap}{sha})*{wrap}")
    link = re.compile(rf"\[[^\]]*\]\([^()\s]*?({sha})[^()\s]*\)")
    used = set()
    lines = []
    for line in notes.splitlines():
        line = link.sub(r"\1", line)
        found = list(dict.fromkeys(m[:8] for m in re.findall(sha, line)))
        if found:
            used.update(found)
            line = re.sub(r" +([.,;:])", r"\1", group.sub(" ", line)).rstrip()
            line += format_credits([by_sha[item] for item in found], repo)
        elif line.lstrip().startswith("- "):
            print(f"WARNING: no commit given for: {line.strip()}", file=sys.stderr)
        lines.append(line)
    for commit in commits:
        if commit["sha"] not in used:
            print(
                f"  Not in the notes: [{commit['sha']}] {commit['message']}",
                file=sys.stderr,
            )
    return "\n".join(lines) + "\n"


def generate_notes(release_body, commits, tag, repo, release_date, model):
    """Call an LLM via litellm to produce Markdown release notes."""
    try:
        import litellm
    except ImportError:
        print(
            "ERROR: 'litellm' package not installed. Run: pip install litellm",
            file=sys.stderr,
        )
        sys.exit(1)

    commit_lines = "\n".join(f"- {{{c['sha']}}} {c['message']}" for c in commits)

    prompt = f"""You are generating release notes for Gramps genealogy software.

Release: {tag}
Repo: https://github.com/{repo}
Date: {release_date}

GitHub release body (contains the official bullet list):
<release_body>
{release_body}
</release_body>

Commits, each starting with its ID in braces:
<commits>
{commit_lines}
</commits>

Write Markdown release notes following this exact structure:

1. `# Gramps {{version}} — Release Notes ({{date}})`
2. One short intro paragraph (2-3 sentences).
3. `> **Always [back up...]** ...` blockquote.
4. Note if this release includes fixes from a prior maintenance release.
5. `---` separator then sections:
   - **New Features** with sub-sections by area (e.g. UI Enhancements, Filters, Reports & NarrativeWeb)
   - **Bug Fixes** with sub-sections (e.g. Data & Calculations, UI & Editing, Windows)
   - **Build System & Type Checking** (if relevant)
   - **Testing** (if relevant)
   - **Translations** (language codes updated, only if the release body lists them)

Format each item on one line as:
`- **Label**: Description {{id}}` or `- **Label**: Description {{id, id}}`

Rules:
- End every item with the IDs of all the commits it covers, copied exactly from the commits list.
- Do not write PR numbers, bug numbers, links or author names in items. They are added afterwards from the IDs.
- Skip merge commits, translation commits, and trivial cleanup.
- Group related items; don't list every trivial commit separately.
- Describe only what the commit messages and release body say.

Example item format:
{EXAMPLE_OUTPUT}

Output only the Markdown. No preamble, no explanation."""

    print(f"Calling {model}...", file=sys.stderr)
    response = litellm.completion(
        model=model,
        messages=[{"role": "user", "content": prompt}],
    )
    return add_credits(response.choices[0].message.content, commits, repo)


def get_milestone_open_items(milestone, repo):
    """Return open PRs and issues assigned to the given milestone number."""
    items = []
    page = 1
    while True:
        output = gh(
            "api",
            f"repos/{repo}/issues?milestone={milestone}&state=open&per_page=100&page={page}",
            "--jq",
            ".[] | {number, title, is_pr: (.pull_request != null),"
            " labels: [.labels[].name], user: .user.login}",
        )
        batch = []
        for line in output.splitlines():
            line = line.strip()
            if line:
                batch.append(json.loads(line))
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items


def format_milestone_section(items, repo):
    """Return a Markdown section listing open milestone items."""
    if not items:
        return ""

    prs = [i for i in items if i["is_pr"]]
    issues = [i for i in items if not i["is_pr"]]

    lines = ["\n---\n", "## Targeted for This Release (Not Yet Merged)\n"]
    lines.append(
        "_The following pull requests and issues are milestoned for this release "
        "but have not been merged yet._\n"
    )

    if prs:
        lines.append("### Open Pull Requests\n")
        for item in sorted(prs, key=lambda x: x["number"]):
            url = f"https://github.com/{repo}/pull/{item['number']}"
            label_str = (
                " `" + "` `".join(item["labels"]) + "`" if item["labels"] else ""
            )
            lines.append(
                f"- [#{item['number']}]({url}) {item['title']}"
                f"{label_str} — ***@{item['user']}***"
            )

    if issues:
        lines.append("\n### Open Issues\n")
        for item in sorted(issues, key=lambda x: x["number"]):
            url = f"https://github.com/{repo}/issues/{item['number']}"
            label_str = (
                " `" + "` `".join(item["labels"]) + "`" if item["labels"] else ""
            )
            lines.append(
                f"- [#{item['number']}]({url}) {item['title']}"
                f"{label_str} — ***@{item['user']}***"
            )

    return "\n".join(lines) + "\n"


def version_key(tag):
    """
    Sort key for version tags: by numeric components, then by pre-release
    (alpha1 < beta1 < beta2 < rc1), with the final release above them all.
    """
    base, _, suffix = tag.partition("-")
    nums = tuple(int(n) for n in re.findall(r"\d+", base))
    match = re.match(r"([a-z]*)\D*(\d*)", suffix.lower())
    return (nums, not suffix, match.group(1), int(match.group(2) or 0))


def fetch_all_tags(repo):
    """Return all tag names for a GitHub repo."""
    tags = []
    page = 1
    while True:
        output = gh(
            "api",
            f"repos/{repo}/tags?per_page=100&page={page}",
            "--jq",
            "[.[].name]",
        )
        batch = json.loads(output)
        tags.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return tags


def get_latest_tag_in_series(from_tag, repo):
    """Return the newest tag sharing the same major.minor version as from_tag."""
    match = re.match(r"^v?(\d+)\.(\d+)", from_tag)
    if not match:
        return None
    prefix = f"v{match.group(1)}.{match.group(2)}."
    series = [t for t in fetch_all_tags(repo) if t.startswith(prefix)]
    return sorted(series, key=version_key)[-1] if series else None


def resolve_wildcard_tag(pattern, repo):
    """Return the newest tag matching a glob pattern such as '6.1.*' or 'v6.1.*'."""
    if not pattern.startswith("v"):
        pattern = "v" + pattern
    matches = [t for t in fetch_all_tags(repo) if fnmatch.fnmatch(t, pattern)]
    return sorted(matches, key=version_key)[-1] if matches else None


def format_raw(
    release_body: str,
    commits: list[dict],
    tag: str,
    milestone_items: list[dict] | None = None,
) -> str:
    """Return the fetched GitHub data as plain text."""
    lines = [f"=== Release body for {tag} ===\n", release_body]
    lines.append(f"\n=== {len(commits)} commits (after filtering) ===\n")
    for c in commits:
        links = [f"PR #{c['pr']}"] if c["pr"] else []
        links += [f"Bug #{bug}" for bug in c["bugs"]]
        suffix = f"  ({', '.join(links)})" if links else ""
        lines.append(
            f"  [{c['sha']}] @{c['author'] or '?':20s}  {c['message']}{suffix}"
        )
    if milestone_items is not None:
        lines.append(f"\n=== {len(milestone_items)} open milestone items ===\n")
        for item in milestone_items:
            kind = "PR" if item["is_pr"] else "Issue"
            lines.append(
                f"  [{kind} #{item['number']}] @{item['user']:20s}  {item['title']}"
            )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(
        description="Generate Gramps release notes using gh CLI + an LLM via litellm"
    )
    parser.add_argument(
        "--to-tag",
        default=None,
        help=(
            "Release tag, e.g. v6.1.0-beta1. Accepts glob patterns such as '6.1.*' "
            "(resolves to the newest matching tag). "
            "Defaults to the latest tag in the same major.minor series as --from-tag."
        ),
    )
    parser.add_argument(
        "--from-tag",
        default=None,
        help=(
            "Previous release tag, e.g. v6.0.7 (required when no cache exists). "
            "Accepts glob patterns such as '6.0.*' (resolves to the newest matching tag)."
        ),
    )
    parser.add_argument(
        "--to-ref",
        help=(
            "Branch or commit on GitHub to use as the end point when the release "
            "does not exist yet. HEAD means the newest commit in the local checkout "
            "that is on GitHub. Requires --from-tag and --to-tag; --to-tag then only "
            "names the release and does not need to exist."
        ),
    )
    parser.add_argument(
        "--repo", default="gramps-project/gramps", help="GitHub repo (owner/name)"
    )
    parser.add_argument(
        "--output",
        help=(
            "Output file (default: RELEASE_NOTES_<version>.md in cwd, "
            "or stdout with --dump-only)"
        ),
    )
    parser.add_argument(
        "--dump-only",
        action="store_true",
        help="Output raw data instead of calling the LLM",
    )
    parser.add_argument(
        "--release-date",
        help=(
            "Override release date (default: taken from gh release view, "
            "or today with --to-ref)"
        ),
    )
    parser.add_argument(
        "--milestone",
        help="GitHub milestone number; appends a section of open (not-yet-merged) items",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=(
            f"LLM model string passed to litellm (default: {DEFAULT_MODEL}). "
            "Examples: gemini/gemini-2.5-flash, anthropic/claude-sonnet-4-6"
        ),
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Ignore any existing cache and re-fetch from GitHub (requires --from-tag)",
    )
    args = parser.parse_args()

    if args.to_ref:
        if not args.from_tag or not args.to_tag:
            parser.error("--to-ref requires --from-tag and --to-tag")
        if "*" in args.to_tag or "?" in args.to_tag:
            parser.error("--to-tag cannot be a wildcard with --to-ref")

    from_tag = args.from_tag
    if from_tag and ("*" in from_tag or "?" in from_tag):
        print(f"Resolving wildcard pattern {from_tag!r}...", file=sys.stderr)
        from_tag = resolve_wildcard_tag(from_tag, args.repo)
        if not from_tag:
            parser.error(f"No tags matched pattern {args.from_tag!r} in {args.repo}")
        print(f"  Using --from-tag {from_tag}", file=sys.stderr)

    to_tag = args.to_tag
    if to_tag and ("*" in to_tag or "?" in to_tag):
        print(f"Resolving wildcard pattern {to_tag!r}...", file=sys.stderr)
        to_tag = resolve_wildcard_tag(to_tag, args.repo)
        if not to_tag:
            parser.error(f"No tags matched pattern {args.to_tag!r} in {args.repo}")
        print(f"  Using --to-tag {to_tag}", file=sys.stderr)
    elif not to_tag:
        if not from_tag:
            parser.error("--to-tag or --from-tag is required")
        print(f"Resolving latest tag in series from {from_tag}...", file=sys.stderr)
        to_tag = get_latest_tag_in_series(from_tag, args.repo)
        if not to_tag:
            parser.error(
                f"No tags found in the same series as {from_tag} in {args.repo}"
            )
        if version_key(to_tag) <= version_key(from_tag):
            parser.error(f"No tag newer than {from_tag} in its series in {args.repo}")
        print(f"  Using --to-tag {to_tag}", file=sys.stderr)

    version = to_tag.lstrip("v")
    output_path = Path(args.output or f"RELEASE_NOTES_{version}.md")
    if args.no_cache and not from_tag:
        parser.error("--from-tag is required with --no-cache")
    to_sha = None
    if args.to_ref:
        print(f"Resolving {args.to_ref}...", file=sys.stderr)
        try:
            to_sha = resolve_ref(args.to_ref, args.repo)
        except ValueError as err:
            parser.error(str(err))
        print(f"  Using commit {to_sha[:8]}", file=sys.stderr)
    try:
        cache_path = find_cache_path(from_tag, to_tag, to_sha)
    except ValueError as err:
        parser.error(f"{err}; use --from-tag to choose one")
    if cache_path is None:
        parser.error("--from-tag is required when no cache file exists")

    use_cache = cache_path.exists() and not args.no_cache

    # A date from an earlier run would be stale for an unreleased version.
    if to_sha and not args.release_date:
        args.release_date = date.today().isoformat()

    data = load_cache(cache_path) if use_cache else None
    if data and any("pr" not in c for c in data["commits"]):
        print("  Cache has no pull requests, fetching again", file=sys.stderr)
        from_tag = data["from_tag"]
        data = None

    if data:
        tag = data["tag"]
        from_tag = data["from_tag"]
        repo = data["repo"]
        release_date = args.release_date if to_sha else data["release_date"]
        release_body = data["release_body"]
        commits = data["commits"]
        milestone_items = data["milestone_items"]
        print(
            f"  {len(commits)} commits, "
            f"{'no' if milestone_items is None else len(milestone_items)} milestone items",
            file=sys.stderr,
        )
    else:
        tag = to_tag
        repo = args.repo

        if to_sha:
            release_body = NO_RELEASE_BODY
        else:
            print(f"Fetching release info for {tag}...", file=sys.stderr)
            release_body = get_release_body(tag, repo)

        release_date = args.release_date
        if not release_date:
            raw = gh(
                "release",
                "view",
                tag,
                "--repo",
                repo,
                "--json",
                "publishedAt",
                "--jq",
                ".publishedAt[:10]",
            )
            release_date = raw.strip()

        end = to_sha or tag
        print(f"Fetching commits {from_tag}...{end}...", file=sys.stderr)
        commits = get_commits(from_tag, end, repo)
        print(f"  {len(commits)} commits found", file=sys.stderr)

        commits = filter_commits(commits)
        print(f"  {len(commits)} commits after filtering", file=sys.stderr)

        print("Finding pull requests and bug numbers...", file=sys.stderr)
        commits = resolve_links(commits, repo)
        print(
            f"  {sum(1 for c in commits if c['pr'])} commits with a pull request, "
            f"{sum(1 for c in commits if c['bugs'])} with a bug number",
            file=sys.stderr,
        )

        milestone_items = None
        if args.milestone:
            print(f"Fetching open milestone {args.milestone} items...", file=sys.stderr)
            milestone_items = get_milestone_open_items(args.milestone, repo)
            print(f"  {len(milestone_items)} open items found", file=sys.stderr)

        save_cache(
            cache_path,
            tag,
            from_tag,
            repo,
            release_date,
            release_body,
            commits,
            milestone_items,
        )

    if args.dump_only:
        raw_text = format_raw(release_body, commits, tag, milestone_items)
        if args.output:
            output_path.write_text(raw_text, encoding="utf-8")
            print(f"Written to {output_path}", file=sys.stderr)
        else:
            print(raw_text, end="")
        return

    notes = generate_notes(release_body, commits, tag, repo, release_date, args.model)

    if milestone_items is not None:
        notes += format_milestone_section(milestone_items, repo)

    output_path.write_text(notes, encoding="utf-8")
    print(f"Written to {output_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
