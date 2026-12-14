# 평가 결과

_2026-12-14 15:31 · 시나리오 10개_

## 세팅별 비교

| 세팅 | 실행 수 | 완료율 | 분류 정확도 | 위치 정확도 | 환각률 | 형식 정상률 | 평균 시간(초) | 평균 비용($) | 평균 도구 호출 |
|---|---|---|---|---|---|---|---|---|---|
| base | 10 | 100% | 100% | 90% | 0% | 100% | 20.1 | 0.0000 | 3.5 |
| desc-v1 | 10 | 100% | 100% | 100% | 0% | 100% | 23.6 | 0.0000 | 3.4 |
| no-review | 10 | 100% | 100% | 90% | 0% | 100% | 19.1 | 0.0000 | 3.4 |
| max8 | 10 | 20% | 10% | 10% | 0% | 20% | 169.2 | 0.0000 | 2.6 |
| haiku | 10 | 100% | 90% | 100% | 0% | 100% | 24.8 | 0.0048 | 4.7 |

## 실패 사례

| 실행 ID | 세팅 | 시나리오 | 상태 | 분류(예측) | 문제 | 원인 단계 (직접 기입) | 개선 조치 (직접 기입) |
|---|---|---|---|---|---|---|---|
| bb7bb277724c | base | S02 | awaiting_approval | GC_DANGLING | 위치 누락 | | |
| a22abcaf65e3 | no-review | S02 | awaiting_approval | GC_DANGLING | 위치 누락 | | |
| b0d77f18523b | max8 | S01 | stopped | - | 미완료(stopped: 도구 호출 8회 (한도 8)), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| d1075dedaa39 | max8 | S02 | awaiting_approval | NULL_DEREF | 분류 오답, 위치 누락 | | |
| 91497eab8a44 | max8 | S04 | stopped | - | 미완료(stopped: API 오류: Gemini 429: 429 RESOURCE_EXHAUSTED. {'error': {'code), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| 344680cdc9fd | max8 | S05 | stopped | - | 미완료(stopped: API 오류: Gemini 429: 429 RESOURCE_EXHAUSTED. {'error': {'code), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| 2cc942c20b5f | max8 | S06 | stopped | - | 미완료(stopped: 시간 244초 (한도 180초)), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| a32efecb6f76 | max8 | S07 | stopped | - | 미완료(stopped: API 오류: Gemini 429: 429 RESOURCE_EXHAUSTED. {'error': {'code), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| 8f8419137dfe | max8 | S08 | stopped | - | 미완료(stopped: API 오류: Gemini 429: 429 RESOURCE_EXHAUSTED. {'error': {'code), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| f7978d97907f | max8 | S09 | stopped | - | 미완료(stopped: 시간 183초 (한도 180초)), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| df96de184728 | max8 | S10 | stopped | - | 미완료(stopped: 시간 182초 (한도 180초)), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| ee1ad7058ba6 | haiku | S07 | awaiting_approval | NULL_DEREF | 분류 오답 | | |
