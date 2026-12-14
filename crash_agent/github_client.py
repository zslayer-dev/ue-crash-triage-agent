"""GitHub REST 호출 (데모 저장소 1개로 한정).

- search_issues: 읽기 전용, 에이전트가 쓴다
- create_issue: 쓰기, 에이전트에게는 주지 않고 승인 이후 시스템 코드만 호출한다
"""
from __future__ import annotations

import time

import requests

from .config import GITHUB_REPO, GITHUB_TOKEN

API = "https://api.github.com"
TIMEOUT = 15


class GitHubUnavailable(Exception):
    pass


def _headers() -> dict[str, str]:
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if GITHUB_TOKEN:
        h["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return h


def _request(method: str, url: str, **kw) -> requests.Response:
    """네트워크 오류, 429, 5xx는 지수 백오프로 최대 2회 재시도 (PRD 4.3)."""
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.request(method, url, headers=_headers(), timeout=TIMEOUT, **kw)
            if resp.status_code == 429 or resp.status_code >= 500:
                last_exc = GitHubUnavailable(f"HTTP {resp.status_code}")
            else:
                return resp
        except requests.RequestException as e:
            last_exc = e
        if attempt < 2:
            time.sleep(2 ** attempt)
    raise GitHubUnavailable(str(last_exc))


def search_issues(query: str) -> list[dict]:
    if not GITHUB_REPO:
        raise GitHubUnavailable("GITHUB_REPO가 설정되지 않았어요")
    q = f"repo:{GITHUB_REPO} is:issue {query}"
    resp = _request("GET", f"{API}/search/issues", params={"q": q, "per_page": 10})
    if resp.status_code != 200:
        raise GitHubUnavailable(f"HTTP {resp.status_code}: {resp.text[:200]}")
    return [
        {"number": i["number"], "title": i["title"], "url": i["html_url"], "state": i["state"]}
        for i in resp.json().get("items", [])
    ]


def create_issue(title: str, body: str, labels: list[str]) -> str:
    if not (GITHUB_REPO and GITHUB_TOKEN):
        raise GitHubUnavailable("GITHUB_REPO 또는 GITHUB_TOKEN이 설정되지 않았어요")
    resp = _request("POST", f"{API}/repos/{GITHUB_REPO}/issues",
                    json={"title": title, "body": body, "labels": labels})
    if resp.status_code not in (200, 201):
        raise GitHubUnavailable(f"HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.json()["html_url"]
