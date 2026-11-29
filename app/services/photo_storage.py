"""Persist normalized photos in the configured local image directory."""

import asyncio
import logging
import re
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from app.core.config import settings

logger = logging.getLogger(__name__)


def _path(filename: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}\.jpg", filename):
        raise HTTPException(404, "Photo not found")
    return Path(settings.item_image_dir) / filename


def _write_photo(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    file = temporary_path.open("xb")
    try:
        with file:
            if file.write(data) != len(data):
                raise OSError("Incomplete photo write")
        # Publish only a complete file and keep any existing photo at this path.
        path.hardlink_to(temporary_path)
    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            logger.warning(
                "Could not remove temporary photo %s", temporary_path.name, exc_info=True
            )


async def write_photo(filename: str, data: bytes) -> None:
    path = _path(filename)
    try:
        await asyncio.to_thread(_write_photo, path, data)
    except OSError as error:
        raise HTTPException(503, "Photo storage is temporarily unavailable") from error


async def read_photo(filename: str) -> bytes:
    path = _path(filename)
    try:
        return await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError as error:
        raise HTTPException(404, "Photo not found") from error
    except OSError as error:
        raise HTTPException(503, "Photo storage is temporarily unavailable") from error


async def delete_photo(filename: str) -> None:
    path = _path(filename)
    try:
        await asyncio.to_thread(path.unlink, missing_ok=True)
    except OSError as error:
        raise HTTPException(503, "Photo storage is temporarily unavailable") from error
