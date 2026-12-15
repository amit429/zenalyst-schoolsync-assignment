import pytest

from migrations.rls import tenant_rls_statements


def test_statements_enable_force_and_create_the_policy():
    enable, force, policy = tenant_rls_statements("suggestions")
    assert enable == "ALTER TABLE suggestions ENABLE ROW LEVEL SECURITY"
    assert force == "ALTER TABLE suggestions FORCE ROW LEVEL SECURITY"
    assert policy.startswith("CREATE POLICY tenant_isolation ON suggestions USING")
    assert "current_setting('app.tenant_id', true)" in policy and "WITH CHECK" in policy


@pytest.mark.parametrize("name", ["", "Suggestions", "x; DROP TABLE raw_records", "a.b", 'a"b', "t1"])
def test_unexpected_table_names_are_refused(name):
    with pytest.raises(ValueError):
        tenant_rls_statements(name)
