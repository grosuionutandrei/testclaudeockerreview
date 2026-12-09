"""Review a pull request's diff with Claude Code running in Docker.

Sends the diff to the local Claude HTTP API (POST /ask, see the claude-bg
container on http://localhost:8080) and posts the review as a comment on the
pull request. Re-runs update the same comment instead of adding new ones.

Used by .github/workflows/claude-review.yml on a self-hosted runner, but it can
also be run by hand:

    python scripts/claude_review.py --base origin/main --head HEAD --dry-run
    python scripts/claude_review.py --base origin/main --head HEAD --mode security --dry-run

Modes (the prompts live on the server as presets, see server.py):
    review    general code review (default)
    security  security review: injection, auth, secrets, unsafe deserialization, ...
Each mode keeps its own PR comment, so both can be posted on the same PR.

Environment (all optional when --dry-run):
    CLAUDE_API_URL      default http://localhost:8080
    CLAUDE_API_TOKEN    only if the container was started with a token
    CLAUDE_CALLER       name sent as X-Caller, for GET /usage per caller
                        (default: GITHUB_REPOSITORY, else CI_PROJECT_PATH)
    GITHUB_TOKEN        token allowed to comment on pull requests
    GITHUB_REPOSITORY   owner/repo                (set by GitHub Actions)
    PR_NUMBER           pull request number       (set by the workflow)
    GITHUB_STEP_SUMMARY file for the job summary  (set by GitHub Actions)

Only the Python standard library is used, so the runner needs no pip install.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

MODES = {
    # mode: (server preset, hidden comment marker, comment heading)
    "review": ("review", "<!-- claude-docker-review -->", "Claude review"),
    "security": ("security", "<!-- claude-docker-security-review -->", "Claude security review"),
}
DEFAULT_MAX_DIFF_CHARS = 200_000



def run_git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
    ).stdout


def get_diff(base: str, head: str, max_chars: int) -> tuple[str, bool]:
    """Diff of what `head` adds on top of `base` (three-dot = since they split)."""
    diff = run_git("diff", "--no-color", f"{base}...{head}")
    if len(diff) <= max_chars:
        return diff, False
    return diff[:max_chars] + "\n\n[... diff truncated ...]\n", True


def caller_name() -> str:
    """Who is calling, sent as X-Caller so the server can count usage per caller."""
    return (
        os.environ.get("CLAUDE_CALLER")
        or os.environ.get("GITHUB_REPOSITORY")   # GitHub Actions: owner/repo
        or os.environ.get("CI_PROJECT_PATH")     # GitLab CI: group/project
        or "claude_review"
    )


def ask_claude(api_url: str, preset: str, diff: str, token: str | None, timeout: int) -> str:
    body = json.dumps({"preset": preset, "input": diff}).encode("utf-8")
    headers = {"Content-Type": "application/json", "X-Caller": caller_name()}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{api_url.rstrip('/')}/ask", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")[:2000]
        raise SystemExit(f"Claude API returned HTTP {err.code}: {detail}") from err
    except urllib.error.URLError as err:
        raise SystemExit(
            f"Cannot reach the Claude API at {api_url} ({err.reason}). "
            "Is Docker Desktop running and the claude-bg container up?"
        ) from err
    if data.get("is_error"):
        raise SystemExit(f"Claude reported an error: {data.get('result') or data}")
    return data.get("result", "").strip()


def github_request(method: str, url: str, token: str, payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8") or "null")


def post_or_update_comment(repo: str, pr_number: str, token: str, body: str, marker: str) -> str:
    """Update our earlier review comment if there is one, else create it."""
    api = f"https://api.github.com/repos/{repo}"
    page = 1
    while True:
        comments = github_request("GET", f"{api}/issues/{pr_number}/comments?per_page=100&page={page}", token)
        for comment in comments:
            if marker in (comment.get("body") or ""):
                updated = github_request("PATCH", f"{api}/issues/comments/{comment['id']}", token, {"body": body})
                return updated["html_url"]
        if len(comments) < 100:
            break
        page += 1
    created = github_request("POST", f"{api}/issues/{pr_number}/comments", token, {"body": body})
    return created["html_url"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True, help="base commit/branch, e.g. the PR's base SHA")
    parser.add_argument("--head", required=True, help="head commit/branch, e.g. the PR's head SHA")
    parser.add_argument("--max-diff-chars", type=int, default=DEFAULT_MAX_DIFF_CHARS)
    parser.add_argument("--timeout", type=int, default=660, help="seconds to wait for Claude")
    parser.add_argument("--mode", choices=sorted(MODES), default="review",
                        help="review (default) or security")
    parser.add_argument("--dry-run", action="store_true", help="print the review, do not comment")
    args = parser.parse_args()
    preset, marker, heading = MODES[args.mode]

    diff, truncated = get_diff(args.base, args.head, args.max_diff_chars)
    if not diff.strip():
        print("No changes between base and head; nothing to review.")
        return 0
    print(f"Diff: {len(diff)} characters{' (truncated)' if truncated else ''}. Asking Claude ({args.mode})...", flush=True)

    review = ask_claude(
        os.environ.get("CLAUDE_API_URL", "http://localhost:8080"),
        preset, diff, os.environ.get("CLAUDE_API_TOKEN"), args.timeout,
    )
    note = "\n\n> Note: the diff was too large and was cut off; only the first part was reviewed." if truncated else ""
    body = f"{marker}\n## {heading}\n\n{review}{note}\n\n<sub>Claude Code in Docker, `{args.head[:12]}`</sub>"

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as fh:
            fh.write(body + "\n")

    if args.dry_run:
        print(body)
        return 0

    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    pr_number = os.environ.get("PR_NUMBER")
    if not (token and repo and pr_number):
        print("GITHUB_TOKEN, GITHUB_REPOSITORY and PR_NUMBER are needed to comment (or use --dry-run).", file=sys.stderr)
        return 2
    print(f"Review posted: {post_or_update_comment(repo, pr_number, token, body, marker)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
