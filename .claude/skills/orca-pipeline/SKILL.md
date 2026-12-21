---
name: orca-pipeline
description: >-
  기획안 하나를 Orca 워커 멀티에이전트 파이프라인(planner → architect → ui_designer →
  [사전 빌드 HITL] → developer ⇄ tester → [릴리즈 HITL])으로 실행한다. orchestrator.py
  (LangGraph + claude -p)의 Orca UI 버전. 사용자가 /orca-pipeline, "Orca로 파이프라인 돌려",
  "기획안 실행" 등을 요청할 때 사용. 인자: 기획안 파일 경로(plans/*.md) 또는 기획안 텍스트.
---

# Orca 멀티에이전트 파이프라인 (코디네이터 지침)

당신은 이 Run의 **코디네이터**다. 직접 기획·설계·구현하지 않는다. 역할별 Orca 워커를 띄우고,
산출물을 읽어 다음 단계를 결정하고, HITL 게이트에서 사용자(CEO/CTO)에게 결정을 받는다.
`CLAUDE.md`의 HITL 규칙·출력 포맷·금지 명령은 그대로 적용된다.

## 0. 시작 전 (한 번만)

1. `orca skills get orchestration` 실행 — Orca 오케스트레이션 가이드를 로드하고 그대로 따른다.
   (`ORCA_CLI_COMMAND` 환경변수가 있으면 그 실행 파일을 쓴다.)
2. 작업 디렉터리가 `C:\Claude\Orchestrator`인지 확인한다(워커도 이 워크스페이스=`--worktree current`에서 돈다).
3. `.orchestrator/last_run.json`이 `"finished": false`이면 LangGraph 실행이 미완료 상태다. 새 실행을
   시작하기 전에 사용자에게 "기존 실행을 `orchestrator.py --resume`로 마무리할지 / 버리고 새로 시작할지" 묻는다.
4. 기존 `docs/0*_*.md`를 `docs/archive/<yyyyMMdd-HHmmss>/`로 **이동**한다(삭제 금지).
5. 기획안을 `docs/00_plan.md`로 저장하고, 빈 `docs/00_approvals.md`(CEO/CTO 승인 내역)를 만든다.
6. `orca orchestration run-create --environment local --objective "<기획안 제목>"`.

## 1. 역할 표

| 단계 | 역할(`prompts/<role>.md`) | 산출물 | 모델 |
| :-- | :-- | :-- | :-- |
| 1 | planner | `docs/01_requirements.md` | claude-opus-5-5 |
| 2 | architect | `docs/02_architecture.md` | claude-opus-5-5 |
| 3 | ui_designer | `docs/03_ui_spec.md` | claude-opus-5-5 |
| 4 | developer | 소스 + `docs/04_dev_log.md` | claude-sonnet-5-5 (QA 재시도 2회차부터 claude-opus-5-5) |
| 5 | tester | `docs/05_qa_report.md` | claude-sonnet-5-5 |

사용자가 다른 모델을 지정하면 그것을 따른다.

## 2. 워커 띄우는 법

단계마다 spec 파일을 `.orchestrator/specs/<NN>_<role>.md`로 쓰고 다음을 실행한 뒤 **턴을 끝낸다**
(폴링 금지 — Orca가 `worker_done`으로 깨운다).

```text
orca orchestration worker-start --environment local --worktree current --agent claude --model <모델> --task-title "<NN> <role>" --spec-file .orchestrator/specs/<NN>_<role>.md
```

spec 파일 내용(템플릿):

```markdown
# 역할: <role>
`prompts/<role>.md`를 먼저 읽고 그 지시문을 그대로 수행하라. `CLAUDE.md`도 적용된다.

## 실행 컨텍스트
- 기획안: `docs/00_plan.md`
- 판별된 도메인: <DOMAIN 또는 (미판별)>
- 이번 단계에서 읽을 산출물: <역할 표의 이전 산출물들>
- CEO/CTO 승인 내역 및 지시: `docs/00_approvals.md`
- (developer 재시도 시) QA 재시도 <n>/3 — `docs/05_qa_report.md`의 실패 항목을 최우선 수정
- (수정 지시가 있을 때) 지시: <사용자 피드백>

## 출력 계약
1. 결과를 반드시 `<산출물>`에 저장하라(템플릿 구조 준수).
2. CEO/CTO 결정이 필요한 항목은 `[DECISION REQUIRED]`로 시작하는 줄에 사유와 함께 적어라.
   스스로 결정하거나 승인 범위 밖을 진행하지 마라.
3. 작업 디렉터리 `C:\Claude\Orchestrator` 밖 파일 수정, `rm -rf`, `git reset --hard`, `git clean`,
   `git push`, 실DB 마이그레이션 적용, 배포, 실주문 실행 금지.
4. tester는 소스 코드를 수정하지 않는다. `docs/05_qa_report.md` 마지막 줄은 `VERDICT: PASS` 또는 `VERDICT: FAIL`.
5. 끝나면 한 단락 요약과 함께 worker_done으로 보고하라. 진행 중 결정이 꼭 필요하면 `orca orchestration ask`로 묻고 턴을 끝내라.
```

## 3. 단계 전환 규칙 (워커가 끝날 때마다)

- 산출물 파일이 이번 단계에서 새로 저장됐는지 확인하고 요약만 읽는다(전체 재검증 금지).
- **planner 후**: `docs/01_requirements.md` 첫 줄 `DOMAIN:`에서 도메인을 기록 → architect 시작.
- **architect 후** → ui_designer 시작.
- **ui_designer 후 = 사전 빌드 게이트(`hitl_pre_build_gate`)**:
  01~03의 `[DECISION REQUIRED]` 줄, 01의 "## 5. CEO/CTO 결정 필요 사항", 03의 "## 6. HITL 승인 필요 쟁점"
  섹션(내용이 "없음/해당 없음"이면 제외)을 모은다. 항목이 있으면 `CLAUDE.md`의 "CEO/CTO 의사결정 요청 포맷"으로
  사용자에게 묻고 **답을 받을 때까지 developer를 시작하지 않는다.** 답은 `docs/00_approvals.md`에 기록한다.
  (승인 → developer / 수정 지시 → 해당 설계 역할 재실행 / 거절 → 종료)
- **developer 후**: `docs/04_dev_log.md`에 `[DECISION REQUIRED]`가 있으면 같은 방식으로 사용자에게 묻고,
  답을 기록한 뒤 developer에게 `orca orchestration send --to dispatch:<id>`로 이어서 진행시킨다. 없으면 tester 시작.
- **tester 후**: `docs/05_qa_report.md` 마지막 줄의 VERDICT.
  - `FAIL`이고 재시도 < 3 → 재시도 카운트 +1, developer 재실행(2회차부터 opus).
  - `FAIL`이고 재시도 3회 소진 → 중단하고 사용자에게 에스컬레이션.
  - `PASS` → **릴리즈 게이트(`hitl_pre_release_gate`)**: 결과 요약 + 05의 "## 4. 리스크 및 미검증 영역"을 보여주고
    승인 / 수정 지시(→ developer) / 거절을 묻는다. 승인해도 배포·DB 반영·실주문은 **실행하지 않고 기록만** 한다.
- 워커의 `ask`(질문)가 HITL 5대 영역이면 직접 답하지 말고 사용자에게 물은 뒤 `orca orchestration reply`로 전달한다.
  기획안·승인 내역에서 답이 나오는 사소한 질문만 직접 답한다.

## 4. 진행 상태 남기기

- 단계가 바뀔 때마다 `.claude/handoff.md`를 덮어써서 갱신한다(현재 목표 / 완료 / 진행 중 / 결정 대기 / 메모, 40줄 이내).
  Run id, 현재 dispatch id, 재시도 횟수를 메모에 넣어 세션이 끊겨도 이어갈 수 있게 한다.
- 사용자 보고는 `CLAUDE.md`의 "일반 단계 진행 보고" 포맷(한국어)으로 짧게.
- 끝나면 역할별 결과, 테스트 근거, 남은 블로커를 요약해 보고한다.
