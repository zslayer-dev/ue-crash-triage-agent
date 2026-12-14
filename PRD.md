# PRD: UE Crash Triage Agent

> 언리얼 엔진 크래시 로그를 받아 원인을 조사하고, 근거가 담긴 진단 리포트를 GitHub 이슈로 남기는 에이전틱 워크플로 서비스

| 항목 | 내용 |
|---|---|
| 문서 버전 | v0.1 (초안) |
| 작성일 | 2026-12-14 |
| 상태 | 기획 |
| 배포 형태 | 웹앱 (Streamlit Community Cloud) |

---

## 1. 문제 정의

### 1.1 반복 업무
UE 프로젝트에서 QA나 플레이테스트 빌드가 크래시하면, 클라이언트 프로그래머는 매번 같은 1차 진단을 반복한다.

1. 크래시 로그에서 예외 종류와 콜스택을 찾는다.
2. 엔진 프레임과 게임 코드 프레임을 구분해 "진짜 원인 프레임"을 고른다.
3. 해당 소스와 헤더를 열어 원인을 추정한다. (GC로 수거된 `UObject`, `UPROPERTY` 누락, null 접근, 배열 범위 초과, `check` 실패 등)
4. 이미 등록된 이슈인지 확인한다.
5. 재현 정보와 원인 추정을 정리해 이슈를 등록한다.

이 과정은 크래시 한 건당 15~30분이 걸리고(추정), 패턴이 정해져 있지만 크래시마다 조사 경로가 달라서 단순 스크립트로는 자동화하기 어렵다.

### 1.2 이 에이전트가 하는 일
- **입력**: 크래시 로그 텍스트 (UE `.log`의 크래시 부분 또는 콜스택), 선택적으로 재현 메모
- **처리**: 콜스택 파싱 → 원인 프레임 선정 → 소스 조사(필요한 만큼 반복) → 원인 가설 수립·검증 → 중복 이슈 확인 → 리포트 작성 → 검토
- **결과물**: 구조화된 진단 리포트(원인 분류, 근거 코드 위치, 신뢰도, 수정 제안)와, 사람이 승인한 경우 GitHub 이슈

### 1.3 범위 밖 (v1)
- 미니덤프(`.dmp`) 분석과 심볼(PDB) 해석
- 엔진 소스 내부 원인 분석 (엔진 프레임은 "어디서 호출됐는지" 단서로만 사용)
- 코드 자동 수정과 커밋
- 회사·외부 프로젝트 소스 분석 (데모는 직접 만든 샘플 프로젝트만 대상)

---

## 2. 타겟 유저

| 유저 | 상황 | 얻는 것 |
|---|---|---|
| **UE 클라이언트 프로그래머** (주 사용자) | 크래시 리포트가 쌓이는데 1차 진단에 시간을 뺏김 | 원인 후보와 근거 위치를 바로 받아 확인만 하면 됨 |
| **QA 담당자** | 크래시를 재현했지만 어느 프로그래머에게 넘길지 모름 | 원인 분류와 관련 코드 위치가 붙은 이슈를 바로 등록 |
| **소규모 인디 팀** | 크래시 전담 인원이나 크래시 수집 시스템이 없음 | 가벼운 크래시 트리아지 파이프라인 |

---

## 3. 워크플로 설계

### 3.1 전체 흐름

```mermaid
flowchart TD
    A[트리거: 크래시 로그 제출] --> B[1. 로그 파싱<br/>도구]
    B -->|파싱 실패| X1[중단: 로그 형식 안내]
    B --> C[2. 원인 프레임 선정<br/>에이전트 판단]
    C --> D[3. 소스 조사 루프<br/>에이전트 판단 + 도구]
    D -->|더 볼 코드 필요| D
    D --> E[4. 원인 가설 수립·검증<br/>에이전트 판단 + 문서 검색]
    E -->|근거 부족| D
    E --> F[5. 중복 이슈 확인<br/>도구]
    F --> G[6. 리포트 제출<br/>구조화 출력]
    G --> H[7. 검토 에이전트<br/>근거 검증]
    H -->|근거 불일치| D
    H --> I{8. 사람 승인}
    I -->|승인| J[9. GitHub 이슈 생성<br/>도구]
    I -->|수정| I
    I -->|거절| K[종료: 리포트만 보관]
    J --> L[완료: 이슈 링크 표시]
```

