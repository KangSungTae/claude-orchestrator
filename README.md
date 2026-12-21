<div align="center">

# 🧭 Claude Orchestrator

**기획안 한 장을 넣으면, AI 팀이 기획 → 설계 → UI → 개발 ⇄ 테스트까지 진행합니다.**
**단, 사람이 정해야 할 순간에는 반드시 멈춥니다.**

![Python](https://img.shields.io/badge/Python%203.12-3776AB?style=flat-square&logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?style=flat-square&logo=langchain&logoColor=white)
![Claude Code](https://img.shields.io/badge/Claude%20Code%20CLI-D97757?style=flat-square&logo=anthropic&logoColor=white)
![HITL](https://img.shields.io/badge/Human--in--the--Loop-gates-blueviolet?style=flat-square)

</div>

---

## 왜 만들었나

11년 동안 SI 현장에서 PM으로 일하며 본 실패는 대부분 **"누가, 언제 결정했어야 했는가"** 의 문제였습니다.
AI 에이전트에게 개발을 맡길 때도 똑같은 질문이 남습니다. 그래서 이 파이프라인은 **자동화할 일과 사람이 결정할 일의 경계**를 코드로 정의하는 데서 출발했습니다.

- 기획·설계·구현·테스트·수정 반복은 **자율**로 진행합니다.
- 기술 스택, DB 반영, 인프라, 전략, 마케팅은 **반드시 멈추고** 결정 패킷을 올립니다.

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

## 만들면서 알게 된 것

- **에이전트에게 자율을 줄수록, 중요한 건 '멈출 지점'의 설계입니다.** 게이트가 명확하니 오히려 맡길 수 있는 범위가 넓어졌습니다.
- **역할은 권한으로 나눠야 지켜집니다.** 지시문으로 "테스터는 코드를 고치지 마라"고 쓰는 것보다, 테스터에게서 수정 도구를 빼는 쪽이 확실했습니다.
- **에이전트 사이의 약속은 문서 형식입니다.** `DOMAIN:`, `[DECISION REQUIRED]`, `VERDICT: PASS|FAIL` 같은 작은 계약이 역할 간 핸드오프를 안정시켰습니다.
- **승인은 책상 앞에서만 일어나지 않습니다.** 원격 게이트를 붙이자 이동 중에도 휴대폰으로 결정할 수 있게 됐습니다.
