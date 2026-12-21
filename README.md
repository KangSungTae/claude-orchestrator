# Claude Orchestrator

**도메인에 상관없이 기획안 하나로 기획 → 설계 → UI → 개발 ⇄ 테스트까지 돌리는 멀티에이전트 개발 파이프라인.**
LangGraph로 역할 간 흐름을 제어하고, 각 역할은 Claude Code CLI(`claude -p`)가 수행합니다.
기술 스택·DB·인프라·전략·마케팅처럼 사람이 정해야 하는 결정은 **HITL 게이트**에서 멈추고 CEO/CTO의 승인을 받습니다.

## 흐름

```mermaid
flowchart LR
    A[planner<br/>요구사항·도메인 판별] --> B[architect<br/>아키텍처·데이터 모델]
    B --> C[ui_designer<br/>화면·상태 명세]
    C --> G1{{사전 빌드 HITL<br/>기술스택·DB·인프라·전략}}
    G1 -->|승인| D[developer<br/>구현·자가 수정]
    D --> E[tester<br/>검증]
    E -->|FAIL, 최대 3회| D
    E -->|PASS| G2{{릴리스 HITL<br/>배포·DB 반영·출시}}
    G2 -->|수정 지시| D
```

## 특징

- **도메인 자동 적응**: 웹·SNS, iOS/Android, 게임, 자동매매 기획안을 판별해 역할별 산출물과 검증 기준을 바꿉니다.
- **HITL 게이트**: LangGraph `interrupt()`로 멈추고 `Command(resume=...)`로 재개합니다. 결정 항목은 `[DECISION REQUIRED]` 패킷으로 정리됩니다.
- **원격 승인**: `--remote-gate`로 게이트 내용을 파일로 내보내고, 다른 터미널이나 휴대폰에서 `--answer approve|revise|reject`로 결정합니다. 알림 URL(ntfy 등)로 요약 푸시를 받을 수 있습니다.
- **자가 수정 루프**: 테스트 실패 시 개발자에게 되돌리고, 2회째부터 상위 모델로 승격합니다. 3회 실패하면 사람에게 넘깁니다.
- **재개 가능**: 체크포인트에서 `--resume`으로 이어가며, 완료된 노드는 다시 호출하지 않습니다.
- **역할별 권한 분리**: 기획·설계는 문서 쓰기만, 개발은 Bash 포함, 테스터는 소스 수정 금지.

## 사용법

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 기획안 텍스트 또는 파일로 실행 (Claude Code CLI가 PATH에 있어야 함)
.\.venv\Scripts\python.exe orchestrator.py "기획안 내용"
.\.venv\Scripts\python.exe orchestrator.py --plan-file plans/_template.md

# 상태 확인 / 재개 / 원격 승인
.\.venv\Scripts\python.exe orchestrator.py --status
.\.venv\Scripts\python.exe orchestrator.py --resume
.\.venv\Scripts\python.exe orchestrator.py --plan-file plans/my_plan.md --remote-gate
.\.venv\Scripts\python.exe orchestrator.py --answer approve --feedback "OK"
```

역할별 모델은 `ORCH_MODEL_<ROLE>` 환경변수로 바꿀 수 있습니다(예: `ORCH_MODEL_DEVELOPER=opus`).

## 구성

| 경로 | 내용 |
| :--- | :--- |
| `orchestrator.py` | LangGraph 그래프, HITL 게이트, 원격 승인, 체크포인트 |
| `prompts/*.md` | 역할별 지시문 (planner, architect, ui_designer, developer, tester) |
| `plans/_template.md` | 기획안 템플릿 |
| `CLAUDE.md` | 역할·HITL 규칙·출력 포맷 (에이전트 공통 규칙) |
| `TODO.md` | 오케스트레이션 보드 템플릿 |
| `.claude/` | 세션 재개 훅, Orca 워커 버전 파이프라인 스킬 |

산출물은 `docs/01_requirements.md` ~ `docs/05_qa_report.md`, 호출 로그는 `.orchestrator_logs/`에 남습니다.
