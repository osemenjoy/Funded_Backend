import re
from pathlib import Path

from sqlalchemy import CheckConstraint, UniqueConstraint

# Import every model module so Base.metadata is fully populated.
import app.modules.admin.models  # noqa: F401
import app.modules.auth.models  # noqa: F401
import app.modules.funding.models  # noqa: F401
import app.modules.professors.models  # noqa: F401
import app.modules.sources.models  # noqa: F401
import app.modules.universities.models  # noqa: F401
import app.modules.verification.models  # noqa: F401
from app.core.db import Base

ROOT = Path(__file__).parent.parent
SCHEMA_DBML = ROOT / "docs" / "schema.dbml"
DESIGN_NOTE = ROOT / "docs" / "m3-core-domain-design.md"
ER_DIAGRAM = ROOT / "docs" / "m3-core-domain-er.md"


def _parse_dbml_tables(text: str) -> dict[str, set[str]]:
    tables: dict[str, set[str]] = {}
    current_table: str | None = None
    in_indexes = False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if current_table is None:
            match = re.match(r"^Table\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{$", stripped)
            if match:
                current_table = match.group(1)
                tables[current_table] = set()
            continue
        if stripped.startswith("indexes") and stripped.endswith("{"):
            in_indexes = True
            continue
        if in_indexes:
            if stripped == "}":
                in_indexes = False
            continue
        if stripped == "}":
            current_table = None
            continue
        if not stripped or stripped.startswith("//"):
            continue
        column_match = re.match(r"^([a-z_][a-z0-9_]*)\s+", stripped)
        if column_match:
            tables[current_table].add(column_match.group(1))
    return tables


def _named_constraints() -> dict[str, list[str]]:
    names: dict[str, list[str]] = {}
    for table in Base.metadata.tables.values():
        table_names: list[str] = []
        for constraint in table.constraints:
            if isinstance(constraint, (CheckConstraint, UniqueConstraint)) and constraint.name:
                table_names.append(constraint.name)
        for index in table.indexes:
            if index.name:
                table_names.append(index.name)
        names[table.name] = sorted(set(table_names))
    return names


def test_every_metadata_table_is_in_schema_dbml_with_all_columns() -> None:
    dbml_tables = _parse_dbml_tables(SCHEMA_DBML.read_text(encoding="utf-8"))
    metadata_tables = set(Base.metadata.tables)

    missing_tables = sorted(metadata_tables - set(dbml_tables))
    assert not missing_tables, (
        f"Tables in SQLAlchemy metadata missing from schema.dbml: {missing_tables}"
    )

    extra_tables = sorted(set(dbml_tables) - metadata_tables)
    assert not extra_tables, f"Tables in schema.dbml without a SQLAlchemy model: {extra_tables}"

    for table_name, table in Base.metadata.tables.items():
        metadata_columns = {column.name for column in table.columns}
        missing_columns = sorted(metadata_columns - dbml_tables[table_name])
        assert not missing_columns, (
            f"Columns in {table_name} missing from schema.dbml: {missing_columns}"
        )
        extra_columns = sorted(dbml_tables[table_name] - metadata_columns)
        assert not extra_columns, (
            f"Columns in schema.dbml for {table_name} without a model column: {extra_columns}"
        )


def test_every_named_check_unique_and_index_is_in_constraint_design_note() -> None:
    design_note = DESIGN_NOTE.read_text(encoding="utf-8")
    missing: list[str] = []
    for table_name, names in _named_constraints().items():
        for name in names:
            if name not in design_note:
                missing.append(f"{table_name}.{name}")
    assert not missing, (
        "Named constraints/indexes missing from docs/m3-core-domain-design.md: "
        + ", ".join(missing)
    )


def test_mermaid_er_diagram_tables_match_dbml() -> None:
    dbml_tables = set(_parse_dbml_tables(SCHEMA_DBML.read_text(encoding="utf-8")))
    er_text = ER_DIAGRAM.read_text(encoding="utf-8")
    mermaid_tables = set(re.findall(r"^\s{4}([a-z_][a-z0-9_]*)\s*\{$", er_text, re.MULTILINE))
    assert mermaid_tables == dbml_tables
