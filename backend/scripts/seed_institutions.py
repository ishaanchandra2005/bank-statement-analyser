"""Load data/fip_registry.csv into the database. Run it as often as you like.

uv run python -m scripts.seed_institutions
"""

from app.db import Base, build_engine, build_session_factory
from app.services.institution_seed import read_registry, seed_institutions, supported_fip_ids
from app.settings import Settings


def main() -> None:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    engine = build_engine(settings.resolved_database_url)
    Base.metadata.create_all(engine)
    rows = read_registry(settings.registry_csv)
    with build_session_factory(engine)() as session:
        result = seed_institutions(session, rows, supported_fip_ids(settings.parser_config))
    print(
        f"{result.total} institutions: {result.created} created, "
        f"{result.updated} updated, {result.unchanged} unchanged"
    )


if __name__ == "__main__":
    main()
