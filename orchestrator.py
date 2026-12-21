#!/usr/bin/env python3
"""LangGraph multi-agent orchestrator.

Flow:
    planner -> architect -> ui_designer -> human_approval -> developer -> tester
    developer --[DECISION REQUIRED]--> human_approval -> developer
    tester --FAIL (retry_count < 3)--> developer
    tester --PASS--> hitl_pre_release_gate --approve/reject--> END
                                           --revise--> developer
    tester --FAIL (retries exhausted)--> END

Each role node runs `claude -p` in the project root (so CLAUDE.md is loaded),
feeding prompts/<role>.md plus run context, and parses its docs/ artifact.

Setup:  pip install langgraph
Run:    python orchestrator.py "<기획안 텍스트>"
        python orchestrator.py --plan-file plan.md
        python orchestrator.py                # built-in sample plan
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

try:
    from langgraph.checkpoint.memory import InMemorySaver
except ImportError:  # older langgraph
    from langgraph.checkpoint.memory import MemorySaver as InMemorySaver

# ---------------------------------------------------------------------------
# Contracts — must match prompts/*.md exactly
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
PROMPTS_DIR = ROOT / "prompts"
DOCS_DIR = ROOT / "docs"
LOG_DIR = ROOT / ".orchestrator_logs"

DOC_REQUIREMENTS = "docs/01_requirements.md"
DOC_ARCHITECTURE = "docs/02_architecture.md"
DOC_UI_SPEC = "docs/03_ui_spec.md"
DOC_DEV_LOG = "docs/04_dev_log.md"
DOC_QA_REPORT = "docs/05_qa_report.md"
ALL_DOCS = [DOC_REQUIREMENTS, DOC_ARCHITECTURE, DOC_UI_SPEC, DOC_DEV_LOG, DOC_QA_REPORT]

# Parsing keys
KEY_DOMAIN = "DOMAIN:"
KEY_DECISION = "[DECISION REQUIRED"
KEY_VERDICT = "VERDICT:"
DOMAIN_RE = re.compile(r"^DOMAIN:\s*(.+?)\s*$")
VERDICT_RE = re.compile(r"^VERDICT:\s*(PASS|FAIL)\s*$")
# Matches "[DECISION REQUIRED]", "[DECISION REQUIRED]: 사유", "[DECISION REQUIRED | 도메인: .. | ..]"
DECISION_RE = re.compile(r"\[DECISION REQUIRED(?:\s*\|[^\]]*)?\]")
NEGATED_RE = re.compile(r"^\W*(없음|해당\s*없음|n/?a|none)\b", re.IGNORECASE)

# Template sections that hold HITL items without the marker
SECTION_PLANNER_DECISIONS = "## 5. CEO/CTO 결정 필요 사항"
SECTION_UI_DECISIONS = "## 6. HITL 승인 필요 쟁점"
SECTION_QA_FAILURES = "## 3. 실패 항목"
SECTION_QA_RISKS = "## 4. 리스크 및 미검증 영역"

RELEASE_NOTICE = ("승인 대상: DB 반영 / 배포·실행 / 마케팅·출시 (CLAUDE.md hitl_pre_release_gate). "
                  "오케스트레이터는 승인 후에도 배포·DB 반영·실주문을 직접 실행하지 않고 승인 기록만 남깁니다.")

MAX_RETRIES = 3
RECURSION_LIMIT = 100

# ---------------------------------------------------------------------------
# claude -p role configuration
# ---------------------------------------------------------------------------
READ_TOOLS = ["Read", "Glob", "Grep"]
DOC_TOOLS = READ_TOOLS + ["Write", "Edit"]
DEV_TOOLS = DOC_TOOLS + ["Bash"]
TEST_TOOLS = READ_TOOLS + ["Write", "Bash"]  # no Edit: tester must not patch source
DISALLOWED_TOOLS = [
    "Bash(rm -rf:*)",
    "Bash(rm -r:*)",
    "Bash(git reset --hard:*)",
    "Bash(git clean:*)",
    "Bash(git push:*)",
]

# Model per role (`claude -p --model`): Opus for judgment-heavy design, Sonnet for
# implementation/verification. Override per role with env ORCH_MODEL_<ROLE>
# (e.g. ORCH_MODEL_DEVELOPER=opus); "default" omits --model (CLI's configured model).
# The developer escalates to DEV_ESCALATION_MODEL from QA retry DEV_ESCALATE_AT onward.
DESIGN_MODEL = "opus"
BUILD_MODEL = "sonnet"
DEV_ESCALATION_MODEL = "opus"
DEV_ESCALATE_AT = 2

ROLES: dict[str, dict[str, Any]] = {
    "planner": {"output": DOC_REQUIREMENTS, "tools": DOC_TOOLS, "timeout": 900, "max_turns": 30,
                "model": DESIGN_MODEL, "inputs": []},
    "architect": {"output": DOC_ARCHITECTURE, "tools": DOC_TOOLS, "timeout": 1200, "max_turns": 40,
                  "model": DESIGN_MODEL, "inputs": [DOC_REQUIREMENTS]},
    "ui_designer": {"output": DOC_UI_SPEC, "tools": DOC_TOOLS, "timeout": 1200, "max_turns": 40,
                    "model": DESIGN_MODEL, "inputs": [DOC_REQUIREMENTS, DOC_ARCHITECTURE]},
    "developer": {"output": DOC_DEV_LOG, "tools": DEV_TOOLS, "timeout": 5400, "max_turns": 300,
                  "model": BUILD_MODEL,
                  "inputs": [DOC_REQUIREMENTS, DOC_ARCHITECTURE, DOC_UI_SPEC, DOC_QA_REPORT]},
    "tester": {"output": DOC_QA_REPORT, "tools": TEST_TOOLS, "timeout": 3600, "max_turns": 150,
               "model": BUILD_MODEL, "inputs": [DOC_REQUIREMENTS, DOC_DEV_LOG]},
}


def role_model(role: str, retry: int = 0) -> str:
    env = os.environ.get(f"ORCH_MODEL_{role.upper()}")
    if env:
        return env
    if role == "developer" and retry >= DEV_ESCALATE_AT:
        return DEV_ESCALATION_MODEL
    return ROLES[role]["model"]


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
class DecisionItem(TypedDict):
    id: str
    source: str
    text: str


class DecisionInfo(TypedDict):
    detected: bool
    source: str                 # node that raised the pending items
    items: list[DecisionItem]   # pending, not yet approved
    handled: list[str]          # ids already decided (prevents re-triggering)


class Approval(TypedDict):
    stage: str
    action: Literal["approve", "revise", "reject"]
    feedback: str
    items: list[str]
    at: str


class Status(TypedDict):
    stage: str
    code: str     # ok | decision_required | approved | rejected | passed | retrying | max_retries_exceeded
                  # | release_approved | release_revise | release_rejected | error
    reason: str


class AgentState(TypedDict):
    raw_plan: str
    domain: str
    approvals: list[Approval]
    decision_required: DecisionInfo
    test_verdict: Optional[Literal["PASS", "FAIL"]]
    retry_count: int
    status: Status


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------
class ClaudeCallError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def _status(stage: str, code: str, reason: str = "") -> Status:
    return {"stage": stage, "code": code, "reason": reason}


def _code(state: AgentState) -> str:
    return (state.get("status") or {}).get("code", "")


def _read(rel: str) -> str:
    p = ROOT / rel
    return p.read_text(encoding="utf-8-sig", errors="replace") if p.exists() else ""


def _ensure_fresh(rel: str, since: float) -> None:
    p = ROOT / rel
    if not p.exists():
        raise ClaudeCallError(f"산출물 미생성: {rel}")
    if p.stat().st_mtime < since - 2:
        raise ClaudeCallError(f"산출물이 이번 실행에서 갱신되지 않음: {rel}")


def _tail(text: str, n: int = 1500) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else "…" + text[-n:]


def _meaningful_lines(text: str) -> list[str]:
    """Non-blank lines, ignoring markdown code fences the model may wrap the file in."""
    return [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("```")]


def parse_domain(text: str) -> Optional[str]:
    lines = _meaningful_lines(text)
    if not lines:
        return None
    m = DOMAIN_RE.match(lines[0])
    return m.group(1) if m else None


def parse_verdict(text: str) -> Optional[Literal["PASS", "FAIL"]]:
    lines = _meaningful_lines(text)
    if not lines:
        return None
    m = VERDICT_RE.match(lines[-1])
    return m.group(1) if m else None  # type: ignore[return-value]


def split_section(text: str, heading: str) -> tuple[str, str]:
    """Return (section body incl. heading, text without the section)."""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if l.strip().startswith(heading)), None)
    if start is None:
        return "", text
    end = next((j for j in range(start + 1, len(lines)) if lines[j].startswith("## ")), len(lines))
    section = "\n".join(lines[start:end]).strip()
    rest = "\n".join(lines[:start] + lines[end:])
    return section, rest


def _item(source: str, text: str) -> DecisionItem:
    norm = re.sub(r"\s+", " ", text).strip()
    return {"id": hashlib.sha1(f"{source}:{norm}".encode("utf-8")).hexdigest()[:12],
            "source": source, "text": text.strip()[:3000]}


def extract_decisions(text: str, source: str, *, strict: bool) -> list[DecisionItem]:
    """Collect `[DECISION REQUIRED...]` blocks (marker line + following lines up to a blank/heading).

    strict=True skips references rather than requests: backtick-quoted bare markers
    (e.g. the dev-log template line "`[DECISION REQUIRED]` 발생 내역(해당 시)") and "없음" entries.
    """
    items: list[DecisionItem] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = DECISION_RE.search(lines[i])
        if not m:
            i += 1
            continue
        line = lines[i]
        rest = line[m.end():]
        quoted = line[:m.start()].endswith("`") and rest.startswith("`")
        if quoted:
            rest = rest[1:]
        has_colon = rest.lstrip().startswith((":", "："))
        reason = rest.lstrip(" :：-—`")
        if strict and ((quoted and not has_colon) or NEGATED_RE.match(reason)):
            i += 1
            continue
        block = [line.strip()]
        j = i + 1
        while j < len(lines) and lines[j].strip() and not lines[j].lstrip().startswith("#") \
                and not DECISION_RE.search(lines[j]):
            block.append(lines[j].rstrip())
            j += 1
        items.append(_item(source, "\n".join(block)))
        i = j
    return items


def _section_item(section: str, source: str) -> list[DecisionItem]:
    body = "\n".join(section.splitlines()[1:]).strip()
    if not body or NEGATED_RE.match(body.lstrip("-* ")):
        return []
    return [_item(source, section)]


def _with_pending(state: AgentState, new_items: list[DecisionItem], source: str) -> DecisionInfo:
    dr = state.get("decision_required") or _empty_decisions()
    known = set(dr["handled"]) | {i["id"] for i in dr["items"]}
    added = []
    for it in new_items:
        if it["id"] not in known:
            known.add(it["id"])
            added.append(it)
    items = dr["items"] + added
    return {"detected": bool(items), "source": source if added else dr["source"],
            "items": items, "handled": dr["handled"]}


def _empty_decisions() -> DecisionInfo:
    return {"detected": False, "source": "", "items": [], "handled": []}


# ---------------------------------------------------------------------------
# claude -p
# ---------------------------------------------------------------------------
def _claude_exe() -> str:
    exe = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if not exe:
        raise ClaudeCallError("`claude` CLI를 PATH에서 찾을 수 없습니다 (CLAUDE_BIN 환경변수로 지정 가능)")
    return exe


def _save_log(role: str, cmd: list[str], prompt: str, proc: subprocess.CompletedProcess) -> Path:
    LOG_DIR.mkdir(exist_ok=True)
    path = LOG_DIR / f"{datetime.now():%Y%m%d-%H%M%S}_{role}.json"
    path.write_text(json.dumps({"cmd": cmd, "returncode": proc.returncode, "prompt": prompt,
                                "stdout": proc.stdout, "stderr": proc.stderr},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def run_claude(role: str, prompt: str, retry: int = 0) -> str:
    """Run `claude -p` non-interactively in ROOT. Returns the final result text.

    The prompt goes through stdin rather than argv: Windows caps the command line at
    ~32K chars and `claude.cmd` shims mangle multi-line/quoted arguments.
    """
    cfg = ROLES[role]
    model = role_model(role, retry)
    cmd = [
        _claude_exe(), "-p",
        "--output-format", "json",
        "--permission-mode", "acceptEdits",
        "--max-turns", str(cfg["max_turns"]),
        "--allowedTools", *cfg["tools"],
        "--disallowedTools", *DISALLOWED_TOOLS,
    ]
    if model != "default":
        cmd += ["--model", model]
    log(f"  · {role}: model={model}")
    # Allow launching from inside a Claude Code session.
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    try:
        proc = subprocess.run(cmd, input=prompt, cwd=ROOT, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=cfg["timeout"])
    except subprocess.TimeoutExpired as e:
        raise ClaudeCallError(f"{role}: {cfg['timeout']}초 타임아웃") from e
    except OSError as e:
        raise ClaudeCallError(f"{role}: claude 실행 실패: {e}") from e

    log_path = _save_log(role, cmd, prompt, proc)
    if proc.returncode != 0:
        raise ClaudeCallError(f"{role}: exit {proc.returncode}: {_tail(proc.stderr or proc.stdout)} "
                              f"(로그: {log_path.relative_to(ROOT)})")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return proc.stdout
    if data.get("is_error"):
        raise ClaudeCallError(f"{role}: {data.get('subtype', 'error')}: {_tail(str(data.get('result', '')))} "
                              f"(로그: {log_path.relative_to(ROOT)})")
    if data.get("subtype") and data["subtype"] != "success":
        log(f"  ⚠ {role}: subtype={data['subtype']}")
    if data.get("total_cost_usd") is not None:
        log(f"  $ {role}: {data.get('num_turns')} turns, ${data['total_cost_usd']:.2f} "
            f"({', '.join(data.get('modelUsage', {}))})")
    return str(data.get("result", ""))


def build_prompt(role: str, state: AgentState, extra: str = "") -> str:
    cfg = ROLES[role]
    role_md = (PROMPTS_DIR / f"{role}.md").read_text(encoding="utf-8-sig")
    available = [d for d in cfg["inputs"] if (ROOT / d).exists()]
    approvals = state.get("approvals") or []
    if approvals:
        appr = "\n".join(f"- [{a['stage']}] {a['action']}"
                         + (f" — 지시: {a['feedback']}" if a["feedback"] else "")
                         + "".join(f"\n  - 대상: {t.splitlines()[0][:200]}" for t in a["items"])
                         for a in approvals)
    else:
        appr = "- (아직 없음)"
    return f"""{role_md}

