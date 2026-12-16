"""TOML configuration: roots, excludes, thresholds, rules and throttling."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from .rules import REVIEW, SAFE, CustomRule, RuleConfig


class ConfigError(ValueError):
    pass


@dataclass
class Config:
    roots: list = field(default_factory=list)
    excludes: list = field(default_factory=list)
    rules: RuleConfig = field(default_factory=RuleConfig)
    max_files_per_sec: Optional[float] = None
    max_mb_per_sec: Optional[float] = None


def home_dir() -> Path:
    return Path(os.environ.get("HOARDERFINDER_HOME", Path.home() / ".hoarderfinder"))


def default_config_path() -> Path:
    return home_dir() / "config.toml"


# ---- TOML parsing -------------------------------------------------------------------------
# tomllib exists on 3.11+; on older Pythons we use tomli if present, else the subset parser below.

def loads(text: str) -> dict:
    try:
        import tomllib
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"invalid TOML: {e}") from e
    except ImportError:
        pass
    try:
        import tomli
        try:
            return tomli.loads(text)
        except tomli.TOMLDecodeError as e:
            raise ConfigError(f"invalid TOML: {e}") from e
    except ImportError:
        return parse_toml_subset(text)


_KEY = re.compile(r'^\s*([A-Za-z0-9_\-]+|"[^"]*")\s*=\s*(.*)$')


def _split_array_items(s: str) -> list:
    items, buf, quote, depth = [], "", None, 0
    i = 0
    while i < len(s):
        c = s[i]
        if quote:
            buf += c
            if c == "\\" and quote == '"' and i + 1 < len(s):
                buf += s[i + 1]
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote = c
            buf += c
        elif c == "[":
            depth += 1
            buf += c
        elif c == "]":
            depth -= 1
            buf += c
        elif c == "," and depth == 0:
            items.append(buf)
            buf = ""
        else:
            buf += c
        i += 1
    if buf.strip():
        items.append(buf)
    return items


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}


def _unescape(m) -> str:
    c = m.group(1)
    return chr(int(c[1:], 16)) if len(c) > 1 else _ESCAPES.get(c, c)


def _parse_value(s: str):
    s = s.strip()
    if s.startswith('"') and s.endswith('"') and len(s) >= 2:
        body = s[1:-1]
        return re.sub(r'\\(u[0-9a-fA-F]{4}|.)', _unescape, body)
    if s.startswith("'") and s.endswith("'") and len(s) >= 2:
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        return [_parse_value(x) for x in _split_array_items(s[1:-1])]
    if s == "true":
        return True
    if s == "false":
        return False
    try:
        return int(s.replace("_", ""))
    except ValueError:
        pass
    try:
        return float(s.replace("_", ""))
    except ValueError:
        raise ConfigError(f"unsupported TOML value: {s!r}")


def _strip_comment(line: str) -> str:
    quote = None
    for i, c in enumerate(line):
        if quote:
            if c == quote and line[i - 1] != "\\":
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "#":
            return line[:i]
    return line


def parse_toml_subset(text: str) -> dict:
    """Tables, arrays of tables, strings, numbers, booleans and (multi-line) arrays."""
    root: dict = {}
    cur = root
    lines = text.splitlines()
    n = 0
    while n < len(lines):
        line = _strip_comment(lines[n]).strip()
        n += 1
        if not line:
            continue
        if line.startswith("[["):
            if not line.endswith("]]"):
                raise ConfigError(f"line {n}: malformed table header")
            parent = root
            *path, last = [p.strip() for p in line[2:-2].split(".")]
            for p in path:
                parent = parent.setdefault(p, {})
            cur = {}
            parent.setdefault(last, []).append(cur)
        elif line.startswith("["):
            if not line.endswith("]"):
                raise ConfigError(f"line {n}: malformed table header")
            cur = root
            for p in (x.strip() for x in line[1:-1].split(".")):
                cur = cur.setdefault(p, {})
        else:
            m = _KEY.match(line)
            if not m:
                raise ConfigError(f"line {n}: expected key = value")
            key, val = m.group(1).strip('"'), m.group(2).strip()
            while val.startswith("[") and val.count("[") > val.count("]") and n < len(lines):
                val += " " + _strip_comment(lines[n]).strip()
                n += 1
            cur[key] = _parse_value(val)
    return root


# ---- Config loading -----------------------------------------------------------------------

_TOP = {"roots", "excludes", "thresholds", "rules", "artifact_dirs", "custom_rules", "throttle"}
_THRESHOLDS = {"large_mb", "old_days", "log_days", "cache_days", "installer_days"}
_RULES = {"disabled", "duplicates", "temp_extensions", "installer_extensions", "log_extensions",
          "temp_names"}
_CUSTOM = {"name", "category", "reason", "safety", "extensions", "name_glob", "path_glob",
           "min_mb", "min_age_days"}
_THROTTLE = {"max_files_per_sec", "max_mb_per_sec"}


def _check_keys(section: str, d: dict, allowed: set) -> None:
    bad = sorted(set(d) - allowed)
    if bad:
        raise ConfigError(f"unknown key(s) in {section}: {', '.join(bad)} "
                          f"(allowed: {', '.join(sorted(allowed))})")


def _table(d: dict, key: str) -> dict:
    v = d.get(key, {})
    if not isinstance(v, dict):
        raise ConfigError(f"[{key}] must be a table")
    return v


def _str_list(section: str, v) -> list:
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError(f"{section} must be a list of strings")
    return v


def _num(section: str, v, *, minimum: float = 0):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < minimum:
        raise ConfigError(f"{section} must be a number >= {minimum}")
    return v


def _ext_list(section: str, v) -> frozenset:
    return frozenset(("." + e.lstrip(".")).lower() for e in _str_list(section, v))


def from_dict(d: dict) -> Config:
    from .rules import RULES
    _check_keys("config", d, _TOP)
    cfg = Config(roots=[os.path.expanduser(r) for r in _str_list("roots", d.get("roots", []))],
                 excludes=list(_str_list("excludes", d.get("excludes", []))))
    rc = RuleConfig()

    th = _table(d, "thresholds")
    _check_keys("[thresholds]", th, _THRESHOLDS)
    for k, v in th.items():
        setattr(rc, k, _num(f"thresholds.{k}", v))

    ru = _table(d, "rules")
    _check_keys("[rules]", ru, _RULES)
    if "disabled" in ru:
        names = _str_list("rules.disabled", ru["disabled"])
        unknown = sorted(set(names) - set(RULES) - {"duplicates"} - {c.get("name") for c in d.get("custom_rules", [])
                                                                       if isinstance(c, dict)})
        if unknown:
            raise ConfigError(f"unknown rule(s) in rules.disabled: {', '.join(unknown)} "
                              f"(known: {', '.join(list(RULES) + ['duplicates'])})")
        rc.disabled = frozenset(names)
    if "duplicates" in ru:
        if not isinstance(ru["duplicates"], bool):
            raise ConfigError("rules.duplicates must be true or false")
        rc.duplicates = ru["duplicates"]
    for key, attr in (("temp_extensions", "temp_ext"), ("installer_extensions", "installer_ext"),
                      ("log_extensions", "log_ext")):
        if key in ru:
            setattr(rc, attr, _ext_list(f"rules.{key}", ru[key]))
    if "temp_names" in ru:
        rc.temp_names = frozenset(x.lower() for x in _str_list("rules.temp_names", ru["temp_names"]))

    if "artifact_dirs" in d:
        ad = _table(d, "artifact_dirs")
        if not all(isinstance(v, str) for v in ad.values()):
            raise ConfigError("[artifact_dirs] values must be strings (the reason shown)")
        rc.artifact_dirs = dict(ad)

    custom = d.get("custom_rules", [])
    if not isinstance(custom, list) or not all(isinstance(c, dict) for c in custom):
        raise ConfigError("custom_rules must be an array of tables ([[custom_rules]])")
    rules = []
    for c in custom:
        _check_keys("[[custom_rules]]", c, _CUSTOM)
        if not isinstance(c.get("name"), str) or not isinstance(c.get("category"), str):
            raise ConfigError("each [[custom_rules]] needs string 'name' and 'category'")
        safety = c.get("safety", REVIEW)
        if safety not in (SAFE, REVIEW):
            raise ConfigError(f"custom rule {c['name']!r}: safety must be 'safe' or 'review'")
        r = CustomRule(name=c["name"], category=c["category"], safety=safety,
                       reason=c.get("reason", f"Matched rule {c['name']}"),
                       extensions=tuple(_ext_list("extensions", c.get("extensions", []))),
                       name_glob=c.get("name_glob", ""), path_glob=c.get("path_glob", ""),
                       min_mb=_num("min_mb", c["min_mb"]) if "min_mb" in c else None,
                       min_age_days=_num("min_age_days", c["min_age_days"]) if "min_age_days" in c else None)
        if not (r.extensions or r.name_glob or r.path_glob or r.min_mb is not None
                or r.min_age_days is not None):
            raise ConfigError(f"custom rule {r.name!r} needs at least one condition")
        rules.append(r)
    rc.custom = tuple(rules)

    tr = _table(d, "throttle")
    _check_keys("[throttle]", tr, _THROTTLE)
    for k, v in tr.items():
        setattr(cfg, k, _num(f"throttle.{k}", v))
    cfg.rules = rc
    return cfg


def load_config(path=None) -> Config:
    """Load `path`, or the default config file if it exists, or built-in defaults."""
    p = Path(path) if path else default_config_path()
    if not p.is_file():
        if path:
            raise ConfigError(f"config file not found: {p}")
        return Config()
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"cannot read {p}: {e}") from e
    try:
        return from_dict(loads(text))
    except ConfigError as e:
        raise ConfigError(f"{p}: {e}") from e


def with_overrides(rc: RuleConfig, **overrides) -> RuleConfig:
    return replace(rc, **{k: v for k, v in overrides.items() if v is not None})
