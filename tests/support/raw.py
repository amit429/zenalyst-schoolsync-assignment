"""Insert raw rows into raw_records the way the seed loader and the public tests do."""
from __future__ import annotations

import uuid

import psycopg
from psycopg.types.json import Jsonb

Row = dict | tuple  # a dict (file 'test.csv', rows numbered from 1) or (source_file, source_row, dict)


def new_dataset_name(prefix: str = "t") -> str:
    return f"zz_{prefix}_{uuid.uuid4().hex[:10]}"


def insert_raw(conn: psycopg.Connection, tenant: str, dataset: str, rows: list[Row]) -> None:
    data = []
    for number, row in enumerate(rows, start=1):
        source_file, source_row, values = row if isinstance(row, tuple) else ("test.csv", number, row)
        data.append((tenant, dataset, source_file, source_row, Jsonb(values)))
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO raw_records (tenant_id, dataset, source_file, source_row, row_data) "
                        "VALUES (%s, %s, %s, %s, %s)", data)


def make_dataset(conn: psycopg.Connection, tenant: str, rows: list[Row], prefix: str = "t") -> str:
    name = new_dataset_name(prefix)
    insert_raw(conn, tenant, name, rows)
    return name