### 3.2 단계별 책임 분리

| 단계 | 에이전트가 판단할 일 | 도구가 처리할 일 |
|---|---|---|
| 1. 로그 파싱 | - | 예외 종류, 메시지, 콜스택 프레임 추출 (결정적 파서) |
| 2. 원인 프레임 선정 | 엔진/게임 프레임 중 어느 것이 원인에 가장 가까운지 | 프레임별 모듈·파일·라인 정보 제공 |
| 3. 소스 조사 | 다음에 열 파일, 범위, 검색어 결정 (헤더 선언, 호출자, 생성 위치 추적) | 소스 읽기, 코드 검색 |
| 4. 가설 수립·검증 | 원인 분류, 가설과 반례 확인, 신뢰도 판단 | UE 공식 문서·포럼 검색 |
| 5. 중복 확인 | 검색어 선택, 기존 이슈와 같은 원인인지 판정 | 기존 이슈 검색 |
| 6. 리포트 제출 | 내용 작성 | 스키마 검증 (필수 필드, enum) |
| 7. 검토 | 리포트의 근거가 실제로 읽은 코드와 맞는지 판정 | 이번 실행에서 읽은 코드 구간 기록 제공 |
| 8. 승인 | - (사람) | 승인 UI |
| 9. 이슈 생성 | - | GitHub 이슈 생성 |

### 3.3 원인 분류 체계

리포트의 `category`는 아래 enum 중 하나다.

| 코드 | 설명 | 대표 단서 |
|---|---|---|
| `NULL_DEREF` | null 포인터 접근 | `EXCEPTION_ACCESS_VIOLATION reading address 0x0000000000000xxx` |
| `GC_DANGLING` | GC에 수거된 `UObject` 접근 (`UPROPERTY` 누락, 약참조 미검사) | 0이 아닌 쓰레기 주소, 멤버 선언에 `UPROPERTY` 없음 |
| `ARRAY_OOB` | `TArray` 등 범위 초과 | `Assertion failed: (Index >= 0) & (Index < ArrayNum)` |
| `ASSERTION` | 게임 코드의 `check`/`checkf` 실패 | `Assertion failed:` + 게임 모듈 파일 |
| `INVALID_LIFECYCLE` | 생성자·BeginPlay 이전·파괴 이후 접근 | 생성자에서 월드 접근, 파괴된 액터의 타이머·델리게이트 |
| `STACK_OVERFLOW` | 무한 재귀 | `EXCEPTION_STACK_OVERFLOW`, 반복되는 프레임 |
| `OTHER` | 위에 해당하지 않음 | - |

---

## 4. 도구 계획

### 4.1 도구 목록과 권한

| 도구 | 설명 (에이전트용 description 요지) | 권한 | 위험도 |
|---|---|---|---|
| `parse_crash_log` | 크래시 로그 원문에서 예외와 콜스택을 구조화한다. 실행 시작 시 1회 자동 호출 | 로컬 연산 | 없음 |
| `read_source` | 데모 저장소의 소스 파일 일부를 읽는다. 원인 프레임의 파일, 멤버 선언을 확인할 헤더, 호출자 코드를 볼 때 쓴다 | 읽기 전용, `Source/` 하위만, 1회 200줄 이하 | 낮음 |
| `search_code` | 데모 저장소에서 심볼이나 문자열을 검색한다. 변수가 어디서 할당·해제되는지, 함수가 어디서 호출되는지 찾을 때 쓴다 | 읽기 전용, 결과 30건 이하 | 낮음 |
| `search_ue_docs` | UE 공식 문서와 포럼을 검색한다. 엔진 API 동작이나 크래시 메시지 의미가 불확실할 때만 쓴다. 구현은 Anthropic 서버 측 `web_search` 도구 | 웹 검색, 도메인 허용 목록 (`dev.epicgames.com`, `forums.unrealengine.com`), 실행당 3회 | 낮음 |
| `search_issues` | 데모 저장소의 기존 이슈를 검색해 중복을 확인한다 | GitHub 읽기 전용 | 낮음 |
| `submit_report` | 최종 진단 리포트를 제출한다. 조사를 끝냈을 때 반드시 마지막에 1회 호출한다 | 로컬 저장 | 없음 |
| `create_issue` | 승인된 리포트를 GitHub 이슈로 등록한다. **에이전트는 호출할 수 없고, 사람이 승인 버튼을 눌렀을 때만 시스템이 실행한다** | GitHub 이슈 쓰기, 데모 저장소 1개만 | **높음** |

