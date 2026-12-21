"""SessionStart hook: inject a compact 'where we left off' summary (stdlib only, no LLM call).

Sources, each capped to keep the injected context small (~a few hundred tokens):
  1. .claude/handoff.md                 — short handoff note Claude keeps up to date
  2. .orchestrator/last_run.json        — orchestrator run status (resume hint if unfinished)
  3. files modified since the previous session started (mtime scan, capped)
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
HANDOFF = ROOT / ".claude" / "handoff.md"
RUN_META = ROOT / ".orchestrator" / "last_run.json"
MARKER = ROOT / ".claude" / ".last_session_start"

MAX_HANDOFF_LINES = 40
MAX_HANDOFF_CHARS = 2500
MAX_CHANGED = 12
SKIP_DIRS = {".venv", ".git", "__pycache__", ".orchestrator_logs", ".orchestrator", "node_modules", "archive"}
SKIP_FILES = {".last_session_start"}


def age(ts: float) -> str:
    mins = int((time.time() - ts) / 60)
    return f"{mins}분 전" if mins < 60 else f"{mins // 60}시간 전" if mins < 2880 else f"{mins // 1440}일 전"


def changed_since(since: float) -> list[str]:
    hits = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            p = Path(dirpath) / f
            if f in SKIP_FILES:
                continue
            try:
                m = p.stat().st_mtime
            except OSError:
                continue
            if m > since:
                hits.append((m, p.relative_to(ROOT).as_posix()))
    hits.sort(reverse=True)
    return [f"{rel} ({age(m)})" for m, rel in hits[:MAX_CHANGED]] + (
        [f"… 외 {len(hits) - MAX_CHANGED}개"] if len(hits) > MAX_CHANGED else [])


def main() -> None:
    out = ["## 이전 작업 컨텍스트 (SessionStart hook 자동 주입)"]

    if HANDOFF.exists():
        text = HANDOFF.read_text(encoding="utf-8-sig", errors="replace").strip()
        lines = text.splitlines()[:MAX_HANDOFF_LINES]
        body = "\n".join(lines)[:MAX_HANDOFF_CHARS]
        out.append(f"### .claude/handoff.md (갱신 {age(HANDOFF.stat().st_mtime)})\n{body}")
    else:
        out.append("### .claude/handoff.md 없음 — 첫 작업 단위를 마치면 생성할 것")

    try:
        meta = json.loads(RUN_META.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        meta = None
    if meta:
        state = "완료" if meta.get("finished") else "미완료"
        line = (f"### 오케스트레이터 마지막 실행: {state} | 상태 {meta.get('status')} | "
                f"도메인 {meta.get('domain') or '-'} | 갱신 {meta.get('updated')}")
        if not meta.get("finished"):
            gate = f", 승인 대기: {meta['pending_gate']}" if meta.get("pending_gate") else ""
            line += f"\n- 재개: `.venv/Scripts/python.exe orchestrator.py --resume`{gate} (완료 노드는 재실행 안 됨)"
        out.append(line)

    if MARKER.exists():
        changed = changed_since(MARKER.stat().st_mtime)
        if changed:
            out.append("### 직전 세션 이후 변경된 파일\n" + "\n".join(f"- {c}" for c in changed))

    out.append("_필요한 파일만 골라 읽고, 사용자가 다른 지시를 하지 않으면 handoff의 '다음 할 일'부터 이어갈 것._")

    MARKER.parent.mkdir(exist_ok=True)
    MARKER.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")

    sys.stdout.reconfigure(encoding="utf-8")
    print("\n\n".join(out))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never block session start
        print(f"(session_context hook 오류: {e})")
