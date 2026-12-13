"""L1 review queue stub for the model-gateway integration point (S5-GW).

The real deployment calls S5-GW; this PoC records pushes in memory so tests can
assert reviewer/level/payload.  Nothing leaves the process.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ReviewItem:
    task_id: str
    visit_id: str
    version: int
    level: str
    reviewer_id: str
    source: str


class ReviewQueue(Protocol):
    def push(self, item: ReviewItem) -> None: ...


@dataclass
class InMemoryReviewQueue:
    items: list[ReviewItem] = field(default_factory=list)

    def push(self, item: ReviewItem) -> None:
        self.items.append(item)

    def clear(self) -> None:
        self.items.clear()


REVIEW_QUEUE = InMemoryReviewQueue()
