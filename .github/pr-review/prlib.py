"""Shared helpers for pr-review-process: globs, config, gh access (read vs write).

GitHub writes go through `gh_write` only. Without apply=True they are recorded, never run.
Set PRR_GH to a fake gh binary in tests.
"""
import json, os, re, subprocess
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)


@lru_cache(maxsize=None)
def _glob_re(glob):
    out, i = "", 0
    while i < len(glob):
        c = glob[i]
        if glob.startswith("**/", i):
            out += "(?:.*/)?"; i += 3; continue
        if glob.startswith("**", i):
            out += ".*"; i += 2; continue
        out += {"*": "[^/]*", "?": "[^/]"}.get(c, re.escape(c)); i += 1
    return re.compile("^" + out + "$")


def match(path, globs):
    return any(_glob_re(g).match(path) for g in globs or [])


def load_config(name_or_path):
    """A .json file path, else config/<name>.json (a same-named folder in the cwd is never taken)."""
    p = name_or_path
    if not (p.endswith(".json") and os.path.isfile(p)):
        p = os.path.join(SKILL, "config", f"{name_or_path}.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def gh_bin():
    return os.environ.get("PRR_GH", "gh")


WRITE_VERBS = {("pr", "merge"), ("pr", "review"), ("pr", "comment"), ("pr", "edit"), ("pr", "close"),
               ("issue", "comment"), ("issue", "create"), ("issue", "edit"), ("label", "create")}


def gh_read(args, timeout=60):
    """Read-only gh call. Refuses anything that looks like a write."""
    if tuple(args[:2]) in WRITE_VERBS or ("api" in args[:1] and any(a in ("-X", "--method") for a in args)
                                           and not _is_get(args)):
        raise RuntimeError(f"gh_read refused a write: {args[:3]}")
    r = subprocess.run([gh_bin(), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:3])} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def _is_get(args):
    for i, a in enumerate(args):
        if a in ("-X", "--method") and i + 1 < len(args):
            return args[i + 1].upper() == "GET"
    return True


def gh_json(args):
    return json.loads(gh_read(args) or "null")


def gh_pages(path):
    """All pages of a list endpoint (gh --paginate prints one JSON array per page; --slurp wraps them)."""
    pages = gh_json(["api", path, "--paginate", "--slurp"]) or []
    return [x for page in pages for x in (page if isinstance(page, list) else [page])]


def gh_write(args, apply=False, log=None, payload=None):
    """The only path to a GitHub write. Dry-run (default) records the command and returns None."""
    line = " ".join([gh_bin() if apply else "gh", *args])
    if log is not None:
        log.append({"cmd": line, "applied": bool(apply)})
    if not apply:
        return None
    r = subprocess.run([gh_bin(), *args], input=None if payload is None else json.dumps(payload),
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gh write failed: {r.stderr.strip()[:300]}")
    return r.stdout


# Same parser as pr-reviewer/scripts/rlib.py (keep the two in step; test_process checks they agree).
PLAN_HEAD = re.compile(r"^#{1,4}\s*(verification|test plan|testing|tests?|how to test|테스트 플랜|테스트|검증|재현|확인한 것|확인)", re.I)
CMD = re.compile(r"`\s*((?:(?:npm|npx|node|pnpm|yarn|python3?|pytest|go|cargo|make|bash|sh|tsx|vitest|uv|bun|deno)\s|\./\S)[^`]*)`")


def plan_commands(body):
    """Backticked commands from the test-plan sections, unchecked template boxes excluded."""
    out, inside = [], False
    for line in (body or "").splitlines():
        if re.match(r"^#{1,4}\s", line):
            inside = bool(PLAN_HEAD.match(line.strip()))
            continue
        if inside and not re.match(r"^\s*[-*]\s*\[ \]", line):
            out += [m.group(1).strip() for m in CMD.finditer(line)]
    return list(dict.fromkeys(out))


def has_test_plan(body):
    """True when a Verification / Test plan section names at least one runnable command."""
    return bool(plan_commands(body))
