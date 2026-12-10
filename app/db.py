import logging

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from . import config
from .models import Base

log = logging.getLogger("visumcenter.db")

config.DATA_DIR.mkdir(parents=True, exist_ok=True)
config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

_connect_args = {"check_same_thread": False} if config.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(config.DATABASE_URL, connect_args=_connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _add_missing_columns() -> None:
    """Добавить в существующие таблицы колонки, появившиеся после первого запуска.
    Временная замена миграциям (только ADD COLUMN, без изменения и удаления); дальше — Alembic."""
    insp = inspect(engine)
    existing_tables = set(insp.get_table_names())
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}'
                if col.server_default is not None:
                    default = col.server_default.arg
                    default_sql = default.compile(dialect=engine.dialect) if hasattr(default, "compile") else f"'{default}'"
                    ddl += f" DEFAULT {default_sql}"
                conn.execute(text(ddl))
                log.warning("Добавлена колонка %s.%s", table.name, col.name)


def init_db() -> None:
    _add_missing_columns()
    Base.metadata.create_all(engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
