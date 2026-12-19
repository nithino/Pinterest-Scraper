"""Request models. Every tunable is Optional: None => server default (see /v1/config)."""
from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

Mode = Literal["search", "board", "pin", "related"]


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode = Field(description=(
        "search = keyword search; board = a board URL; pin = specific pin ids/URLs; "
        "related = visually similar pins for a pin id"))
    target: Union[str, list[str]] = Field(description=(
        "search: query (or list of queries); board: board URL(s); "
        "pin/related: pin id(s) or pin URL(s)"))
    limit: Optional[int] = Field(None, ge=1, description="Max pins per target")
    download: Optional[bool] = Field(None, description="Download original-quality images to disk")
    details: Optional[bool] = Field(None, description="Per-pin detail fetch (accurate saves/likes/comments; slower)")
    dedup: Optional[bool] = Field(None, description="Skip pins already seen in earlier jobs (persisted)")
    workers: Optional[int] = Field(None, ge=1, description="Concurrent threads for details+downloads")
    delay: Optional[float] = Field(None, ge=0, description="Seconds between API pages")
    jitter: Optional[float] = Field(None, ge=0, le=30, description="Random extra seconds on every sleep")
    batch_size: Optional[int] = Field(None, ge=1, le=500, description="Save metadata to disk every N pins")
    min_width: Optional[int] = Field(None, ge=0, description="Skip image download below this width")
    min_height: Optional[int] = Field(None, ge=0, description="Skip image download below this height")
    proxy: Optional[str] = Field(None, description="Proxy URL or comma list (only if server allows request proxies)")
