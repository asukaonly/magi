"""Preconditions for product writes that act on a client snapshot."""

import os

from fastapi import Header, HTTPException


async def check_expected_data_epoch(
    x_magi_data_epoch: str | None = Header(default=None, min_length=1, max_length=128),
) -> None:
    """Reject a write scoped to an earlier service data generation."""
    if x_magi_data_epoch is not None and x_magi_data_epoch != os.environ.get("MAGI_DATA_EPOCH"):
        raise HTTPException(status_code=409, detail="Service data epoch changed")