---
# 오케스트레이터 실행 컨텍스트 (비대화형 `claude -p` 실행)
- 판별된 도메인: {state.get('domain') or '(미판별)'}
- 이번 단계에서 읽을 산출물: {', '.join(f'`{d}`' for d in available) or '(없음)'}
- CEO/CTO 승인 내역 및 지시:
{appr}
{extra}
## 이번 호출의 출력 계약
1. 결과를 반드시 `{cfg['output']}` 파일로 저장하라 (위 템플릿 구조 준수).
2. CEO/CTO 결정이 필요한 항목은 `[DECISION REQUIRED]` 마커로 시작하는 줄에 사유와 함께 적어라.
3. 이 실행은 비대화형이다. 사용자에게 질문하지 말고, 파일 저장 후 한 단락 요약만 출력하고 종료하라.
"""


def _run_role(role: str, state: AgentState, extra: str = "") -> str:
    since = time.time()
    log(f"▶ {role}: claude -p 실행 (timeout {ROLES[role]['timeout']}s)")
    result = run_claude(role, build_prompt(role, state, extra))
    _ensure_fresh(ROLES[role]["output"], since)
    log(f"  ✓ {role}: {ROLES[role]['output']} 저장됨")
    return result


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------
def planner(state: AgentState) -> dict:
    try:
        _run_role("planner", state, f"\n## C-레벨 기획안 원문\n{state['raw_plan']}\n")
    except ClaudeCallError as e:
        raise  # leave checkpoint at the previous step so --resume can retry this node
    text = _read(DOC_REQUIREMENTS)
    domain = parse_domain(text)
    if not domain:
        log(f"  ⚠ {DOC_REQUIREMENTS} 첫 줄에서 `{KEY_DOMAIN}`을 찾지 못함 → UNKNOWN")
    section, rest = split_section(text, SECTION_PLANNER_DECISIONS)
    items = _section_item(section, "planner") + extract_decisions(rest, "planner", strict=False)
    return {"domain": domain or "UNKNOWN",
            "decision_required": _with_pending(state, items, "planner"),
            "status": _status("planner", "ok", f"DOMAIN={domain or 'UNKNOWN'}")}


def architect(state: AgentState) -> dict:
    try:
        _run_role("architect", state)
    except ClaudeCallError as e:
        raise  # leave checkpoint at the previous step so --resume can retry this node
    items = extract_decisions(_read(DOC_ARCHITECTURE), "architect", strict=False)
    return {"decision_required": _with_pending(state, items, "architect"),
            "status": _status("architect", "ok", f"결정 항목 {len(items)}건")}


def ui_designer(state: AgentState) -> dict:
    try:
        _run_role("ui_designer", state)
    except ClaudeCallError as e:
        raise  # leave checkpoint at the previous step so --resume can retry this node
    section, rest = split_section(_read(DOC_UI_SPEC), SECTION_UI_DECISIONS)
    items = extract_decisions(rest, "ui_designer", strict=False)
    items += extract_decisions(section, "ui_designer", strict=False) or _section_item(section, "ui_designer")
    return {"decision_required": _with_pending(state, items, "ui_designer"),
            "status": _status("ui_designer", "ok", f"결정 항목 {len(items)}건")}


def human_approval(state: AgentState) -> dict:
    dr = state.get("decision_required") or _empty_decisions()
    stage = "developer_escalation" if dr["source"] == "developer" else "pre_build"
    answer = interrupt({
        "stage": stage,
        "domain": state.get("domain", ""),
        "items": dr["items"],
        "docs": [d for d in ALL_DOCS if (ROOT / d).exists()],
    })
    action = answer.get("action", "reject") if isinstance(answer, dict) else ("approve" if answer else "reject")
    feedback = (answer.get("feedback", "") if isinstance(answer, dict) else "").strip()
    record: Approval = {"stage": stage, "action": action, "feedback": feedback,
                        "items": [i["text"] for i in dr["items"]],
                        "at": datetime.now().isoformat(timespec="seconds")}
    cleared: DecisionInfo = {"detected": False, "source": "", "items": [],
                             "handled": dr["handled"] + [i["id"] for i in dr["items"]]}
    update = {"approvals": [*(state.get("approvals") or []), record], "decision_required": cleared}
    if action == "reject":
        update["status"] = _status("human_approval", "rejected", feedback or "CEO/CTO 거절")
    else:
        update["status"] = _status("human_approval", "approved", f"{stage}: {action}")
    return update


def developer(state: AgentState) -> dict:
    extra = ""
    if state.get("test_verdict") == "FAIL":
        failures, _ = split_section(_read(DOC_QA_REPORT), SECTION_QA_FAILURES)
        extra = (f"\n## QA 재시도 {state.get('retry_count', 0)}/{MAX_RETRIES}\n"
                 f"`{DOC_QA_REPORT}`가 `VERDICT: FAIL`이다. 신규 기능보다 아래 실패 항목을 먼저 수정하고 "
                 f"단위 테스트로 검증하라.\n\n{_tail(failures, 6000) or '(실패 항목 섹션을 찾지 못함 — 리포트 전체를 읽을 것)'}\n")
    extra += ("\n## 이어서 작업하기\n이전 개발 실행이 중단(PC 종료·한도 초과 등)되었을 수 있다. 이미 작성된 소스·테스트가 있으면 "
              "처음부터 다시 만들지 말고, 현재 상태를 빠르게 점검(테스트 실행 등)한 뒤 미완성 부분만 이어서 완성하라.\n")
    since = time.time()
    log(f"▶ developer: claude -p 실행 (retry {state.get('retry_count', 0)}/{MAX_RETRIES})")
    try:
        result = run_claude("developer", build_prompt("developer", state, extra),
                            retry=state.get("retry_count", 0))
    except ClaudeCallError as e:
        raise  # leave checkpoint at the previous step so --resume can retry this node

    log_fresh = (ROOT / DOC_DEV_LOG).exists() and (ROOT / DOC_DEV_LOG).stat().st_mtime >= since - 2
    items = extract_decisions(result, "developer", strict=True)
    if log_fresh:
        items += extract_decisions(_read(DOC_DEV_LOG), "developer", strict=True)
    dr = _with_pending(state, items, "developer")
    new_from_dev = [i for i in dr["items"] if i["source"] == "developer"]
    if new_from_dev:
        log(f"  ⏸ developer: [DECISION REQUIRED] {len(new_from_dev)}건 감지 → human_approval")
        return {"decision_required": dr,
                "status": _status("developer", "decision_required", new_from_dev[0]["text"].splitlines()[0])}
    if not log_fresh:
        raise ClaudeCallError(f"산출물이 이번 실행에서 갱신되지 않음: {DOC_DEV_LOG}")
    log(f"  ✓ developer: {DOC_DEV_LOG} 저장됨")
    return {"decision_required": dr, "status": _status("developer", "ok")}


def tester(state: AgentState) -> dict:
    try:
        _run_role("tester", state)
    except ClaudeCallError as e:
        raise  # leave checkpoint at the previous step so --resume can retry this node
    verdict = parse_verdict(_read(DOC_QA_REPORT))
    retry = state.get("retry_count", 0)
    if verdict == "PASS":
        log("  ✓ tester: VERDICT: PASS")
        return {"test_verdict": "PASS", "status": _status("tester", "passed", "VERDICT: PASS")}
    reason = "VERDICT: FAIL" if verdict == "FAIL" else f"마지막 줄 `{KEY_VERDICT} PASS|FAIL` 파싱 실패 → FAIL 처리"
    if retry < MAX_RETRIES:
        log(f"  ✗ tester: {reason} → developer 재시도 {retry + 1}/{MAX_RETRIES}")
        return {"test_verdict": "FAIL", "retry_count": retry + 1,
                "status": _status("tester", "retrying", reason)}
    log(f"  ✗ tester: {reason} — 최대 재시도({MAX_RETRIES}) 초과로 중단")
    return {"test_verdict": "FAIL",
            "status": _status("tester", "max_retries_exceeded", f"{reason}; 재시도 {retry}/{MAX_RETRIES} 소진")}


def hitl_pre_release_gate(state: AgentState) -> dict:
    """After VERDICT: PASS — CEO/CTO approval for DB 반영 / 배포·실행 / 마케팅·출시."""
    dr = state.get("decision_required") or _empty_decisions()
    qa = _read(DOC_QA_REPORT)
    risks, _ = split_section(qa, SECTION_QA_RISKS)
    items = list(dr["items"]) + _section_item(risks, "tester") + extract_decisions(qa, "tester", strict=True)
    seen: set[str] = set()
    items = [i for i in items if not (i["id"] in seen or seen.add(i["id"]))]
    answer = interrupt({
        "stage": "pre_release",
        "domain": state.get("domain", ""),
        "items": items,
        "docs": [d for d in ALL_DOCS if (ROOT / d).exists()],
        "notice": RELEASE_NOTICE,
    })
    action = answer.get("action", "reject") if isinstance(answer, dict) else ("approve" if answer else "reject")
    feedback = (answer.get("feedback", "") if isinstance(answer, dict) else "").strip()
    record: Approval = {"stage": "pre_release", "action": action, "feedback": feedback,
                        "items": [i["text"] for i in items],
                        "at": datetime.now().isoformat(timespec="seconds")}
    update: dict = {"approvals": [*(state.get("approvals") or []), record],
                    "decision_required": {"detected": False, "source": "", "items": [],
                                          "handled": dr["handled"] + [i["id"] for i in items]}}
    if action == "approve":
        update["status"] = _status("hitl_pre_release_gate", "release_approved", feedback or "릴리스 승인")
    elif action == "revise":
        # Back to developer as a change request, not a QA retry.
        update["test_verdict"] = None
        update["status"] = _status("hitl_pre_release_gate", "release_revise", feedback)
    else:
        update["status"] = _status("hitl_pre_release_gate", "release_rejected", feedback or "릴리스 거절")
    return update


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------
def _next_unless_error(nxt: str):
    def route(state: AgentState) -> str:
        return END if _code(state) == "error" else nxt
    route.__name__ = f"route_to_{nxt}"
    return route


def route_after_approval(state: AgentState) -> str:
    return END if _code(state) == "rejected" else "developer"


def route_after_developer(state: AgentState) -> str:
    code = _code(state)
    if code == "error":
        return END
    return "human_approval" if code == "decision_required" else "tester"


def route_after_tester(state: AgentState) -> str:
    code = _code(state)
    if code == "passed":
        return "hitl_pre_release_gate"
    return "developer" if code == "retrying" else END  # max_retries_exceeded / error


def route_after_release(state: AgentState) -> str:
    return "developer" if _code(state) == "release_revise" else END


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)
    for fn in (planner, architect, ui_designer, human_approval, developer, tester, hitl_pre_release_gate):
        g.add_node(fn.__name__, fn)
    g.add_edge(START, "planner")
    g.add_conditional_edges("planner", _next_unless_error("architect"), ["architect", END])
    g.add_conditional_edges("architect", _next_unless_error("ui_designer"), ["ui_designer", END])
    g.add_conditional_edges("ui_designer", _next_unless_error("human_approval"), ["human_approval", END])
    g.add_conditional_edges("human_approval", route_after_approval, ["developer", END])
    g.add_conditional_edges("developer", route_after_developer, ["human_approval", "tester", END])
    g.add_conditional_edges("tester", route_after_tester, ["hitl_pre_release_gate", "developer", END])
    g.add_conditional_edges("hitl_pre_release_gate", route_after_release, ["developer", END])
    return g.compile(checkpointer=checkpointer or InMemorySaver())


# ---------------------------------------------------------------------------
# Persistence — survive PC shutdown without re-running finished claude calls
# ---------------------------------------------------------------------------
STATE_DIR = ROOT / ".orchestrator"
CHECKPOINT_DB = STATE_DIR / "checkpoints.sqlite"
RUN_META = STATE_DIR / "last_run.json"   # also read by .claude/hooks/session_context.py


def open_checkpointer():
    from langgraph.checkpoint.sqlite import SqliteSaver
    STATE_DIR.mkdir(exist_ok=True)
    return SqliteSaver(sqlite3.connect(CHECKPOINT_DB, check_same_thread=False))


def load_run_meta() -> dict:
    try:
        return json.loads(RUN_META.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_run_meta(**fields: Any) -> None:
    STATE_DIR.mkdir(exist_ok=True)
    meta = {**load_run_meta(), **fields, "updated": datetime.now().isoformat(timespec="seconds")}
    RUN_META.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def pending_interrupt(graph, config) -> Optional[dict]:
    snap = graph.get_state(config)
    for task in snap.tasks:
        if task.interrupts:
            return task.interrupts[0].value
    return None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
SAMPLE_PLAN = """\
[샘플 기획안] 개인용 할 일(To-Do) 웹앱 MVP
- 목표: 혼자 쓰는 사용자가 할 일을 추가/완료/삭제하고 마감일 기준으로 정렬해 볼 수 있다.
- 범위: 로그인 없음, 브라우저 로컬 저장, 반응형 단일 페이지.
- 성공 지표: 할 일 추가 3초 이내, 새로고침 후에도 데이터 유지.
"""


def archive_previous_docs() -> Optional[Path]:
    """Move docs from a previous run aside so stale files are never read as this run's output."""
    old = [ROOT / d for d in ALL_DOCS if (ROOT / d).exists()]
    if not old:
        return None
    dest = DOCS_DIR / "archive" / datetime.now().strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    for p in old:
        shutil.move(str(p), str(dest / p.name))
    return dest


