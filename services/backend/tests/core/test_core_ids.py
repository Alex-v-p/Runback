from runback.core.ids import new_id


def test_ids_are_version_7_and_unique():
    ids = [new_id() for _ in range(1000)]

    assert {(value.version, value.variant) for value in ids} == {(7, "specified in RFC 4122")}
    assert len(set(ids)) == len(ids)
    # Sorted per microsecond or better, so compare values a little apart.
    assert ids[0] < ids[-1]
