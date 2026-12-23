from datetime import datetime
from pathlib import Path

from knowledge_base_service.scraper.models import DiscoveredPage, PageSnapshot


def load_snapshot(
    page: DiscoveredPage,
    snapshot_path: Path,
    captured_at: datetime | None = None,
) -> PageSnapshot:
    html = snapshot_path.read_text(encoding="utf-8-sig")

    if not html.strip():
        raise ValueError(f"Empty HTML snapshot: {snapshot_path}")

    return PageSnapshot(
        page=page,
        html=html,
        captured_at=captured_at,
    )
