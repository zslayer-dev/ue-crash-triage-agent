"""설정값: 모델, 가격, 종료 조건, 경로.

비밀 값은 환경변수(로컬은 .env, 배포는 Streamlit Secrets)에서만 읽는다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 조사 에이전트 기본 모델. 공개 데모는 Gemini 무료 등급으로 돌려 비용을 0으로 만든다.
# 모델 이름이 "gemini-"로 시작하면 Gemini, 아니면 Claude를 쓴다 (llm.provider_for).
# 실험(E1)에서 Claude Haiku/Sonnet/Opus, 다른 Gemini 모델과 비교한다.
INVESTIGATOR_MODEL = os.getenv("INVESTIGATOR_MODEL", "gemini-3.5-flash-lite")
# 검토 에이전트 모델. 비워 두면 조사 모델과 같은 제공자의 가벼운 모델을 쓴다.
REVIEWER_MODEL = os.getenv("REVIEWER_MODEL", "")
DEFAULT_REVIEWER = {"gemini": "gemini-3.5-flash-lite", "anthropic": "claude-haiku-5-5"}

# 첫 항목이 화면 기본값
MODEL_CHOICES = [
    "gemini-3.5-flash-lite", "gemini-4-hydrogen", "gemini-3.8-flash",
    "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5",
]

# Gemini 무료 등급이면 비용을 0으로 기록한다 (토큰은 그대로 기록).
GEMINI_FREE_TIER = os.getenv("GEMINI_FREE_TIER", "true").lower() == "true"
# Gemini 유료 가격, 1M 토큰당 USD (입력, 출력). ai.google.dev 가격 페이지 기준 (2026-12-14 확인).
GEMINI_PRICING = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-3.8-flash": (0.75, 3.75),  # 2027-01-01부터 1.50 / 7.50
}

# 서버 측 거절 폴백("default" 모드)을 지원하는 모델
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}

# 1M 토큰당 USD (입력, 출력). claude-api 스킬의 모델 표 기준(2026-11-03 캐시).
PRICING = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    # 폴백으로 다른 모델이 응답할 수 있어서 대략값으로 둔다.
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-opus-4-8": (5.00, 25.00),
}
# 웹 검색 1회 비용(USD). 확인 필요: 공식 가격 페이지에서 확인 후 수정.
WEB_SEARCH_COST = float(os.getenv("WEB_SEARCH_COST", "0.01"))


@dataclass
class Limits:
    """종료 조건 (PRD 5.3)."""

    max_tool_calls: int = 15
    max_cost_usd: float = 0.30
    max_seconds: float = 180.0
    max_same_call_repeats: int = 2
    max_report_retries: int = 2
    max_review_rounds: int = 1


@dataclass
class AppConfig:
    investigator_model: str = INVESTIGATOR_MODEL
    reviewer_model: str = REVIEWER_MODEL
    effort: str = "medium"
    tool_description_version: str = "v2"  # 실험 E2: v1 | v2
    use_reviewer: bool = True  # 실험 E3
    limits: Limits = field(default_factory=Limits)
    repo_dir: str = ""  # 비어 있으면 DEMO_REPO_DIR 사용 (다중 UE 프로젝트 지원)

    def __post_init__(self) -> None:
        if not self.reviewer_model:
            provider = "gemini" if self.investigator_model.startswith("gemini-") else "anthropic"
            self.reviewer_model = DEFAULT_REVIEWER[provider]

    def resolved_repo_dir(self) -> Path:
        return Path(self.repo_dir).resolve() if self.repo_dir else DEMO_REPO_DIR

    def label(self) -> str:
        base = (
            f"{self.investigator_model}|desc-{self.tool_description_version}"
            f"|review-{'on' if self.use_reviewer else 'off'}"
            f"|max{self.limits.max_tool_calls}"
        )
        if self.repo_dir and Path(self.repo_dir).resolve() != DEMO_REPO_DIR:
            return f"{base}|{Path(self.repo_dir).name}"
        return base


APP_MODE = os.getenv("APP_MODE", "demo").strip().lower()  # demo | internal
DB_PATH = Path(os.getenv("DB_PATH", ROOT / "data" / "runs.sqlite3"))
DEMO_REPO_DIR = Path(os.getenv("DEMO_REPO_DIR", ROOT / "demo_project")).resolve()
SAMPLES_DIR = ROOT / "samples"


def parse_project_dirs(raw: str | None = None) -> dict[str, Path]:
    """PROJECT_DIRS 환경변수를 {이름: 경로} 딕셔너리로 파싱한다.

    형식: "MyGame=D:\\UEProjects\\MyGame;CrashDemo=C:\\...\\demo_project" (세미콜론 구분)
    비어 있으면 DEMO_REPO_DIR 1개를 반환한다.
    """
    spec = os.getenv("PROJECT_DIRS", "") if raw is None else raw
    projects: dict[str, Path] = {}
    for entry in spec.split(";"):
        entry = entry.strip()
        if not entry:
            continue
        if "=" in entry:
            name, path_str = entry.split("=", 1)
            name, path_str = name.strip(), path_str.strip()
        else:
            path_str = entry
            name = Path(path_str).name or path_str
        if path_str:
            projects[name] = Path(path_str).expanduser().resolve()
    if not projects:
        projects[DEMO_REPO_DIR.name] = DEMO_REPO_DIR
    return projects


PROJECT_DIRS = parse_project_dirs()

GITHUB_REPO = os.getenv("GITHUB_REPO", "")  # "owner/name", 데모 저장소 1개
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

MAX_LOG_BYTES = 200 * 1024
# Gemini 무료 등급 일일 한도를 넘지 않도록 낮게 둔다 (실행 1건당 모델 호출 약 7~15회)
DAILY_RUN_LIMIT = int(os.getenv("DAILY_RUN_LIMIT", "20"))

UE_DOC_DOMAINS = ["dev.epicgames.com", "forums.unrealengine.com"]


def cost_of(model: str, usage) -> float:
    """응답 usage로 비용(USD)을 계산한다. 캐시 쓰기 1.25배, 읽기 0.1배."""
    in_price, out_price = PRICING.get(model, PRICING["claude-opus-5-5"])
    get = lambda name: getattr(usage, name, 0) or 0  # noqa: E731
    cost = (
        get("input_tokens") * in_price
        + get("cache_creation_input_tokens") * in_price * 1.25
        + get("cache_read_input_tokens") * in_price * 0.1
        + get("output_tokens") * out_price
    ) / 1_000_000
    server = getattr(usage, "server_tool_use", None)
    if server is not None:
        cost += (getattr(server, "web_search_requests", 0) or 0) * WEB_SEARCH_COST
    return cost


def gemini_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    in_price, out_price = GEMINI_PRICING.get(model, GEMINI_PRICING["gemini-3.5-flash-lite"])
    return (tokens_in * in_price + tokens_out * out_price) / 1_000_000
