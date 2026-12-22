<div align="center">

# 🧭 Claude Orchestrator

**주제 하나를 던지면 AI 팀이 기획부터 테스트까지 만든다. 사람은 정해야 할 때만 부른다.**
웹이든 앱이든 게임이든, 같은 구조로 찍어 내는 공통 개발 팩토리.

![Python](https://img.shields.io/badge/Python%203.12-3776AB?style=flat-square&logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?style=flat-square&logo=langchain&logoColor=white)
![Claude Code](https://img.shields.io/badge/Claude%20Code%20CLI-D97757?style=flat-square&logo=anthropic&logoColor=white)
![HITL](https://img.shields.io/badge/Human--in--the--Loop-gates-blueviolet?style=flat-square)

</div>

---

## 왜 만들었나

질문은 세 개였다.

1. **어디까지 자동화가 되나.** 내가 CEO 자리에서 주제 하나만 정하면, 기획자·설계자·디자이너·개발자·테스터 역할을 맡은 AI가 어디까지 알아서 갈 수 있을까.
2. **사람은 언제 끼어들어야 하나.** 다 맡기면 엉뚱한 기술 스택을 고르거나 DB를 마음대로 바꾼다. 그렇다고 매번 물어보면 자동화하는 의미가 없다.
3. **토큰을 얼마나 아낄 수 있나.** 역할 다섯 개가 매번 전체 맥락을 다시 읽으면 비용이 금방 불어난다.

그리고 이걸 한 번 만들고 끝낼 게 아니라, **주제가 바뀌어도 그대로 쓰는 틀**로 만들고 싶었다. 웹, 모바일 앱, 게임, 자동매매 무엇을 넣든 같은 파이프라인이 도메인을 판별해서 역할별 산출물과 검증 기준을 바꾼다.
실제로 게임 기획안(로그라이트 턴제 디펜스)을 넣어 기획부터 구현, 1만 판 밸런스 시뮬레이션 테스트 통과까지 이 구조로 돌렸다.

### 사람이 개입하는 지점

| 자동으로 진행 | 반드시 멈추고 CEO에게 묻기 |
| :--- | :--- |
| 기획 분석, 요구사항·인수 조건 작성 | **기술 스택** (언어, 프레임워크, 외부 API 도입) |
| 아키텍처 초안, 화면 명세 | **DB 반영** (스키마 변경, 마이그레이션) |
| 구현, 테스트 작성·실행 | **인프라** (서버, 배포 파이프라인, 비용) |
| 테스트 실패 시 수정 반복 (최대 3회) | **전략** (MVP 범위, 수익화, 리스크 한도) |
| 확정된 범위 안의 세부 구현 | **마케팅·출시** |

멈출 때는 추천안, 대안 비교, 미승인 시 영향을 담은 결정 패킷을 올린다. 승인·수정·거절 중 하나로 답하면 이어서 간다.

### 토큰을 아끼는 방법

- **역할마다 읽을 문서를 정해 둔다.** 설계자는 요구사항만, 테스터는 요구사항과 개발 로그만 읽는다. 대화 기록을 통째로 넘기지 않고 문서 경로만 넘긴다.
- **모델을 역할별로 나눈다.** 판단이 중요한 기획·설계·UI는 Opus, 손이 많이 가는 개발·테스트는 Sonnet. 개발이 테스트에서 두 번째로 막히면 그때만 Opus로 올린다.
- **실패하면 실패한 부분만 돌려보낸다.** QA 리포트 전체가 아니라 실패 항목 섹션만 잘라서 개발자에게 준다.
- **끝난 단계는 다시 안 돈다.** 체크포인트에서 재개하면 완료된 노드는 호출하지 않는다.
- **호출마다 비용을 남긴다.** 로그에 턴 수와 금액이 찍혀서 어느 역할이 많이 쓰는지 바로 보인다.
- **세션이 끊겨도 처음부터 읽지 않는다.** 40줄짜리 인계 메모와 바뀐 파일 목록만 주입하고 필요한 파일만 연다.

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

- 처음 목표는 끝까지 알아서 돌아가는 거였다. 그런데 써 보니 멈춰서 물어보는 지점이 분명할수록 오히려 더 많이 맡기게 됐다.
- 토큰은 대부분 "다시 읽기"에서 샌다. 역할마다 읽을 문서를 정해 주고, 실패하면 실패한 부분만 넘기는 것만으로도 꽤 줄었다.
- 비싼 모델을 처음부터 쓸 필요는 없었다. 막혔을 때만 올리는 쪽이 비용 대비 결과가 나았다.
- "테스터는 코드를 고치지 마"라고 프롬프트에 써 두는 것만으로는 불안했다. 테스터에게서 Edit 도구를 아예 빼 버리는 게 확실했다.
- 역할끼리 주고받는 건 결국 문서다. 첫 줄은 `DOMAIN:`, 결정할 건 `[DECISION REQUIRED]`, 마지막 줄은 `VERDICT: PASS|FAIL`. 형식을 못 박아 두니 다음 단계로 넘길 때 덜 꼬였다.
- 승인 게이트를 파일로 빼고 알림을 붙였더니, 자리에 없어도 폰으로 승인할 수 있게 됐다.