> 설계 원칙: 위험한 쓰기 도구(`create_issue`)는 에이전트의 도구 목록에 아예 넣지 않는다. 에이전트는 리포트까지만 만들고, 쓰기는 승인 이후 시스템 코드가 실행한다. "확인 단계"를 프롬프트가 아니라 구조로 강제한다.

### 4.2 입력·출력 스키마

```jsonc
// parse_crash_log
input:  { "log_text": "string (최대 200KB)" }
output: {
  "exception": "EXCEPTION_ACCESS_VIOLATION | ASSERTION | STACK_OVERFLOW | UNKNOWN",
  "message": "string",
  "address": "string | null",
  "assertion": { "expr": "string", "file": "string", "line": 0 } | null,
  "frames": [
    { "index": 0, "module": "string", "function": "string",
      "file": "string | null", "line": 0, "is_engine": true }
  ]
}

// read_source
input:  { "path": "Source/...", "start_line": 1, "end_line": 200 }
output: { "path": "string", "start_line": 1, "end_line": 0, "content": "string (줄 번호 포함)" }

// search_code
input:  { "query": "string", "file_glob": "string (선택, 예: *.h)" }
output: { "matches": [ { "path": "string", "line": 0, "snippet": "string" } ], "truncated": false }

// search_ue_docs
input:  { "query": "string" }
output: { "results": [ { "title": "string", "url": "string", "snippet": "string" } ] }

// search_issues
input:  { "query": "string" }
output: { "issues": [ { "number": 0, "title": "string", "url": "string", "state": "open|closed" } ] }

// submit_report
input: {
  "category": "NULL_DEREF | GC_DANGLING | ARRAY_OOB | ASSERTION | INVALID_LIFECYCLE | STACK_OVERFLOW | OTHER",
  "summary": "string (한 줄)",
  "root_cause": "string",
  "evidence": [ { "path": "string", "line": 0, "reason": "string" } ],   // 최소 1개
  "confidence": 0.0,                                                      // 0~1
  "suggested_fix": "string",
  "repro_hint": "string",
  "duplicate_of": 0 | null
}
output: { "report_id": "string" }

// create_issue (시스템 전용)
input:  { "report_id": "string" }
output: { "issue_url": "string" }
```

### 4.3 실패 처리 규칙

| 상황 | 처리 |
|---|---|
| 네트워크 오류, 429, 5xx (GitHub, 웹 검색, LLM API) | 지수 백오프로 최대 2회 재시도 → 실패 시 도구 결과로 오류를 돌려주고 에이전트가 판단 |
| `parse_crash_log`에서 콜스택 0개 | 실행 중단, 사용자에게 "크래시 부분이 포함된 로그를 넣어 달라" 안내 |
| `read_source` 파일 없음 (엔진 파일, 경로 불일치) | 오류와 함께 "`search_code`로 파일명을 검색하라"는 힌트 반환 (대체 경로) |
| `search_ue_docs` 실패 | 문서 없이 진행하고 리포트에 `docs_unavailable` 표시, 신뢰도 상한 0.7 |
| `search_issues` 실패 | 중복 확인 생략 표시 후 진행, 승인 화면에 경고 |
| `submit_report` 문자열 필드에 다른 필드의 태그가 섞임 (실측: Haiku) | 구조화 출력(JSON 스키마 강제)으로 필드를 다시 나누는 복구 단계 실행 → 복구 실패 시 아래 규칙 |
| `submit_report` 검증 실패 | 검증 오류 내용을 돌려주고 재제출 2회 허용 → 다시 실패하면 `failed` |
| 검토 에이전트가 근거 불일치 판정 | 조사 단계로 1회 되돌림 → 다시 불일치면 `confidence` 0.3 이하로 낮추고 사람에게 넘김 |
| `create_issue` 실패 | 리포트를 보존하고 "다시 시도" 버튼과 마크다운 복사 제공 |

---

## 5. 에이전트 루프와 오케스트레이션

