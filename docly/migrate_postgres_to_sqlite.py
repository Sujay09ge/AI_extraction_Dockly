"""One-time, repeatable copy of Docly data from legacy PostgreSQL to local SQLite.

Run with the optional Compose migration profile:
    docker compose --profile legacy-migration run --rm migrate

The target SQLite file is data/docly.db in the project directory. Existing target
rows with the same primary key are skipped, so re-running does not duplicate data.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import MetaData, and_, create_engine, select

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Copy an existing Docly PostgreSQL database to data/docly.db")
    parser.add_argument("--source-url", default=os.getenv("SOURCE_DATABASE_URL", ""), help="SQLAlchemy URL for the old PostgreSQL database")
    parser.add_argument("--target-url", default=f"sqlite:///{(DATA_DIR / 'docly.db').as_posix()}", help="Target SQLAlchemy URL (defaults to project data/docly.db)")
    args = parser.parse_args()
    if not args.source_url:
        parser.error("Provide --source-url or set SOURCE_DATABASE_URL")
    if args.source_url.startswith("sqlite"):
        parser.error("The source must be the old PostgreSQL database")

    # Import the current Docly schema using the target SQLite connection.
    os.environ["DATABASE_URL"] = args.target_url
    from main import Base, engine as target_engine  # noqa: E402

    source_engine = create_engine(args.source_url, pool_pre_ping=True)
    try:
        Base.metadata.create_all(target_engine)
        source_metadata = MetaData()
        source_metadata.reflect(bind=source_engine)
        source_names = set(source_metadata.tables)
        target_names = set(Base.metadata.tables)
        copied: dict[str, int] = {}
        skipped: dict[str, int] = {}

        # Base.metadata.sorted_tables preserves foreign-key insertion order.
        with source_engine.connect() as source_connection, target_engine.begin() as target_connection:
            for target_table in Base.metadata.sorted_tables:
                name = target_table.name
                if name not in source_names or name not in target_names:
                    continue
                source_table = source_metadata.tables[name]
                target_column_names = set(target_table.columns.keys())
                transferable = [column.name for column in source_table.columns if column.name in target_column_names]
                if not transferable:
                    continue
                source_rows = source_connection.execute(select(*(source_table.c[col] for col in transferable))).mappings()
                copied_count = 0
                skipped_count = 0
                primary_keys = list(target_table.primary_key.columns)
                for source_row in source_rows:
                    values = {key: source_row[key] for key in transferable}
                    if primary_keys and all(column.name in values for column in primary_keys):
                        predicate = and_(*(column == values[column.name] for column in primary_keys))
                        exists = target_connection.execute(
                            select(1).select_from(target_table).where(predicate).limit(1)
                        ).first()
                        if exists:
                            skipped_count += 1
                            continue
                    target_connection.execute(target_table.insert().values(**values))
                    copied_count += 1
                copied[name] = copied_count
                skipped[name] = skipped_count

        print(f"SQLite database ready: {DATA_DIR / 'docly.db'}")
        print("Rows copied:")
        for table, count in copied.items():
            if count:
                suffix = f" ({skipped.get(table, 0)} existing skipped)" if skipped.get(table, 0) else ""
                print(f"  {table}: {count}{suffix}")
        if not any(copied.values()):
            print("No rows were copied. Check that the source PostgreSQL database contains Docly tables and data.")
        return 0
    finally:
        source_engine.dispose()
        target_engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
