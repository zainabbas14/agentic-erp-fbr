"""SQL helpers for migrations. Every new tenant-owned table in M1+ should call
`enable_tenant_rls(op, "table_name")` right after `op.create_table(...)`."""

from typing import Any


def enable_tenant_rls(op: Any, table: str, *, append_only: bool = False) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    if append_only:
        op.execute(
            f"CREATE POLICY {table}_select ON {table} FOR SELECT "
            "USING (tenant_id = app_current_tenant())"
        )
        op.execute(
            f"CREATE POLICY {table}_insert ON {table} FOR INSERT "
            "WITH CHECK (tenant_id = app_current_tenant())"
        )
    else:
        op.execute(
            f"CREATE POLICY {table}_isolation ON {table} "
            "USING (tenant_id = app_current_tenant()) "
            "WITH CHECK (tenant_id = app_current_tenant())"
        )