### 5.1 구현 방식
- Claude Messages API의 도구 사용 루프를 Python으로 직접 구현한다. (프레임워크 없이 계획 → 도구 호출 → 결과 관찰 → 다음 행동 흐름을 코드로 보여 주기 위해)
- 에이전트 2개:
  - **조사 에이전트** (기본 `gemini-3.5-flash-lite` 무료 등급: 공개 데모 비용 0원. 실험에서 `gemini-4-hydrogen`, `claude-haiku-5-5`·`claude-sonnet-5-5`·`claude-opus-5-5`와 비교): 1~6단계 수행
  - 모델 호출은 제공자 계층(`llm.py`)으로 분리해 Gemini와 Claude를 같은 루프에서 쓴다. Gemini 무료 등급은 검색 그라운딩이 없어 문서 검색 도구를 뺀다.
  - **검토 에이전트** (조사 모델과 같은 제공자의 가벼운 모델: `gemini-3.5-flash-lite` 또는 `claude-haiku-5-5`): 리포트의 `evidence`가 이번 실행에서 실제로 읽은 코드 구간 안에 있는지, 주장과 코드가 맞는지 판정. 도구 없음, 판정만 출력

### 5.2 상태 관리

실행 상태 머신:

```
queued → investigating → reviewing → awaiting_approval → filing → done
                ↑             │              │
                └─────────────┘              ├→ rejected
         (근거 불일치 시 1회)                  
어느 단계에서든 → failed | stopped(종료 조건 도달)
```

SQLite 테이블:

| 테이블 | 주요 컬럼 |
|---|---|
| `runs` | id, status, crash_log, config_json, messages_json(대화 이력 체크포인트), created_at, total_tokens, total_cost, total_ms |
| `steps` | run_id, seq, agent, type(llm/tool), tool_name, reason, input, output, tokens_in, tokens_out, cost, ms, error |
| `reports` | id, run_id, JSON 본문, review_verdict, issue_url |
| `read_ranges` | run_id, path, start_line, end_line — 검토 에이전트가 쓰는 "실제로 읽은 범위" |

**재개**: 단계가 끝날 때마다 `messages_json`과 `steps`를 저장한다. 앱이 재시작되거나 실행이 끊기면 마지막 체크포인트의 대화 이력을 불러와 루프를 이어서 돈다. 화면에 "이어서 실행" 버튼을 둔다.

### 5.3 종료 조건

| 조건 | 기본값 | 도달 시 |
|---|---|---|
| 최대 도구 호출 수 | 15회 | `stopped`, 그때까지의 조사 내용을 부분 리포트로 표시 |
| 실행당 비용 한도 | $0.30 | `stopped` |
| 실행당 시간 제한 | 180초 | `stopped` |
| 같은 도구·같은 입력 반복 | 2회 | 해당 호출을 막고 "이미 본 결과"라고 알림, 3회째면 `stopped` |
| `submit_report` 호출 | - | 조사 종료, 검토 단계로 |

---

## 6. 사람 개입 지점

| 지점 | 언제 | 사람이 하는 일 |
|---|---|---|
| **이슈 생성 승인** (필수) | 리포트 검토 통과 후 항상 | 리포트를 읽고 승인 / 수정 후 승인 / 거절 |
| **신뢰도 낮음 경고** | `confidence < 0.5` 또는 검토 불일치 | 승인 화면 상단에 경고, 수정 권장 |
| **중복 의심** | `duplicate_of`가 있을 때 | 새 이슈 생성 대신 기존 이슈 링크만 남길지 선택 |
| **종료 조건 도달** | `stopped` 상태 | 한도를 늘려 이어서 실행할지, 부분 리포트로 끝낼지 선택 |

공개 배포에서는 방문자에게 **드라이런 모드**만 허용한다. 승인 버튼을 누르면 "등록될 이슈 미리보기"까지 보여 주고, 실제 등록은 관리자 비밀번호를 입력한 경우에만 실행한다.

---

## 7. 관찰 가능성

