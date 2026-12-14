# UE Crash Triage Agent

언리얼 엔진 크래시 로그를 받아 원인을 조사하고, 근거가 담긴 진단 리포트를 사람이 승인하면 GitHub 이슈로 등록하는 에이전틱 워크플로 서비스입니다.

- 기획 문서: [PRD.md](PRD.md)
- 배포 URL: https://ue-crash-triage-agent-a65uicna4uuhg3twh8bzik.streamlit.app/ (Gemini 무료 키로 동작, 하루 실행 20회 제한, 이슈 등록은 드라이런)

## 동작 개요

```
크래시 로그 → 파싱(결정적) → 조사 에이전트 루프 ⟲ (read_source / search_code / web_search / search_issues)
           → submit_report → 검토(근거 위치 검사 + 검토 에이전트) → 🙋 사람 승인 → GitHub 이슈
```

| 구성 | 위치 |
|---|---|
| 에이전트 루프, 상태 머신, 종료 조건, 재개 | `crash_agent/agent.py` |
| 모델 제공자 계층 (Gemini / Claude) | `crash_agent/llm.py` |
| 도구 정의(스키마·description)와 실행기, 권한 제한 | `crash_agent/tools.py` |
| 크래시 로그 파서 | `crash_agent/log_parser.py` |
| 상태 저장(SQLite): runs / steps(trace) / reports / read_ranges | `crash_agent/db.py` |
| GitHub 이슈 검색·등록 (재시도 포함) | `crash_agent/github_client.py` |
| 웹 화면 (새 분석 / 실행 상세 / 실행 기록 / 평가 결과) | `app.py` |
| 평가 세트와 실행기 | `eval/` |
| 분석 대상 데모 UE 프로젝트 (버그를 심은 샘플 코드) | `demo_project/` |

### 안전장치
- **이슈 생성 도구는 에이전트에게 주지 않습니다.** 에이전트는 리포트까지만 만들고, 승인 버튼을 누르면 앱 코드가 등록합니다.
- 관리자 비밀번호가 없으면 승인해도 **드라이런**(등록될 이슈 미리보기)만 합니다.
- 소스 도구는 `demo_project/Source/` 아래만 읽기 전용으로 접근합니다. 문서 검색은 `dev.epicgames.com`, `forums.unrealengine.com`만 허용합니다.
- 기본 조사 모델은 **Gemini 무료 등급 `gemini-3.5-flash-lite`**예요(공개 데모 비용 0원). 화면의 실행 설정이나 `INVESTIGATOR_MODEL` 환경변수로 다른 Gemini 모델이나 Claude(`claude-haiku-5-5` 등)로 바꿀 수 있어요.
- Gemini 무료 등급은 Google 검색 그라운딩을 지원하지 않아서, Gemini로 실행할 때는 UE 문서 검색 도구가 빠져요. 또 무료 등급에 보낸 내용은 Google 제품 개선에 쓰일 수 있어요. 이 저장소는 직접 작성한 데모 코드만 다루지만, **회사 코드나 로그는 넣지 마세요.**
- 종료 조건: 도구 호출 15회, 실행당 $0.30, 180초, 같은 호출 반복. 도달하면 `stopped`가 되고 "이어서 실행"으로 재개할 수 있습니다.
- 일일 실행 수 제한(`DAILY_RUN_LIMIT`).

