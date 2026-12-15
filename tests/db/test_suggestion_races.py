"""Two suggestions for the same dataset at the same instant (architecture decision D6, race 1)."""
import threading

from app.api.schemas import SuggestionIn
from app.db.tenancy import set_tenant
from app.services import suggestions
from app.tenants import Tenant
from tests.support.raw import make_dataset

GV = Tenant("green_valley")


def column(name, meaning, **kw):
    return {"source_name": name, "meaning": meaning, "type": "text", "can_be_empty": kw.get("empty", False),
            "part_of_id": kw.get("pid", False)}


def test_concurrent_suggestions_get_distinct_versions(pool):
    with pool.connection() as conn:
        dataset = make_dataset(conn, GV.id, [{"Code": f"S{i}", "House": "Red"} for i in range(200)])
    designs = [
        [column("Code", "student_id", pid=True)],
        [column("Code", "student_id", pid=True), column("House", "house", empty=True)],
    ]
    barrier = threading.Barrier(len(designs))
    results, errors = [], []

    def submit(columns):
        try:
            with pool.connection() as conn, conn.transaction():
                set_tenant(conn, GV.id)
                barrier.wait()  # both transactions start together
                results.append(suggestions.submit(conn, GV, SuggestionIn(dataset=dataset, columns=columns)))
        except Exception as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=submit, args=(d,)) for d in designs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == []
    assert sorted(r["version"] for r in results) == [1, 2]
    assert {r["decision"] for r in results} == {"approved"}
    # Whichever came second was compared with the first, not with "no version".
    assert sorted(r["change_type"] for r in results) in (["column_added", "first_version"],
                                                         ["column_removed", "first_version"])
