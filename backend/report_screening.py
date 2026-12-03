"""Compare evidence from the project's storage and flag reports for human review."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from io import BytesIO
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageOps, ImageStat, UnidentifiedImageError

from config import get_settings
from database import supabase_admin

logger = logging.getLogger("civiclens.screening")
MAX_BYTES = 12 * 1024 * 1024


def photo_fingerprint(raw):
    """64-bit difference hash. Untextured images have too little information to match."""
    try:
        with Image.open(BytesIO(raw)) as original:
            if original.width * original.height > 24_000_000:
                return None
            thumb = ImageOps.exif_transpose(original).convert("L").resize((9, 8), Image.Resampling.LANCZOS)
            if ImageStat.Stat(thumb).stddev[0] < 8:
                return None
            pixels = list(thumb.tobytes())
            bits = "".join("1" if pixels[y * 9 + x] > pixels[y * 9 + x + 1] else "0"
                           for y in range(8) for x in range(8))
            return bits if 5 <= bits.count("1") <= 59 else None
    except (UnidentifiedImageError, ValueError, OSError, Image.DecompressionBombError):
        return None


async def storage_fingerprint(client, url):
    if not url:
        return None
    source, project = urlsplit(url), urlsplit(get_settings().supabase_url)
    if (source.scheme, source.netloc) != (project.scheme, project.netloc) or not source.path.startswith(
        "/storage/v1/object/public/complaint-photos/"
    ):
        return None
    async with client.stream("GET", url) as response:
        if response.status_code in (400, 404, 410):
            return None
        response.raise_for_status()
        raw = bytearray()
        async for part in response.aiter_bytes():
            raw.extend(part)
            if len(raw) > MAX_BYTES:
                return None
    return await asyncio.to_thread(photo_fingerprint, raw)


async def poll_report_screening():
    # Each pass pages forward so a temporarily unavailable photo never blocks later tickets.
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            cursor = None
            try:
                while True:
                    cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
                    query = (supabase_admin.table("complaints").select("id,photo_url")
                             .is_("screened_at", "null").gte("created_at", cutoff).order("id").limit(20))
                    if cursor:
                        query = query.gt("id", cursor)
                    records = (await asyncio.to_thread(query.execute)).data
                    for record in records:
                        try:
                            bits = await storage_fingerprint(client, record["photo_url"])
                            rpc = supabase_admin.rpc("screen_civic_report", {"p_report": record["id"], "p_hash": bits})
                            await asyncio.to_thread(rpc.execute)
                        except Exception as exc:
                            logger.warning("Will retry screening ticket %s (%s)", record["id"], type(exc).__name__)
                    if len(records) < 20:
                        break
                    cursor = records[-1]["id"]
            except Exception as exc:
                logger.warning("Screening queue unavailable (%s). Check migration 005.", type(exc).__name__)
                await asyncio.sleep(45)
            await asyncio.sleep(8)
