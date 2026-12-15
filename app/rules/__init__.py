"""Pure decision logic. Nothing in this package touches the database or HTTP, so every rule is
unit-tested in isolation. SQL that must agree with these rules is generated from them (db/cast_sql.py).
"""
