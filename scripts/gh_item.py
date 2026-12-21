"""Project-scoped GitHub Issues, PRs, and Releases CLI helper.

Uses the repository's existing Git Credential Manager login (`git credential fill`)
so agents can invoke a single prefix-matchable command without inline scripts,
PowerShell variables, or command chaining:

    .venv/Scripts/python.exe scripts/gh_item.py issue create --title '...' --body-file ...
    .venv/Scripts/python.exe scripts/gh_item.py pr create --title '...' --body-file ...
    .venv/Scripts/python.exe scripts/gh_item.py release create v1.0.3 --notes-file ...
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
API_BASE = "https://api.github.com"
UPLOAD_BASE = "https://uploads.github.com"


def _run_git(args: list[str], stdin_text: str | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        input=stdin_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        err = result.stderr.strip() or f"git {' '.join(args)} failed"
        raise RuntimeError(err)
    return result.stdout


def get_origin_repo() -> tuple[str, str]:
    url = _run_git(["remote", "get-url", "origin"]).strip()
    match = re.search(r"github\.com[:/](?P<owner>[^/]+)/(?P<repo>[^/\s]+?)(?:\.git)?$", url)
    if not match:
        raise RuntimeError(f"Origin remote is not a GitHub URL: {url}")
    return match.group("owner"), match.group("repo")


def get_current_branch() -> str:
    return _run_git(["rev-parse", "--abbrev-ref", "HEAD"]).strip()


def get_github_token() -> str:
    env_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if env_token:
        return env_token.strip()

    out = _run_git(["credential", "fill"], stdin_text="protocol=https\nhost=github.com\n\n")
    for line in out.splitlines():
        if line.startswith("password="):
            token = line.partition("=")[2].strip()
            if token:
                return token
    raise RuntimeError("No GitHub token returned by Git Credential Manager.")


def read_text_option(inline_text: str | None, file_path: str | None) -> str | None:
    if inline_text is not None and file_path is not None:
        raise ValueError("Specify either inline text or file path, not both.")
    if file_path is not None:
        return Path(file_path).read_text(encoding="utf-8")
    return inline_text


def github_request(
    method: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
    raw_body: bytes | None = None,
    content_type: str = "application/json",
    timeout: int = 60,
) -> Any:
    data: bytes | None = raw_body
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url=url, data=data, method=method)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "JeffAutomation-gh-item")
    if data is not None:
        req.add_header("Content-Type", content_type)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API {method} {url} failed ({exc.code}): {detail}") from exc


def cmd_issue(args: argparse.Namespace, owner: str, repo: str, dry_run: bool) -> int:
    base_url = f"{API_BASE}/repos/{owner}/{repo}/issues"

    if args.issue_action == "list":
        if dry_run:
            query = urllib.parse.urlencode({"state": args.state, "per_page": 100})
            print(f"DRY-RUN: GET {base_url}?{query}")
            return 0
        token = get_github_token()
        issues: list[dict[str, Any]] = []
        page = 1
        while len(issues) < args.limit:
            query = urllib.parse.urlencode(
                {"state": args.state, "per_page": 100, "page": page}
            )
            batch = github_request("GET", f"{base_url}?{query}", token)
            if not batch:
                break
            issues.extend(item for item in batch if "pull_request" not in item)
            if len(batch) < 100:
                break
            page += 1
        for item in issues[: args.limit]:
            print(f"#{item['number']} [{item['state']}] {item['title']}")
        if not issues:
            print("No matching issues.")
        return 0

    if args.issue_action == "create":
        body = read_text_option(args.body, args.body_file)
        payload: dict[str, Any] = {"title": args.title}
        if body is not None:
            payload["body"] = body
        if args.label:
            labels = [lbl.strip() for raw in args.label for lbl in raw.split(",") if lbl.strip()]
            if labels:
                payload["labels"] = labels
        if dry_run:
            print(f"DRY-RUN: POST {base_url} title={args.title!r}")
            return 0
        token = get_github_token()
        created = github_request("POST", base_url, token, payload=payload)
        print(f"#{created['number']} {created['html_url']}")
        return 0

    if args.issue_action == "comment":
        body = read_text_option(args.body, args.body_file)
        if not body:
            raise ValueError("Comment body is required (--body or --body-file).")
        url = f"{base_url}/{args.number}/comments"
        if dry_run:
            print(f"DRY-RUN: POST {url}")
            return 0
        token = get_github_token()
        created = github_request("POST", url, token, payload={"body": body})
        print(created["html_url"])
        return 0

    if args.issue_action == "close":
        comment = read_text_option(args.comment, args.comment_file)
        issue_url = f"{base_url}/{args.number}"
        if dry_run:
            print(f"DRY-RUN: PATCH {issue_url} state=closed")
            return 0
        token = get_github_token()
        if comment:
            github_request("POST", f"{issue_url}/comments", token, payload={"body": comment})
        updated = github_request("PATCH", issue_url, token, payload={"state": "closed"})
        print(f"#{updated['number']} [{updated['state']}] {updated['html_url']}")
        return 0

    raise ValueError(f"Unsupported issue action: {args.issue_action}")


def cmd_pr(args: argparse.Namespace, owner: str, repo: str, dry_run: bool) -> int:
    if args.pr_action != "create":
        raise ValueError(f"Unsupported pr action: {args.pr_action}")

    head = args.head or get_current_branch()
    body = read_text_option(args.body, args.body_file)
    url = f"{API_BASE}/repos/{owner}/{repo}/pulls"
    payload: dict[str, Any] = {
        "title": args.title,
        "head": head,
        "base": args.base,
        "draft": bool(args.draft),
    }
    if body is not None:
        payload["body"] = body

    if dry_run:
        print(f"DRY-RUN: POST {url} head={head!r} base={args.base!r} title={args.title!r}")
        return 0

    token = get_github_token()
    created = github_request("POST", url, token, payload=payload)
    print(f"#{created['number']} {created['html_url']}")
    return 0


def cmd_release(args: argparse.Namespace, owner: str, repo: str, dry_run: bool) -> int:
    if args.release_action != "create":
        raise ValueError(f"Unsupported release action: {args.release_action}")

    notes = read_text_option(args.notes, args.notes_file)
    asset_paths = [Path(p) for p in args.assets]
    for path in asset_paths:
        if not path.is_file():
            raise FileNotFoundError(f"Release asset not found: {path}")

    url = f"{API_BASE}/repos/{owner}/{repo}/releases"
    payload: dict[str, Any] = {
        "tag_name": args.tag,
        "name": args.title or args.tag,
        "draft": bool(args.draft),
        "prerelease": bool(args.prerelease),
        "generate_release_notes": bool(args.generate_notes),
    }
    if notes is not None:
        payload["body"] = notes
    if args.target:
        payload["target_commitish"] = args.target

    if dry_run:
        names = [p.name for p in asset_paths]
        print(f"DRY-RUN: POST {url} tag={args.tag!r} assets={names}")
        return 0

    token = get_github_token()
    try:
        release = github_request("POST", url, token, payload=payload)
    except RuntimeError as exc:
        if "already_exists" not in str(exc):
            raise
        safe_tag = urllib.parse.quote(args.tag, safe="")
        by_tag_url = f"{API_BASE}/repos/{owner}/{repo}/releases/tags/{safe_tag}"
        release = github_request("GET", by_tag_url, token)
    release_id = release["id"]

    existing_assets = {a["name"]: a["id"] for a in release.get("assets", [])}
    for asset in asset_paths:
        if asset.name in existing_assets:
            aid = existing_assets[asset.name]
            del_url = f"{API_BASE}/repos/{owner}/{repo}/releases/assets/{aid}"
            github_request("DELETE", del_url, token)
        mime, _ = mimetypes.guess_type(asset.name)
        ctype = mime or "application/octet-stream"
        query = urllib.parse.urlencode({"name": asset.name})
        upload_url = f"{UPLOAD_BASE}/repos/{owner}/{repo}/releases/{release_id}/assets?{query}"
        uploaded = github_request(
            "POST",
            upload_url,
            token,
            raw_body=asset.read_bytes(),
            content_type=ctype,
            timeout=300,
        )
        print(f"Uploaded asset: {uploaded['name']} ({uploaded['browser_download_url']})")

    print(f"{release['tag_name']} {release['html_url']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gh_item.py",
        description="Create and manage GitHub Issues, PRs, and Releases for this repository.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate arguments and print the target GitHub API call without mutating state.",
    )

    subparsers = parser.add_subparsers(dest="resource", required=True)

    # issue
    issue_parser = subparsers.add_parser("issue", help="Manage GitHub issues.")
    issue_sub = issue_parser.add_subparsers(dest="issue_action", required=True)

    issue_list = issue_sub.add_parser("list", help="List issues.")
    issue_list.add_argument("--state", choices=["open", "closed", "all"], default="open")
    issue_list.add_argument("--limit", type=int, default=20)
    issue_list.add_argument("--dry-run", action="store_true", dest="sub_dry_run")

    issue_create = issue_sub.add_parser("create", help="Create a new issue.")
    issue_create.add_argument("--title", required=True)
    issue_create.add_argument("--body")
    issue_create.add_argument("--body-file")
    issue_create.add_argument("-l", "--label", action="append")
    issue_create.add_argument("--dry-run", action="store_true", dest="sub_dry_run")

    issue_comment = issue_sub.add_parser("comment", help="Add a comment to an issue.")
    issue_comment.add_argument("number", type=int)
    issue_comment.add_argument("--body")
    issue_comment.add_argument("--body-file")
    issue_comment.add_argument("--dry-run", action="store_true", dest="sub_dry_run")

    issue_close = issue_sub.add_parser("close", help="Close an issue.")
    issue_close.add_argument("number", type=int)
    issue_close.add_argument("--comment")
    issue_close.add_argument("--comment-file")
    issue_close.add_argument("--dry-run", action="store_true", dest="sub_dry_run")

    # pr
    pr_parser = subparsers.add_parser("pr", help="Manage GitHub pull requests.")
    pr_sub = pr_parser.add_subparsers(dest="pr_action", required=True)

    pr_create = pr_sub.add_parser("create", help="Create a pull request.")
    pr_create.add_argument("--title", required=True)
    pr_create.add_argument("--body")
    pr_create.add_argument("--body-file")
    pr_create.add_argument("--head")
    pr_create.add_argument("--base", default="main")
    pr_create.add_argument("--draft", action="store_true")
    pr_create.add_argument("--dry-run", action="store_true", dest="sub_dry_run")

    # release
    rel_parser = subparsers.add_parser("release", help="Manage GitHub releases.")
    rel_sub = rel_parser.add_subparsers(dest="release_action", required=True)

    rel_create = rel_sub.add_parser("create", help="Create a release and upload optional assets.")
    rel_create.add_argument("tag")
    rel_create.add_argument("assets", nargs="*")
    rel_create.add_argument("--title")
    rel_create.add_argument("--notes")
    rel_create.add_argument("--notes-file")
    rel_create.add_argument("--target")
    rel_create.add_argument("--draft", action="store_true")
    rel_create.add_argument("--prerelease", action="store_true")
    rel_create.add_argument("--generate-notes", action="store_true")
    rel_create.add_argument("--dry-run", action="store_true", dest="sub_dry_run")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dry_run = bool(getattr(args, "dry_run", False) or getattr(args, "sub_dry_run", False))

    try:
        owner, repo = get_origin_repo()
        if args.resource == "issue":
            return cmd_issue(args, owner, repo, dry_run)
        if args.resource == "pr":
            return cmd_pr(args, owner, repo, dry_run)
        if args.resource == "release":
            return cmd_release(args, owner, repo, dry_run)
        raise ValueError(f"Unknown resource: {args.resource}")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
