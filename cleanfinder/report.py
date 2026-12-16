"""Static, navigable HTML report."""
from __future__ import annotations

import html
import os
from collections import defaultdict

from .cli import human


def build_html(items) -> str:
    groups = defaultdict(list)
    for i in items:
        groups[i.category].append(i)
    out = ["<!doctype html><meta charset=utf-8><title>CleanFinder</title>",
           "<style>body{font:14px sans-serif;margin:2em}summary{cursor:pointer;font-weight:bold;margin:.4em 0}"
           "td{padding:2px 10px}.review{color:#b60}.safe{color:#070}</style>",
           f"<h1>CleanFinder</h1><p>{len(items)} elementi, {human(sum(i.size for i in items))} recuperabili.</p>"]
    for cat, its in sorted(groups.items(), key=lambda kv: -sum(i.size for i in kv[1])):
        out.append(f"<details><summary>{html.escape(cat)} — {len(its)} elementi, "
                   f"{human(sum(i.size for i in its))}</summary><table>")
        for i in its:
            d = html.escape(os.path.dirname(i.path))
            out.append(f"<tr><td align=right>{human(i.size)}</td><td class={i.safety}>{i.safety} {i.score}/100</td>"
                       f"<td>{html.escape(os.path.basename(i.path))}</td><td><small>{d}</small></td>"
                       f"<td><small>{html.escape(i.reason)}</small></td>"
                       f"<td><small>{html.escape('; '.join(i.hints))}</small></td><td>{"🔒 admin" if i.needs_admin else ""}</td></tr>")
        out.append("</table></details>")
    return "\n".join(out)