def format_gate(payload: dict) -> str:
    bar = "=" * 72
    out = [f"\n{bar}\n[DECISION REQUIRED] CEO/CTO 승인 게이트 — {payload['stage']}"
           f" | 도메인: {payload.get('domain') or '-'}\n{bar}",
           "참조 문서: " + (", ".join(payload.get("docs", [])) or "-")]
    if payload.get("notice"):
        out.append(payload["notice"])
    items = payload.get("items") or []
    if not items:
        target = "릴리스" if payload["stage"] == "pre_release" else "빌드 착수"
        out.append(f"\n(수집된 결정 항목 없음 — {target} 자체에 대한 승인 요청)")
    for it in items:
        out.append(f"\n--- [{it['source']}] ---\n{it['text']}")
    out.append(bar)
    return "\n".join(out)


def print_gate(payload: dict) -> None:
    print(format_gate(payload), flush=True)


# ---------------------------------------------------------------------------
# Remote gate — decide from anywhere (phone via Remote Control, cloud session,
# another terminal) by writing a decision file instead of typing at this console.
#   pending:  .orchestrator/gate/pending.json + pending.md  (written by the waiting run)
#   decision: .orchestrator/gate/decision.json              (written by `--answer`)
# ---------------------------------------------------------------------------
GATE_DIR = STATE_DIR / "gate"
GATE_PENDING_JSON = GATE_DIR / "pending.json"
GATE_PENDING_MD = GATE_DIR / "pending.md"
GATE_DECISION = GATE_DIR / "decision.json"
GATE_HISTORY = GATE_DIR / "history.jsonl"
GATE_POLL_SEC = 5
ACTIONS = ("approve", "revise", "reject")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> Optional[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def answer_command(action: str = "approve|revise|reject") -> str:
    return f'.venv\\Scripts\\python.exe orchestrator.py --answer {action} --feedback "..."'


def clear_gate_files() -> None:
    """A gate was decided another way (preset/console): drop the remote files so `--answer` can't hit it."""
    for p in (GATE_DECISION, GATE_PENDING_JSON, GATE_PENDING_MD):
        p.unlink(missing_ok=True)


def notify_gate(payload: dict, thread_id: str) -> None:
    """Optional push (e.g. ntfy.sh topic URL). Sends only a short summary.

    URL source: ORCH_NOTIFY_URL env var, else the first line of .orchestrator/notify.url.
    """
    url = os.environ.get("ORCH_NOTIFY_URL", "").strip()
    if not url:
        try:
            url = (STATE_DIR / "notify.url").read_text(encoding="utf-8-sig").strip().splitlines()[0].strip()
        except (OSError, IndexError):
            url = ""
    if not url:
        return
    import urllib.request
    body = (f"[오케스트레이터] 승인 대기: {payload['stage']} (도메인 {payload.get('domain') or '-'}, "
            f"결정 항목 {len(payload.get('items') or [])}건, run {thread_id[:8]})\n"
            f"내용: .orchestrator/gate/pending.md\n응답: {answer_command()}")
    req = urllib.request.Request(url, data=body.encode("utf-8"), method="POST",
                                 headers={"Title": "Orchestrator approval needed",
                                          "Content-Type": "text/plain; charset=utf-8"})
    try:
        urllib.request.urlopen(req, timeout=10).close()
        log("  🔔 승인 대기 알림 전송")
    except Exception as e:  # never let a notification failure stop the run
        log(f"  (알림 전송 실패, 계속 대기: {e})")


def wait_remote_decision(payload: dict, thread_id: str, timeout_min: float) -> Optional[dict]:
    """Publish the gate to files and block until a matching decision.json appears.

    Returns None on timeout (pause; resumable — the pending files stay so `--answer` still works).
    """
    stage = payload["stage"]
    existing = _read_json(GATE_DECISION)
    if existing and (existing.get("thread_id"), existing.get("stage")) != (thread_id, stage):
        GATE_DECISION.unlink(missing_ok=True)  # stale answer for another run/gate
    _write_atomic(GATE_PENDING_JSON, json.dumps(
        {"thread_id": thread_id, "stage": stage, "created": datetime.now().isoformat(timespec="seconds"),
         "payload": payload}, ensure_ascii=False, indent=2))
    _write_atomic(GATE_PENDING_MD, format_gate(payload).strip() + "\n\n## 응답 방법 (프로젝트 루트에서)\n"
                  f"- 승인: `{answer_command('approve')}`\n"
                  f"- 수정 지시 후 진행: `{answer_command('revise')}`\n"
                  f"- 거절(종료): `{answer_command('reject')}`\n")
    print_gate(payload)
    log(f"⏸ 원격 승인 대기 중 ({stage}) — .orchestrator/gate/pending.md 참고, 응답: {answer_command()}"
        + (f" | {timeout_min:g}분 후 일시 정지" if timeout_min > 0 else ""))
    notify_gate(payload, thread_id)

    deadline = time.time() + timeout_min * 60 if timeout_min > 0 else None
    while True:
        d = _read_json(GATE_DECISION) if GATE_DECISION.exists() else None
        if GATE_DECISION.exists() and d is None:
            pass  # half-written or invalid JSON: check again next tick
        elif d and (d.get("thread_id"), d.get("stage")) == (thread_id, stage):
            if d.get("action") in ACTIONS:
                decision = {"action": d["action"], "feedback": str(d.get("feedback") or "").strip()}
                with GATE_HISTORY.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({**d, "consumed": datetime.now().isoformat(timespec="seconds")},
                                       ensure_ascii=False) + "\n")
                for p in (GATE_DECISION, GATE_PENDING_JSON, GATE_PENDING_MD):
                    p.unlink(missing_ok=True)
                log(f"✓ 원격 결정 수신: {stage} → {decision['action']}"
                    + (f" — {decision['feedback'][:80]}" if decision["feedback"] else ""))
                return decision
            log(f"  잘못된 결정 파일(action={d.get('action')!r}) 무시 → decision.invalid.json")
            os.replace(GATE_DECISION, GATE_DIR / "decision.invalid.json")
        elif d:
            log("  다른 실행/게이트용 결정 파일 무시 → decision.invalid.json")
            os.replace(GATE_DECISION, GATE_DIR / "decision.invalid.json")
        if deadline and time.time() >= deadline:
            return None
        time.sleep(GATE_POLL_SEC)


