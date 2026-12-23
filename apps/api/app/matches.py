"""One current-match policy for galleries, originals, clips and ZIPs."""

from sqlalchemy import select

from app.config import get_settings
from app.db import Media, SearchResult
from app.services.faces import search_threshold


def media_for_search(search):
    query = (
        select(Media)
        .join(SearchResult)
        .where(
            SearchResult.search_id == search.id,
            Media.deleted_at.is_(None),
            Media.status == "ready",
            Media.indexed_epoch == search.epoch,
            Media.indexed_version == Media.drive_version,
        )
    )
    if get_settings().recognition_mode == "direct":
        # Existing sessions and already-built archives must honor a tightened
        # cutoff too, rather than keeping incorrect matches for their full TTL.
        query = query.where(SearchResult.similarity >= search_threshold())
    return query
