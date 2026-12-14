# 평가 결과

_2026-12-14 14:47 · 시나리오 10개_

## 세팅별 비교

| 세팅 | 실행 수 | 완료율 | 분류 정확도 | 위치 정확도 | 환각률 | 형식 정상률 | 평균 시간(초) | 평균 비용($) | 평균 도구 호출 |
|---|---|---|---|---|---|---|---|---|---|
| base | 10 | 100% | 100% | 90% | 0% | 100% | 17.8 | 0.0000 | 4.2 |
| desc-v1 | 10 | 80% | 100% | 90% | 0% | 100% | 18.1 | 0.0000 | 3.3 |
| no-review | 10 | 90% | 90% | 80% | 0% | 90% | 22.9 | 0.0000 | 4.8 |
| max8 | 10 | 70% | 70% | 60% | 0% | 70% | 19.1 | 0.0000 | 4.0 |
| haiku | 10 | 100% | 90% | 100% | 0% | 100% | 25.2 | 0.0048 | 4.3 |

## 실패 사례

| 실행 ID | 세팅 | 시나리오 | 상태 | 분류(예측) | 문제 | 원인 단계 (직접 기입) | 개선 조치 (직접 기입) |
|---|---|---|---|---|---|---|---|
| 5f63f5e626bf | base | S02 | awaiting_approval | GC_DANGLING | 위치 누락 | | |
| 0a90961c9b12 | desc-v1 | S01 | awaiting_approval | ARRAY_OOB | 미완료(awaiting_approval: ) | | |
| 6bc03387e1c3 | desc-v1 | S02 | awaiting_approval | GC_DANGLING | 위치 누락 | | |
| 35542c59aff7 | desc-v1 | S04 | awaiting_approval | NULL_DEREF | 미완료(awaiting_approval: ) | | |
| 60b8ab817a6e | no-review | S02 | awaiting_approval | GC_DANGLING | 위치 누락 | | |
| 4619c220aa6d | no-review | S03 | stopped | - | 미완료(stopped: API 오류: Gemini 429: 429 RESOURCE_EXHAUSTED. {'error': {'code), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| 1ebdb0eb4e5c | max8 | S01 | stopped | - | 미완료(stopped: 도구 호출 8회 (한도 8)), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| ea0969e3f82a | max8 | S02 | awaiting_approval | GC_DANGLING | 위치 누락 | | |
| 5a1cf9610d3b | max8 | S04 | stopped | - | 미완료(stopped: API 오류: Gemini 429: 429 RESOURCE_EXHAUSTED. {'error': {'code), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| 40e804d97483 | max8 | S07 | stopped | - | 미완료(stopped: API 오류: Gemini 429: 429 RESOURCE_EXHAUSTED. {'error': {'code), 분류 오답, 위치 누락, 필드 형식 오염 | | |
| 6e7476700b92 | haiku | S07 | awaiting_approval | NULL_DEREF | 분류 오답 | | |