def write_answer(action: str, feedback: str) -> int:
    """`--answer`: record a decision for the currently pending gate (running or paused run)."""
    pending = _read_json(GATE_PENDING_JSON)
    if not pending:
        log("대기 중인 원격 승인 게이트가 없습니다 (.orchestrator/gate/pending.json 없음).")
        return 2
    _write_atomic(GATE_DECISION, json.dumps(
        {"thread_id": pending["thread_id"], "stage": pending["stage"], "action": action,
         "feedback": feedback, "answered": datetime.now().isoformat(timespec="seconds")},
        ensure_ascii=False, indent=2))
    log(f"결정 기록: {pending['stage']} → {action}. 대기 중인 실행이 {GATE_POLL_SEC}초 안에 이어서 진행합니다.\n"
        "  실행이 일시 정지 상태라면: .venv\\Scripts\\python.exe orchestrator.py --resume --remote-gate")
    return 0


def ask_decision(payload: dict) -> Optional[dict]:
    print_gate(payload)
    print("[a] 승인 후 진행   [r] 수정 지시와 함께 진행   [x] 거절(종료)")
    try:
        while True:
            choice = input("선택 > ").strip().lower()
            if choice in ("a", "approve", "y"):
                return {"action": "approve", "feedback": input("코멘트(선택, Enter로 생략) > ").strip()}
            if choice in ("r", "revise"):
                print("수정 지시를 입력하세요 (빈 줄로 종료):")
                lines = []
                while (line := input()).strip():
                    lines.append(line)
                return {"action": "revise", "feedback": "\n".join(lines)}
            if choice in ("x", "reject", "n"):
                return {"action": "reject", "feedback": input("거절 사유 > ").strip()}
            print("a / r / x 중 하나를 입력하세요.")
    except EOFError:
        return None  # no input available: pause (resumable), never treat as reject


