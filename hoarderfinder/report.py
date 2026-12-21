"""Static, navigable HTML report."""
from __future__ import annotations

import html
import os
import time
import fnmatch
from collections import defaultdict

from .cli_common import human
from .schema import DIR, FILE, F_ARTIFACT


def build_usage(result, *, excludes=(), now=None) -> dict:
    """Summarize inventoried bytes, including opaque artifact directories, without classification."""
    now = time.time() if now is None else now
    records = {}
    for r in result.records:
        if r.kind != FILE and not (r.kind == DIR and F_ARTIFACT in r.flags):
            continue
        if any(fnmatch.fnmatch(r.path, pattern) for pattern in excludes):
            continue
        records.setdefault(os.path.normcase(os.path.normpath(r.path)), r)

    artifacts = {p for p, r in records.items() if r.kind == DIR}
    groups = {"folders": {}, "types": {}, "ages": {}}
    total_bytes = count = 0
    for path, r in records.items():
        parent = os.path.dirname(path)
        ancestor = parent
        while ancestor and ancestor != os.path.dirname(ancestor) and ancestor not in artifacts:
            ancestor = os.path.dirname(ancestor)
        if ancestor in artifacts:
            continue
        if r.kind == DIR:
            folder, file_type, age = r.path, "(artifact directory)", "unknown"
        else:
            folder = os.path.dirname(r.path) or "."
            file_type = os.path.splitext(r.path)[1].lower() or "(no extension)"
            days = (now - r.mtime) / 86400
            age = ("unknown" if r.mtime <= 0 else
                   "0-29 days" if days < 30 else "30-179 days" if days < 180 else
                   "180-364 days" if days < 365 else "365+ days")
        for name, key in (("folders", folder), ("types", file_type), ("ages", age)):
            entry = groups[name].setdefault(key, {"count": 0, "bytes": 0})
            entry["count"] += 1
            entry["bytes"] += r.size
        count += 1
        total_bytes += r.size
    return {"status": result.status, "count": count, "bytes": total_bytes, **groups}


def build_html(items) -> str:
    groups = defaultdict(list)
    for i in items:
        groups[i.category].append(i)
    out = ["<!doctype html><meta charset=utf-8><title>HoarderFinder</title>",
           "<style>body{font:14px sans-serif;margin:2em}summary{cursor:pointer;font-weight:bold;margin:.4em 0}"
           "td{padding:2px 10px}.review{color:#b60}.safe{color:#070}</style>",
           f"<h1>HoarderFinder</h1><p>{len(items)} items, {human(sum(i.size for i in items))} recoverable.</p>"]
    for cat, its in sorted(groups.items(), key=lambda kv: -sum(i.size for i in kv[1])):
        out.append(f"<details><summary>{html.escape(cat)} — {len(its)} items, "
                   f"{human(sum(i.size for i in its))}</summary><table>")
        for i in its:
            d = html.escape(os.path.dirname(i.path))
            admin_badge = "🔒 admin" if i.needs_admin else ""
            out.append(f"<tr><td align=right>{human(i.size)}</td><td class={i.safety}>{i.safety} {i.score}/100</td>"
                       f"<td>{html.escape(os.path.basename(i.path))}</td><td><small>{d}</small></td>"
                       f"<td><small>{html.escape(i.reason)}</small></td>"
                       f"<td><small>{html.escape('; '.join(i.hints))}</small></td><td>{admin_badge}</td></tr>")
        out.append("</table></details>")
    return "\n".join(out)
