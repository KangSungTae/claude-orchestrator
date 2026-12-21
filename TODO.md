# Project Task & Orchestration Board (`TODO.md`)

## 0. 프로젝트 메타 정보 (Orchestration Context)
- **프로젝트명**: `[프로젝트명]`
- **판별된 도메인**: `[웹 / SNS / iOS 앱 / Android 앱 / 게임 / 자동매매 등]`
- **현재 LangGraph 상태(Node)**: `[plan / design / hitl_gate / develop / test / complete]`
- **테스트 루프 재시도 횟수**: `0 / 3`
- **최종 업데이트**: `YYYY-MM-DD HH:MM`

---

## 1. CEO / CTO 의사결정 대기 및 승인 이력 (HITL Gate)
> **규칙**: 아래 5대 핵심 카테고리(기술스택 / DB반영 / 인프라 / 전략 / 마케팅) 및 고위험 실행은 반드시 승인을 받은 후 `[x]` 처리합니다.

### [ ] 승인 대기 중 (Pending Decisions)
- [ ] **[DECISION-001]** `(카테고리: 전략/기술스택/DB반영/인프라/마케팅)` 안건 요약
  - **추천안**: 
  - **상세 패킷 위치**: `docs/01_plan.md` 또는 `docs/02_architecture.md`
  - **상태**: `WAITING_FOR_CEO_CTO`

### [x] 승인 완료 이력 (Approved Log)
- [x] **[DECISION-000]** `(카테고리)` 승인된 내용 요약 — *승인일시 / 비고*

---

## 2. Phase 1: 기획 (`Product Planner`)
- [ ] C-레벨 기획안 분석 및 도메인 판별 완료
- [ ] MVP 범위 및 우선순위 백로그(P0 / P1 / P2) 정의
- [ ] 유저 스토리 및 인수 조건(Acceptance Criteria) 작성
- [ ] 도메인 특화 정책·리스크 한도 정의 *(예: 앱스토어 요건, 게임 밸런스, 자동매매 리스크 한도 등)*
- [ ] 산출물 저장 완료: `docs/01_plan.md`

---

## 3. Phase 2: 시스템 설계 & UI/UX (`Architect & UI Designer`)
- [x] 시스템 아키텍처 및 모듈 경계 설계 (`docs/02_architecture.md`, 2026-12-20 — 삼턴 공방전(게임): pnpm `data/core/sim/web`, 결정론 리듀서·PRNG 파생 스트림·고정 틱 전투, 스택 D-01~D-06·D-09 승인 대기)
- [x] 데이터 모델(ERD / 스키마 초안) 작성 *(미적용 — 데이터 JSON+zod, localStorage `tts:run:v1`/`tts:meta:v1` schemaVersion 1 승인 대기)*
- [x] API / 이벤트 / 네이티브 브리지 / 브로커 인터페이스 명세 *(서버 없음: core API·Command·DomainEvent·SaveRepository·AdHooks·sim CLI 계약)*
- [ ] 사용자/운영자 화면 플로우 및 UI 컴포넌트 명세(로딩·빈값·에러·경고 상태 포함)
- [ ] 산출물 저장 완료: `docs/02_architecture.md`, `docs/03_ui_spec.md`

---

## 4. Phase 3: 구현 (`Software Engineer` — 자율 수행 영역)
> 확정된 기술 스택·아키텍처·DB 스키마·리스크 한도 범위 내에서 승인 없이 구현 및 리팩토링을 수행합니다.

### 백엔드 / 코어 엔진
- [ ] `[TASK-BE-01]` 핵심 비즈니스/게임/매매 로직 구현
- [ ] `[TASK-BE-02]` 데이터 영속성 및 인터페이스 연동(모의/테스트 환경 기준)

### 프론트엔드 / 클라이언트 UI
- [ ] `[TASK-FE-01]` 주요 화면 및 상태별(로딩/에러/빈값) UI 구현
- [ ] `[TASK-FE-02]` 코어 엔진/API 연동

### 테스트 코드 작성
- [ ] `[TASK-TEST-01]` 단위/통합/시뮬레이션/백테스트 코드 작성

---

## 5. Phase 4: 검증 & 자가 수정 루프 (`QA / Test Engineer`)
- [ ] 단위 테스트 실행 및 통과
- [ ] 통합 / E2E / 시뮬레이션 / 백테스트 실행 및 통과
- [ ] 도메인 특화 엣지 케이스 및 리스크 한도 검증
- [ ] QA 리포트 작성 완료: `docs/04_qa_report.md` (`TEST_STATUS: PASS`)

### 버그 / 실패 트래킹 (테스트 실패 시 자동 기록 → `develop` 루프백)
- [ ] **[BUG-001]** `(시도 1/3)` 실패 테스트명 / 재현 절차 / 추정 원인

---

## 6. Phase 5: 최종 반영 · 출시 · 마케팅 (`HITL Final Gate`)
- [ ] **[DECISION]** 실제 DB 마이그레이션 및 운영 데이터 반영 승인
- [ ] **[DECISION]** 프로덕션 인프라 / 스토어 배포 / 실서비스(실자금) 전환 승인
- [ ] **[DECISION]** 마케팅 런칭 전략 / 카피 / 채널·예산 승인
- [ ] 최종 완료 보고서 발행