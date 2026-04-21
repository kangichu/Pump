"""
Batch chunking utilities for streaming large result sets without loading
everything into memory at once.
"""
from __future__ import annotations

from typing import Any, Generator, Iterator


def chunk_list(items: list[Any], size: int) -> Generator[list[Any], None, None]:
    """Yield successive *size*-sized chunks from *items*."""
    for i in range(0, len(items), size):
        yield items[i : i + size]


def row_batch_iterator(
    fetch_fn,
    total_rows: int,
    batch_size: int = 1000,
) -> Iterator[tuple[list, int, int]]:
    """
    Iterate over rows in batches by calling *fetch_fn(offset, limit)*.

    Yields ``(rows, offset, total)`` tuples so callers can track progress.

    Parameters
    ----------
    fetch_fn:
        Callable(offset: int, limit: int) -> list[tuple]
    total_rows:
        Total number of rows expected (used for progress calculation).
    batch_size:
        Number of rows to fetch per call.
    """
    offset = 0
    while offset < total_rows:
        rows = fetch_fn(offset, batch_size)
        if not rows:
            break
        yield rows, offset, total_rows
        offset += len(rows)
