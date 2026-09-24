"""같은 사이트 내부 링크를 따라가는 간단한 크롤링 대기열 (게시판 URL 우선)."""

from __future__ import annotations

import heapq
import re
import threading
from typing import Any

from ..core.domains import host_of, registrable_domain
from ..core.models import PageContent, Target, TargetKind
from .html_parser import same_host_links


class CrawlFrontier:
    def __init__(self, config: Any) -> None:
        self.max_depth = int(config.get("crawl.max_depth", 1))
        self.max_pages = int(config.get("crawl.max_pages", 30))
        self.same_host_only = bool(config.get("crawl.same_host_only", True))
        self.priority = [re.compile(p, re.IGNORECASE) for p in config.get("crawl.priority_patterns", []) or []]
        self.exclude = [re.compile(p, re.IGNORECASE) for p in config.get("crawl.exclude_patterns", []) or []]
        self._seen: set[str] = set()
        self._heap: list[tuple[float, int, Target]] = []
        self._counter = 0
        self._scheduled = 0
        self._lock = threading.Lock()

    @staticmethod
    def _key(url: str) -> str:
        return url.split("#", 1)[0].rstrip("/")

    def mark_seen(self, url: str) -> None:
        with self._lock:
            self._seen.add(self._key(url))

    def _score(self, url: str, depth: int) -> float:
        s = float(depth) * 10.0
        for p in self.priority:
            if p.search(url):
                s -= 3.0
        # 상세 글(파라미터 있는 URL) 우선
        if "?" in url:
            s -= 1.0
        return s

    def add_links(self, page: PageContent, parent: Target) -> list[Target]:
        """페이지에서 다음 방문 후보를 추가하고 새로 추가된 대상 목록 반환."""
        if parent.kind != TargetKind.URL or parent.depth >= self.max_depth:
            return []
        seed_host = host_of(page.url)
        seed_site = registrable_domain(seed_host)
        added: list[Target] = []
        with self._lock:
            for url in same_host_links(page):
                key = self._key(url)
                if key in self._seen:
                    continue
                if self.same_host_only and host_of(url) != seed_host:
                    continue
                if not self.same_host_only and registrable_domain(host_of(url)) != seed_site:
                    continue
                if any(p.search(url) for p in self.exclude):
                    continue
                self._seen.add(key)
                t = Target(TargetKind.URL, url, depth=parent.depth + 1, parent=parent.location)
                self._counter += 1
                heapq.heappush(self._heap, (self._score(url, t.depth), self._counter, t))
                added.append(t)
        return added

    def pop_batch(self, limit: int) -> list[Target]:
        out: list[Target] = []
        with self._lock:
            while self._heap and len(out) < limit and self._scheduled < self.max_pages:
                _, _, t = heapq.heappop(self._heap)
                out.append(t)
                self._scheduled += 1
        return out

    @property
    def pending(self) -> int:
        with self._lock:
            return min(len(self._heap), max(0, self.max_pages - self._scheduled))