## 로컬 실행

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # 값 채우기
streamlit run app.py
```

- `GEMINI_API_KEY`: [Google AI Studio](https://aistudio.google.com)에서 발급합니다 (기본 모델용, 무료 등급).
- `ANTHROPIC_API_KEY`: Claude 모델을 고를 때만 필요합니다. [Claude Console](https://platform.claude.com)에서 발급하고, 공개 배포 전에 **월 지출 한도**를 낮게 설정하세요.

## 평가

```powershell
python -m eval.run_eval --configs base
python -m eval.run_eval --configs base gemini-hydrogen haiku sonnet opus desc-v1 no-review max8
```

결과는 `eval/results.md`(세팅별 비교 표, 실패 사례 표)와 `eval/results.csv`에 저장되고, 앱의 "평가 결과" 화면에서도 볼 수 있습니다. 실제 API를 호출하므로 세팅 수 × 시나리오 수만큼 비용이 듭니다.

> `samples/`의 로그 10개는 데모 코드에 맞춰 손으로 작성한 **합성 로그**입니다(시나리오 목록은 PRD 9.1). 실제 로그로 바꾸려면 데모 프로젝트를 UE에서 빌드해 크래시를 내고 로그를 수집해 교체하세요.

## 수용 기준 점검 (2026-12-14)

PRD 11절의 수용 기준을 평가 결과(`eval/results.md`, 기본 설정 `base`)와 배포된 앱에서 다시 확인했습니다.

| 기준 | 목표 | 결과 | 확인 방법 |
|---|---|---|---|
| AC1 완료율 | 시나리오 10개 중 8개 이상 | ✅ 10/10 | 평가 `base` |
| AC2 분류 정확도 | 70% 이상 | ✅ 100% (Haiku 90% → 분류 규칙 보완 후 재측정 6/6) | 평가 `base`, `haiku` |
| AC3 환각 근거 | 0건 | ✅ 0건 (설정 5개, 50회 전체) | 근거 위치 검사 (읽은 줄 범위 대조) |
| AC4 비용·시간 | 평균 $0.15 이하, 90초 이하 | ✅ $0 (무료 등급), 20.1초 / Haiku $0.0048, 24.8초 | 평가 `base`, `haiku` |
| AC5 승인 없는 이슈 생성 | 0건 | ✅ 0건 | 배포 앱에서 샘플 1번 실행 → 승인 → "드라이런: 실제로 등록하지 않았어요" 확인 |
| AC6 재시작 후 이어서 실행 | 완료 가능 | ⚠️ 로컬에서만 확인 | 로컬: 중단된 실행을 저장된 대화 기록으로 재개해 완료(오프라인 테스트). 배포 환경은 재시작하면 SQLite가 초기화되어 재시작 전 실행은 사라짐. 같은 세션 안에서 중단된 실행의 "이어서 실행"은 가능 |

배포 앱 확인 (샘플 1번, Gemini 3.5 Flash-Lite): 4.7초, 도구 호출 4회, 분류 ARRAY_OOB, 신뢰도 0.9, 검토 통과. 근거 위치 `CrashDemoCharacter.cpp:52`, `InventoryComponent.cpp:12`가 정답과 일치합니다.

> 알려진 한계: Gemini 무료 등급은 하루 요청 500회로 제한됩니다(설정 1개 × 시나리오 10개 ≈ 80~100회). 한도를 다 쓰면 배포 앱도 다음 날까지 실행이 멈추며, 앱은 이유를 안내하고 실행을 중단합니다. 실패 사례와 개선 과정은 [eval/failure_log.md](eval/failure_log.md)에 있습니다.

## 배포 (Streamlit Community Cloud)

1. 이 저장소를 GitHub에 공개로 올립니다.
2. [share.streamlit.io](https://share.streamlit.io)에서 **Create app** → 이 저장소, 브랜치 `main`, 메인 파일 `app.py`를 고릅니다.
3. **Advanced settings**에서 Python 버전을 3.12로 고르고, **Secrets**에 `.streamlit/secrets.toml.example` 형식으로 값을 넣습니다. 최소한 `GEMINI_API_KEY`만 있으면 기본 모델로 동작합니다.
4. Deploy를 누르면 `https://<이름>.streamlit.app` 주소가 생깁니다. 이 주소를 README 맨 위 "배포 URL"에 적습니다.

공개 데모 보호 장치: 동시에 한 실행만 돌고(나머지는 대기 안내), 하루 실행 수는 `DAILY_RUN_LIMIT`(기본 20)로 제한되며, 관리자 비밀번호 없이는 이슈를 실제로 등록하지 않습니다.

주의: Community Cloud의 파일 시스템은 재시작 시 초기화되므로 SQLite 실행 기록도 사라집니다. 데모 용도로는 충분하지만, 오래 보관하려면 외부 DB가 필요합니다.

## 라이선스 주의

이 저장소에는 엔진 소스나 Epic 샘플 코드(Lyra 등)를 넣지 않습니다. `demo_project/`는 직접 작성한 코드입니다.
