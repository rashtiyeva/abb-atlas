import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

from knowledge_base_service.rag.chunking import chunk_document
from knowledge_base_service.scraper.config import ScraperConfig


def build_chunks(inputs, output):
    if not inputs or output.resolve() in {p.resolve() for p in inputs}:
        raise ValueError("Provide input JSONL files distinct from the output")
    output.parent.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    temporary = None
    try:
        with NamedTemporaryFile(
            "w", dir=output.parent, encoding="utf-8", delete=False
        ) as file:
            temporary = Path(file.name)
            for path in inputs:
                with path.open(encoding="utf-8-sig") as source:
                    for line in source:
                        if not line.strip():
                            continue
                        for chunk in chunk_document(json.loads(line)):
                            file.write(json.dumps(chunk, ensure_ascii=False) + "\n")
                            counts[chunk["metadata"]["content_type"]] += 1
        if not counts:
            raise ValueError("No indexable content found")
        temporary.replace(output)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
    return counts


def main():
    config = ScraperConfig()
    parser = argparse.ArgumentParser(
        description="Chunk HTML and PDF JSONL for retrieval"
    )
    parser.add_argument(
        "inputs", nargs="*", type=Path, help="Optional explicit JSONL paths"
    )
    parser.add_argument(
        "--output", type=Path, default=config.processed_dir / "chunks.jsonl"
    )
    args = parser.parse_args()
    paths = args.inputs
    if not paths:
        paths = [config.processed_dir / "abb_pages.jsonl"]
        manifest = config.raw_dir / "pdfs" / "manifest.json"
        if manifest.exists():
            documents = json.loads(manifest.read_text(encoding="utf-8"))["documents"]
            paths.extend(
                config.processed_dir / "pdfs" / item["output"]
                for item in documents.values()
                if item.get("output")
            )
    counts = build_chunks(paths, args.output)
    print(f"{sum(counts.values())} chunks: {dict(counts)}")
    print(args.output)


if __name__ == "__main__":
    main()
