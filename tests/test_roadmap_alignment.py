import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


SCRIPT = (Path(__file__).resolve().parents[1] / ".github" / "skills" /
          "roadmap-alignment" / "scripts" / "check_integration.py")
spec = importlib.util.spec_from_file_location("check_integration", SCRIPT)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def pull(number, base, head, *, merged=None, sha=None, repo="owner/project"):
    return {
        "number": number,
        "html_url": f"https://github.com/owner/project/pull/{number}",
        "base": {"ref": base},
        "head": {"ref": head, "repo": {"full_name": repo} if repo else None},
        "merged_at": merged,
        "merge_commit_sha": sha,
    }


class RoadmapAlignmentTests(unittest.TestCase):
    def test_pull_pages_combines_paginated_results(self):
        with patch.object(checker, "gh_json", return_value=[[{"number": 1}], [{"number": 2}]]):
            self.assertEqual(checker.pull_pages("owner/project", "closed"),
                             [{"number": 1}, {"number": 2}])

    def test_intermediate_merges_distinguish_ancestry_and_unknown(self):
        closed = [
            pull(1, "feature", "one", merged="date", sha="reachable"),
            pull(2, "feature", "two", merged="date", sha="diverged"),
            pull(3, "feature", "three", merged="date", sha="unavailable"),
            pull(4, "feature", "four", merged="date"),
            pull(5, "feature", "closed"),
            pull(6, "main", "merged", merged="date", sha="main-merge"),
        ]

        def compare(base, sha):
            self.assertEqual(base, "snapshot")
            if sha == "unavailable":
                raise RuntimeError("comparison unavailable")
            return {"reachable": "behind", "diverged": "diverged"}[sha]

        result = checker.audit("owner/project", "main", "snapshot", [], closed, compare)
        entries = result["merged_intermediate_prs"]
        self.assertEqual([item["number"] for item in entries], [1, 2, 3, 4])
        self.assertEqual([item["status"] for item in entries],
                         ["integrated_by_ancestry", "not_proven", "unknown", "unknown"])
        self.assertIn("comparison unavailable", entries[2]["detail"])

    def test_bridge_requires_open_pr_from_same_repository(self):
        open_pulls = [
            pull(1, "feature", "child"),
            pull(2, "main", "feature"),
            pull(3, "main", "feature", repo="fork/project"),
            pull(4, "main", "feature", repo=None),
        ]
        result = checker.audit("owner/project", "main", "snapshot", open_pulls, [], None)
        self.assertEqual(len(result["open_intermediate_prs"]), 1)
        self.assertEqual([p["number"] for p in result["open_intermediate_prs"][0]["open_bridges"]], [2])


if __name__ == "__main__":
    unittest.main()
