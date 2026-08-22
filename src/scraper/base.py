"""Abstract base class for job scrapers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from src.storage.models import Job


class BaseScraper(ABC):
    """Every platform scraper must implement these methods."""

    platform_name: str = "unknown"

    @abstractmethod
    def search(
        self,
        keyword: str,
        city: str = "",
        pages: int = 3,
        **kwargs: Any,
    ) -> list[Job]:
        """Search for jobs and return a list of Job objects."""
        ...

    @abstractmethod
    def get_job_detail(self, url: str) -> Job | None:
        """Fetch full detail for a single job listing."""
        ...
