"""시험 diff에서 한 줄로 확인할 수 있는 삭제와 매개변수 개수 감소만 기록한다."""
import ast
import json
import re


def identify(text):
    """한 줄짜리 구문만 판별한다. 원문과 실제 입력 값은 반환하지 않는다."""
    text = text.strip()
    try:
        if text.startswith("@"):
            call = ast.parse(text[1:], mode="eval").body
            if (isinstance(call, ast.Call) and ast.unparse(call.func) == "pytest.mark.parametrize"
                    and len(call.args) == 2 and not call.keywords):
                key, values = call.args
                allowed = (ast.Constant, ast.List, ast.Tuple, ast.Load, ast.UnaryOp, ast.UAdd, ast.USub)
                if (isinstance(key, ast.Constant) and type(key.value) is str
                        and isinstance(values, (ast.List, ast.Tuple))
                        and all(isinstance(n, allowed) for n in ast.walk(values))):
                    return "parametrize", key.value, len(values.elts)
        elif text.startswith(("def test_", "async def test_", "assert")):
            stmt, = ast.parse(text + (" pass" if text.endswith(":") else "")).body
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return "test", stmt.name, 0
            if isinstance(stmt, ast.Assert):
                return "assert", "", 0
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        pass
    return None


def inspect_patch(path, patch):
    if not re.search(r"(?:^|/)(?:tests?/.*|test_[^/]+|[^/]+_test)\.py$", path):
        return []
    if len(path) > 512 or len(patch) > 40_000 or patch.count("\n") > 1500:
        return []
    facts = []
    for hunk in re.split(r"(?m)^@@ ", patch)[1:]:
        header, _, body = hunk.partition("\n")
        match = re.match(r"-(\d{1,9})(?:,\d+)? \+(\d{1,9})(?:,\d+)? @@", header)
        if not match:
            continue
        left, right = map(int, match.groups())
        old, new = [], []
        for row in body.splitlines():
            side = row[:1]
            if side in ("-", "+") and (item := identify(row[1:])):
                (old if side == "-" else new).append((*item, left if side == "-" else right))
            left += side in (" ", "-")
            right += side in (" ", "+")
        for kind, key, count, line in old:
            matches = [r for r in new if r[:2] == (kind, key)]
            if kind == "parametrize":
                if len(matches) == 1 and sum(r[0] == kind for r in old) == sum(r[0] == kind for r in new) == 1:
                    _, _, size, pos = matches[0]
                    if size < count:
                        facts.append(dict(path=path, side="RIGHT", line=pos, kind="parametrize_count_decreased",
                                          old=count, new=size))
            elif not matches:
                facts.append(dict(path=path, side="LEFT", line=line, kind=kind + "_removed"))
    return facts if len(facts) <= 30 and len(json.dumps(facts)) <= 8000 else []


def inspect_files(patches):
    facts = []
    for row in patches:
        items = inspect_patch(row["path"], row.get("patch") or "")
        if items and (len(facts) + len(items) > 50 or len(json.dumps(facts + items)) > 8000):
            break
        facts.extend(items)
    return facts
