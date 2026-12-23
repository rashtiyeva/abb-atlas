from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True, slots=True)
class ScraperConfig:
    base_url: str = "https://abb-bank.az"
    request_timeout: float = 30.0
    data_dir: Path = PROJECT_ROOT / "data"
    crawl_collections: tuple[str, ...] = (
        "CC-MAIN-2026-51",
        "CC-MAIN-2026-47",
        "CC-MAIN-2026-43",
        "CC-MAIN-2026-39",
    )

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"
