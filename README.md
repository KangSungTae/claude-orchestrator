<div align="center">

# 🧭 Claude Orchestrator

**주제를 정하면 AI가 역할을 나눠 기획부터 테스트까지 진행하는 개발 파이프라인**
웹, 앱, 게임 등 분야에 관계없이 같은 구조를 사용합니다.

![Python](https://img.shields.io/badge/Python%203.12-3776AB?style=flat-square&logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?style=flat-square&logo=langchain&logoColor=white)
![Claude Code](https://img.shields.io/badge/Claude%20Code%20CLI-D97757?style=flat-square&logo=anthropic&logoColor=white)
![HITL](https://img.shields.io/badge/Human--in--the--Loop-gates-blueviolet?style=flat-square)

</div>

---

## 만든 이유

AI에게 역할을 부여하고 사용자가 CEO로서 주제를 정했을 때, 다음 세 가지를 확인하려고 만들었습니다.

1. **자동화 범위**: 기획·설계·디자인·개발·테스트 중 어디까지 자동으로 진행할 수 있는가
2. **사람의 개입 시점**: 어떤 결정에서 멈추고 승인을 받아야 하는가
3. **토큰 최소화**: 여러 역할을 호출하면서 사용량을 어떻게 줄일 것인가

목표는 특정 서비스 하나가 아니라, 주제가 바뀌어도 다시 쓸 수 있는 공통 개발 팩토리입니다.
턴제 디펜스 게임 기획안으로 기획부터 구현, 테스트 통과까지 실행했습니다.

### 사람이 개입하는 지점

| 자동 진행 | 승인 필요 |
| :--- | :--- |
| 요구사항·인수 조건 작성 | 기술 스택 (언어, 프레임워크, 외부 API) |
| 아키텍처 초안, 화면 명세 | DB 반영 (스키마 변경, 마이그레이션) |
| 구현, 테스트 작성·실행 | 인프라 (서버, 배포, 비용) |
| 테스트 실패 시 수정 (최대 3회) | 전략 (MVP 범위, 수익화, 리스크 한도) |
| 승인된 범위 안의 세부 구현 | 마케팅·출시 |

승인이 필요하면 추천안, 대안, 미승인 시 영향을 정리해 요청합니다. 승인·수정·거절에 따라 이후 단계가 달라집니다.

### 토큰을 줄이는 방법

- **입력 제한**: 역할마다 읽을 문서를 지정하고, 대화 기록 대신 문서 경로를 전달합니다.
- **모델 분리**: 기획·설계·UI는 Opus, 개발·테스트는 Sonnet을 사용합니다. 개발은 재시도 2회째부터 Opus로 바꿉니다.
- **실패 항목만 전달**: 테스트가 실패하면 QA 리포트의 실패 항목만 개발자에게 넘깁니다.
- **완료 단계 생략**: 체크포인트에서 재개하며 완료된 단계는 다시 호출하지 않습니다.
- **비용 기록**: 호출마다 턴 수와 비용을 로그에 남깁니다.
- **세션 인계**: 새 세션에는 짧은 인계 메모와 변경 파일 목록만 전달합니다.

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

## 설계 시 고려한 점

- **역할별 권한**: 테스터에게는 Edit 도구를 주지 않아, 소스 수정은 개발자가 맡도록 했습니다.
- **문서 형식 고정**: `DOMAIN:`, `[DECISION REQUIRED]`, `VERDICT: PASS|FAIL` 표기를 고정해 다음 단계가 결과를 해석할 수 있게 했습니다.
- **원격 승인**: 승인 요청을 파일로 기록하고 알림을 보내, 다른 기기에서도 결정할 수 있게 했습니다.