def print_final_report(state: dict) -> None:
    st = state.get("status") or {}
    bar = "=" * 72
    print(f"\n{bar}\n최종 결과\n{bar}")
    print(f"- 상태: {st.get('code')} @ {st.get('stage')} — {st.get('reason')}")
    print(f"- 도메인: {state.get('domain')}")
    print(f"- 테스트 판정: {state.get('test_verdict')} (재시도 {state.get('retry_count', 0)}/{MAX_RETRIES})")
    print(f"- 승인 내역: {len(state.get('approvals') or [])}건")
    for a in state.get("approvals") or []:
        print(f"  - [{a['stage']}] {a['action']} {a['at']}" + (f" — {a['feedback']}" if a['feedback'] else ""))
    print("- 산출물: " + (", ".join(d for d in ALL_DOCS if (ROOT / d).exists()) or "-"))
    print(f"- claude 호출 로그: {LOG_DIR.relative_to(ROOT)}/")
    if st.get("code") == "max_retries_exceeded":
        failures, _ = split_section(_read(DOC_QA_REPORT), SECTION_QA_FAILURES)
        print(f"\n[미해결 실패 항목 — {DOC_QA_REPORT}]\n{_tail(failures, 4000) or '(섹션 없음)'}")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # Korean output on Windows consoles
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(description="LangGraph + claude -p 멀티 에이전트 오케스트레이터")
    ap.add_argument("plan", nargs="?", help="C-레벨 기획안 텍스트")
    ap.add_argument("--plan-file", type=Path, help="기획안 파일 경로")
    ap.add_argument("--resume", nargs="?", const="last", metavar="THREAD_ID",
                    help="중단된 실행을 마지막 체크포인트부터 재개 (완료된 노드는 재실행하지 않음)")
    ap.add_argument("--new", action="store_true", help="미완료 실행이 있어도 새 실행 시작")
    ap.add_argument("--status", action="store_true", help="마지막 실행 상태만 출력")
    ap.add_argument("--decision", choices=["approve", "revise", "reject"],
                    help="다음 승인 게이트에 적용할 결정 (비대화형 실행용, 1회 적용)")
    ap.add_argument("--feedback", default="", help="--decision/--answer와 함께 전달할 코멘트/수정 지시")
    ap.add_argument("--remote-gate", action="store_true",
                    help="승인 게이트를 콘솔 입력 대신 파일(.orchestrator/gate/)로 받음 — 원격 승인용. "
                         "환경변수 ORCH_GATE=remote 와 같음")
    ap.add_argument("--gate-timeout", type=float, default=float(os.environ.get("ORCH_GATE_TIMEOUT_MIN", 0)),
                    metavar="MIN", help="원격 승인 대기 시간(분). 초과 시 일시 정지(재개 가능). 0=무기한(기본)")
    ap.add_argument("--answer", choices=list(ACTIONS),
                    help="대기 중인 원격 승인 게이트에 결정을 기록하고 종료 (다른 터미널/원격 세션에서 실행)")
    args = ap.parse_args()

    if args.answer:
        return write_answer(args.answer, args.feedback)

    remote_gate = args.remote_gate or os.environ.get("ORCH_GATE", "").strip().lower() == "remote"
    preset = {"action": args.decision, "feedback": args.feedback} if args.decision else None

    def decide(payload: dict) -> Optional[dict]:
        """Preset decision (once) > remote file gate | interactive prompt > None (pause, stay resumable)."""
        nonlocal preset
        if preset:
            d, preset = preset, None
            log(f"승인 게이트 {payload['stage']}: 지정된 결정 '{d['action']}' 적용")
            clear_gate_files()
            return d
        if remote_gate:
            d = wait_remote_decision(payload, thread_id, args.gate_timeout)
            if d is None:
                save_run_meta(pending_gate=payload["stage"])
                log("원격 승인 대기 시간 초과 — 일시 정지합니다 (거절 아님, 재개 가능).\n"
                    f"  결정: {answer_command()}  →  재개: .venv\\Scripts\\python.exe orchestrator.py --resume --remote-gate")
            return d
        # isatty() is unreliable on Windows (NUL reports as a tty), so EOF inside ask_decision also pauses.
        d = ask_decision(payload) if sys.stdin.isatty() else (print_gate(payload) or None)
        if d is None:
            save_run_meta(pending_gate=payload["stage"])
            log("입력이 없어 승인 게이트에서 일시 정지합니다 (거절 아님, 재개 가능).\n"
                "  재개: python orchestrator.py --resume [--decision approve|revise|reject --feedback \"...\"]"
                "  |  원격으로 받으려면 --resume --remote-gate")
        else:
            clear_gate_files()
        return d

    meta = load_run_meta()
    if args.status:
        print(json.dumps(meta, ensure_ascii=False, indent=2) if meta else "실행 기록 없음")
        if GATE_PENDING_MD.exists():
            print("\n[원격 승인 대기 중]\n" + GATE_PENDING_MD.read_text(encoding="utf-8"))
        return 0

    _claude_exe()  # fail fast if the CLI is missing
    graph = build_graph(open_checkpointer())

    if args.resume:
        thread_id = meta.get("thread_id") if args.resume == "last" else args.resume
        if not thread_id:
            log("재개할 실행 기록이 없습니다.")
            return 2
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}
        snap = graph.get_state(config)
        if not snap.values:
            log(f"체크포인트 없음: {thread_id}")
            return 2
        if not snap.next:
            log("이미 종료된 실행입니다.")
            print_final_report(snap.values)
            return 0
        pending = pending_interrupt(graph, config)
        log(f"실행 재개: {thread_id} → 다음 노드 {list(snap.next)}"
            + (" (승인 대기 중)" if pending else " (마지막 완료 노드 이후부터)"))
        inp: Any = None
        if pending:
            if (d := decide(pending)) is None:
                return 3
            inp = Command(resume=d)
    else:
        if meta and not meta.get("finished") and not args.new:
            log(f"미완료 실행이 있습니다 (thread {meta.get('thread_id')}, 마지막 상태 {meta.get('status')}).\n"
                "  재개: python orchestrator.py --resume   |   새로 시작: --new 추가")
            return 2
        if args.plan_file:
            raw_plan = args.plan_file.read_text(encoding="utf-8-sig")
        elif args.plan:
            raw_plan = args.plan
        else:
            log("기획안 입력이 없어 샘플 기획안으로 실행합니다.")
            raw_plan = SAMPLE_PLAN
        if archived := archive_previous_docs():
            log(f"이전 실행 산출물을 {archived.relative_to(ROOT)}/ 로 이동했습니다.")
        thread_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}
        RUN_META.unlink(missing_ok=True)
        save_run_meta(thread_id=thread_id, started=datetime.now().isoformat(timespec="seconds"),
                      plan_preview=raw_plan.strip().splitlines()[0][:120], finished=False,
                      status="start", pending_gate=None)
        inp = AgentState(raw_plan=raw_plan, domain="", approvals=[], decision_required=_empty_decisions(),
                         test_verdict=None, retry_count=0, status=_status("start", "ok"))

    try:
        while True:
            pending = None
            save_run_meta(pending_gate=None)
            for chunk in graph.stream(inp, config, stream_mode="updates"):
                for node, update in chunk.items():
                    if node == "__interrupt__":
                        pending = update[0].value
                    elif update and update.get("status"):
                        s = update["status"]
                        log(f"■ {node} → {s['code']}" + (f" ({s['reason']})" if s["reason"] else ""))
                        save_run_meta(status=f"{node}:{s['code']}", domain=update.get("domain") or load_run_meta().get("domain"))
            if pending is None:
                break
            save_run_meta(pending_gate=pending["stage"])
            if (d := decide(pending)) is None:
                return 3
            inp = Command(resume=d)
    except KeyboardInterrupt:
        log("사용자 중단 (Ctrl+C) — `python orchestrator.py --resume`로 이어서 실행할 수 있습니다.")
        return 130
    except ClaudeCallError as e:
        # The failing node never committed, so the checkpoint still points at it: --resume retries it.
        save_run_meta(status=f"error:{e}"[:300], pending_gate=None)
        log(f"✗ 오류로 일시 정지 (재개 가능): {e}\n"
            "  원인 확인 후 재개: python orchestrator.py --resume  (완료된 단계는 재실행하지 않음)")
        return 4

    final = graph.get_state(config).values
    code = (final.get("status") or {}).get("code")
    save_run_meta(finished=True, status=f"end:{code}", pending_gate=None)
    print_final_report(final)
    return 0 if code == "release_approved" else 1


if __name__ == "__main__":
    sys.exit(main())