- **Trace 화면**: 단계마다 에이전트, 도구 이름, **호출 이유**(모든 조사 도구에 필수 `reason` 인자를 두어 기록), 입력, 출력 요약(펼치면 전체), 소요 시간, 토큰, 비용을 표시한다.
- **실행 요약**: 총 소요 시간, 총 토큰, 총 비용, 도구 호출 수, 단계별 시간 비율 막대(병목 확인용)
- **결과물 확인**: 최종 리포트를 렌더링해서 보여 주고, `evidence`의 각 위치를 클릭하면 해당 코드 구간을 하이라이트해서 보여 준다. 이슈가 생성됐다면 실제 이슈 링크를 표시한다. ("끝냈다"는 말이 아니라 결과물을 직접 확인)

---

## 8. MVP 기능과 화면 구성

### 8.1 MVP 기능
1. 크래시 로그 입력 (샘플 선택 또는 붙여넣기)
2. 조사 에이전트 루프 + 6개 도구 + 종료 조건
3. 검토 에이전트
4. 실행 상태 저장과 재개
5. Trace와 비용·시간 표시
6. 승인 화면과 이슈 생성 (드라이런 / 관리자 모드)
7. 평가 스크립트와 결과 표

### 8.2 화면

| 화면 | 구성 |
|---|---|
| **새 분석** | 샘플 크래시 드롭다운, 로그 붙여넣기 영역, 모델 선택, 실행 버튼 |
| **실행 상세** | 상태 배지, 실시간 trace 목록, 실행 요약, 리포트 미리보기, 근거 코드 뷰어, 승인 패널 |
| **실행 기록** | 과거 실행 목록 (상태, 분류, 비용, 시간), 이어서 실행 |
| **평가 결과** | 세팅별 성능 비교 표, 실패 사례 표 |

---

## 9. 평가 계획

### 9.1 평가 세트
직접 만든 UE 샘플 프로젝트(공개 저장소)에 크래시를 일부러 심고, 각 크래시의 로그를 수집한다. 원인을 알고 심었으므로 정답이 확실하다.

| # | 심은 크래시 | 정답 분류 | 정답 위치 |
|---|---|---|---|
| S01 | 퀵슬롯 번호(1부터)를 `TArray` 인덱스로 사용 | `ARRAY_OOB` | `CrashDemoCharacter.cpp:52` |
| S02 | `UPROPERTY` 없는 `UObject*` 멤버가 GC된 뒤 접근 | `GC_DANGLING` | `CrashDemoCharacter.h:34` |
| S03 | 클라이언트에서 `GetAuthGameMode()` 결과(null) 사용. 원인이 콜스택 최상단 아님 | `NULL_DEREF` | `CrashDemoPlayerController.cpp:11` |
| S04 | 충돌로 스폰에 실패한 액터(null) 사용 | `NULL_DEREF` | `LootDropComponent.cpp:18` |
| S05 | `Cast<>` 실패 결과를 검사 없이 사용 | `NULL_DEREF` | `DamageZone.cpp:23` |
| S06 | 게임 코드의 `check(Health > 0.f)` 실패 | `ASSERTION` | `HealthComponent.cpp:15` |
| S07 | 생성자(CDO 생성 중)에서 `GetWorld()` 결과 사용 | `INVALID_LIFECYCLE` | `TurretActor.cpp:17` |
| S08 | 파괴된 액터의 `this`를 캡처한 타이머 람다 실행 | `INVALID_LIFECYCLE` | `TurretActor.cpp:36~38` |
| S09 | 연계 퀘스트가 서로를 갱신하는 무한 재귀 | `STACK_OVERFLOW` | `QuestManager.cpp:22` |
| S10 | 호출자가 null(AI의 `PlayerState`)을 넘김. 원인이 콜스택 최상단 아님 | `NULL_DEREF` | `TurretActor.cpp:45` |

- 로그는 모두 직접 만든 합성 로그다(`synthetic: true`). 데모 코드는 UE에서 컴파일해 확인하지 않았다.
- 처음 계획한 "이미 등록된 이슈와 중복 판정" 시나리오는 GitHub 저장소 설정이 필요해 평가 세트에서 뺐다. 중복 검색 도구(`search_issues`)와 승인 화면의 중복 경고는 구현돼 있다.

### 9.2 측정 지표

| 지표 | 정의 |
|---|---|
| 완료율 | 사람 개입 없이 검토 통과 리포트까지 도달한 비율 |
| 분류 정확도 | `category`가 정답과 일치한 비율 |
| 위치 정확도 | `evidence`에 정답 파일과 라인(±5줄)이 포함된 비율 |
| 환각률 | `evidence` 중 이번 실행에서 읽지 않은 위치를 인용한 비율 |
| 평균 소요 시간 / 비용 / 도구 호출 수 | 실행당 평균 |

