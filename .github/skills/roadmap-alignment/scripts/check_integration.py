"""Report GitHub PR integration ancestry without changing the repository."""

import json
import subprocess
import sys
from urllib.parse import quote


def gh_json(*args):
    result = subprocess.run(
        ["gh", *args], capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "gh command failed")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GitHub CLI returned invalid JSON") from exc


def audit(repo, default_branch, branch_sha, open_pulls, closed_pulls, compare):
    """Build a snapshot using a callback that compares a merge SHA to branch_sha."""
    open_intermediate = []
    for pr in open_pulls:
        base = pr["base"]["ref"]
        if base == default_branch:
            continue
        bridges = [
            {"number": candidate["number"], "url": candidate["html_url"]}
            for candidate in open_pulls
            if candidate["base"]["ref"] == default_branch
            and candidate["head"]["ref"] == base
            and (candidate["head"]["repo"] or {}).get("full_name") == repo
        ]
        open_intermediate.append({
            "number": pr["number"], "url": pr["html_url"], "base": base,
            "head": pr["head"]["ref"], "open_bridges": bridges,
        })

    merged_intermediate = []
    for pr in closed_pulls:
        if not pr["merged_at"] or pr["base"]["ref"] == default_branch:
            continue
        merge_sha = pr["merge_commit_sha"]
        entry = {
            "number": pr["number"], "url": pr["html_url"],
            "base": pr["base"]["ref"], "merge_sha": merge_sha,
        }
        if not merge_sha:
            entry.update(status="unknown", detail="Merge commit SHA is unavailable")
        else:
            try:
                status = compare(branch_sha, merge_sha)
                if status in ("behind", "identical"):
                    entry["status"] = "integrated_by_ancestry"
                elif status in ("ahead", "diverged"):
                    entry["status"] = "not_proven"
                else:
                    entry.update(status="unknown", detail="Unexpected comparison status: " + str(status))
            except RuntimeError as exc:
                entry.update(status="unknown", detail=str(exc))
        merged_intermediate.append(entry)
    return {
        "repository": repo,
        "default_branch": default_branch,
        "default_branch_sha": branch_sha,
        "open_intermediate_prs": open_intermediate,
        "merged_intermediate_prs": merged_intermediate,
    }


def pull_pages(repo, state):
    pages = gh_json("api", "--paginate", "--slurp",
                    f"repos/{repo}/pulls?state={state}&per_page=100")
    return [pr for page in pages for pr in page]


def main():
    info = gh_json("repo", "view", "--json", "nameWithOwner,defaultBranchRef")
    repo = info["nameWithOwner"]
    branch = info["defaultBranchRef"]["name"]
    branch_endpoint = f"repos/{repo}/branches/{quote(branch, safe='')}"
    sha = gh_json("api", branch_endpoint)["commit"]["sha"]
    open_pulls = pull_pages(repo, "open")
    closed_pulls = pull_pages(repo, "closed")

    def compare(base, head):
        return gh_json("api", f"repos/{repo}/compare/{base}...{head}")["status"]

    result = audit(repo, branch, sha, open_pulls, closed_pulls, compare)
    current_sha = gh_json("api", branch_endpoint)["commit"]["sha"]
    result["default_branch_changed_during_audit"] = current_sha != sha
    result["default_branch_sha_at_end"] = current_sha
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, KeyError, TypeError) as exc:
        print(f"Integration audit failed: {exc}", file=sys.stderr)
        sys.exit(1)
