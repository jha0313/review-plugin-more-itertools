"""리뷰 스키마와 Markdown 머리말을 한곳에서 정의해요."""
import html
import re

COLORS = {"green": "🟢", "orange": "🟠", "red": "🔴"}
TIERS = {"low": "green", "medium": "orange", "high": "red"}
SEVERITY = {"blocking": "🔴 막음", "advice": "🟠 고치면 좋아요", "nit": "⚪ 사소", "fyi": "⚪ 참고"}
SEVERITY_EN = dict(zip(SEVERITY, ("🔴 Blocking", "🟠 Suggestion", "⚪ Nit", "⚪ FYI")))
AXES = {
    "intent": ("분명하고 맞아요", "의도가 불명확해요", "설명과 diff가 어긋나요"),
    "architecture": ("구조에 맞아요", "구조 확인이 필요해요", "기존 구조를 깨요"),
    "tests": ("변경 동작을 확인해요", "검증 범위 확인이 필요해요", "테스트 회귀가 있어요"),
}
AXES_EN = {
    "intent": ("Clear and aligned", "Unclear intent", "Description and diff disagree"),
    "architecture": ("Fits the architecture", "Architecture needs checking", "Breaks the architecture"),
    "tests": ("Covers the change", "Test coverage needs checking", "Test regression"),
}

STR = {"type": "string"}


def object_schema(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def enum(*values):
    return {"type": "string", "enum": list(values)}


ASSESSMENTS = object_schema({
    axis: object_schema({"grade": enum(*COLORS), "why": STR}) for axis in AXES
})
SEVERITY_SCHEMA = enum(*SEVERITY)


def validate(value, schema, path="review"):
    kind = schema["type"]
    expected = {"object": dict, "array": list, "string": str, "integer": int}[kind]
    if type(value) is not expected or ("enum" in schema and value not in schema["enum"]) or (
        kind == "string" and not value.strip()
    ):
        raise ValueError(f"{path}의 형식이나 값이 올바르지 않아요")
    if kind == "object":
        props = schema["properties"]
        if set(value) != set(props):
            raise ValueError(f"{path}의 필수 필드나 허용 필드를 확인해 주세요")
        for key, item in value.items():
            validate(item, props[key], f"{path}.{key}")
    elif kind == "array":
        for index, item in enumerate(value):
            validate(item, schema["items"], f"{path}[{index}]")


def review_grade(review):
    assessments = review.get("assessments")
    if "assessments" in review:
        validate(assessments, ASSESSMENTS, "assessments")
    for finding in review.get("findings", []):
        validate(finding.get("severity"), SEVERITY_SCHEMA, "findings.severity")
    if review.get("verdict") in ("request_changes", "design_wrong") or any(
        finding.get("severity") == "blocking" for finding in review.get("findings", [])
    ):
        return "red"
    needs_attention = any(f["severity"] == "advice" for f in review.get("findings", []))
    default = "orange" if assessments is None or review.get("verdict") == "cannot_review" or needs_attention else "green"
    return worst(default, *(item["grade"] for item in (assessments or {}).values()))


def worst(*grades):
    return max(grades, key=tuple(COLORS).index)


def cell(value):
    value = html.escape(" ".join(str(value).split()), quote=False)
    return re.sub(r"([\\`*_{}\[\]()#!|~])", r"\\\1", value).replace("@", "＠")


def details(label, lines):
    if not lines:
        return []
    return ["", "<details>", f"<summary>{label}</summary>", "", *lines, "", "</details>"]


def ci_state(rollup):
    """green only when every check finished as success/neutral/skipped and at least one succeeded."""
    if not rollup:
        return "none"
    st = [((c.get("conclusion") or c.get("state") or "") if (c.get("status") or "COMPLETED").upper() == "COMPLETED" else "PENDING").upper() for c in rollup]
    if any(s in ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE") for s in st):
        return "red"
    if all(s in ("SUCCESS", "NEUTRAL", "SKIPPED") for s in st) and "SUCCESS" in st:
        return "green"
    return "pending"


def overview(risk, review, ci, tests, *, lang="ko", eligible=True, hold=None):
    en = lang == "en"
    tier, score = TIERS[risk["tier"]], risk["score"]
    overall = worst(tier, review_grade(review))
    findings = [f for f in review.get("findings", []) if f.get("line") and (f.get("file") or f.get("path"))]
    counts = {sev: sum(f["severity"] == sev for f in findings) for sev in SEVERITY}
    nonblocking = sum(f["severity"] != "blocking" for f in review.get("findings", []))
    if overall == "red":
        status = "Merge blocked" if en else "머지를 막아요"
    elif hold:
        status = hold
    elif not eligible:
        status = "Local review" if en else "로컬 리뷰예요"
    elif ci == "green":
        status = (f"Can merge ({nonblocking} minor observations left as comments)" if en else
                  f"머지해도 돼요(사소한 지적 {nonblocking}개는 코멘트로 남김)")
    else:
        status = "Merge after CI passes" if en else "CI가 통과하면 머지해도 돼요"
    risk_label = risk["tier"] if en else {"low": "낮음", "medium": "중간", "high": "높음"}[risk["tier"]]
    out = [f"**{COLORS[overall]} {'Overall' if en else '전체 판정'} · {score}{'' if en else '점'} · {status}**", "",
           "| Item | Result |" if en else "| 항목 | 판정 |", "|---|---|",
           f"| {'Risk score' if en else '위험 점수'} | {COLORS[tier]} {score}{'' if en else '점'} · {risk_label} |"]
    titles = {"intent": ("Intent", "의도"), "architecture": ("Architecture", "아키텍처"), "tests": ("Tests", "테스트")}
    for axis, label_pair in titles.items():
        title = label_pair[0 if en else 1]
        item = (review.get("assessments") or {}).get(axis)
        value = "🟠 Unassessed" if en else "🟠 미평가"
        if item:
            label = (AXES_EN if en else AXES)[axis][tuple(COLORS).index(item["grade"])]
            words = item["why"].split()
            reason = " ".join(words)
            if len(reason) > 120:
                reason = reason[:117] + "…"
            value = f"{COLORS[item['grade']]} {label} · {cell(reason)}"
        if axis == "tests":
            value = f"{tests} · {value}" if item else tests
        out.append(f"| {title} | {value} |")
    out.append(f"| {'Inline findings' if en else '인라인 지적'} | 🔴 {counts['blocking']} · 🟠 {counts['advice']} · ⚪ {counts['nit'] + counts['fyi']} |")
    return out