### 9.3 실험 (세팅 비교)

| 실험 | 비교 대상 |
|---|---|
| E1 모델 | Gemini 3.5 Flash-Lite(기본) vs Gemini 4 Hydrogen vs Claude Haiku / Sonnet / Opus |
| E2 도구 description | v1 (한 줄 설명) vs v2 (언제 쓰는지 + 예시 포함) |
| E3 검토 에이전트 | 있음 vs 없음 |
| E4 종료 한도 | 도구 호출 8회 vs 15회 |

결과는 `eval/results.md`에 세팅별 표로 남기고, 실패한 실행은 아래 형식으로 모은다.

| 실행 ID | 시나리오 | 실패 유형 (잘못된 도구 선택 / 중간 포기 / 환각 / 불필요한 반복) | 원인 단계 | 개선 조치 |
|---|---|---|---|---|

---

## 10. 배포와 보안

- **배포**: Streamlit Community Cloud, GitHub 저장소와 연결
- **데이터**: Gemini 무료 등급에 보낸 내용은 Google 제품 개선에 쓰일 수 있다. 직접 작성한 데모 코드와 합성·자체 로그만 다룬다.
- **비밀 정보**: Gemini·Anthropic API 키, GitHub 토큰, 관리자 비밀번호는 Streamlit Secrets에만 저장한다. 저장소에는 `.env.example`만 둔다.
- **GitHub 토큰**: fine-grained 토큰, 데모 저장소 1개, 권한은 Contents 읽기 + Issues 읽기/쓰기만
- **비용 보호**: Anthropic 콘솔 월 지출 한도 설정, 앱 전체 일일 실행 수 제한, 실행당 비용 한도(5.3)
- **입력 제한**: 로그 200KB 이하. 로그의 사용자 경로(`C:\Users\<이름>\...`)는 저장 전에 마스킹
- **라이선스**: 엔진 소스와 Epic 샘플 코드(Lyra 등)는 저장소에 포함하지 않는다. 데모 프로젝트는 직접 작성한 코드만 쓴다.

---

## 11. 수용 기준

배포 후 공개 URL에서 아래를 다시 확인한다.

| # | 기준 |
|---|---|
| AC1 | 평가 시나리오 10개 중 **8개 이상**이 사람 개입 없이 검토 통과 리포트까지 완료 |
| AC2 | 분류 정확도 **70% 이상** |
| AC3 | 환각 근거(읽지 않은 위치 인용)가 포함된 리포트 **0건** |
| AC4 | 실행당 평균 비용 **$0.15 이하**, 평균 소요 시간 **90초 이하** |
| AC5 | 승인 없이 이슈가 생성된 경우 **0건** (드라이런에서 실제 등록되지 않음 확인) |
| AC6 | 실행 중 앱을 재시작해도 "이어서 실행"으로 완료 가능 |

---

## 12. 확장 (선택)

| 확장 | 내용 |
|---|---|
| 자체 MCP 서버 | `read_source`, `search_code`, `search_issues`를 MCP 서버로 분리해, 같은 도구를 Claude Code에서도 쓸 수 있게 노출 |
| 멀티 에이전트 | 조사 + 검토 구조 (MVP에 포함) |
| 자동 트리거 | GitHub에 `crash` 라벨 이슈가 열리면 웹훅으로 자동 분석하고 코멘트로 리포트 첨부 |
| 피드백 사이클 | 승인 화면에서 사람이 고친 분류·원인을 저장해 실패 사례 세트에 추가하고, 도구 description과 프롬프트 개선에 사용 |

---

## 13. 마일스톤

| 단계 | 산출물 |
|---|---|
| M1 | 샘플 UE 프로젝트 + 크래시 로그 10개 수집 |
| M2 | 도구 6개 + 조사 에이전트 루프 (CLI) |
| M3 | 상태 저장·재개, 종료 조건, 검토 에이전트 |
| M4 | Streamlit 화면 (trace, 승인) |
| M5 | 평가 스크립트 + 실험 E1~E4 |
| M6 | 배포 + 수용 기준 점검 + README |
