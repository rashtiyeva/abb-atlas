from pathlib import Path

from dotenv import load_dotenv


def load_settings() -> None:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env", interpolate=False)
