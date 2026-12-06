from src import limits


def test_zero_or_unset_means_full_corpus(monkeypatch):
    monkeypatch.delenv("MAX_INGESTION_CHUNKS", raising=False)
    assert limits.max_chunks() is None
    monkeypatch.setenv("MAX_INGESTION_CHUNKS", "0")
    assert limits.max_chunks() is None
    monkeypatch.setenv("MAX_INGESTION_CHUNKS", "")
    assert limits.max_chunks() is None


def test_positive_value_caps(monkeypatch):
    monkeypatch.setenv("MAX_INGESTION_CHUNKS", "250")
    assert limits.max_chunks() == 250


def test_apply_limit_and_describe():
    items = list(range(10))
    assert limits.apply_limit(items, None) == items
    assert limits.apply_limit(items, 3) == [0, 1, 2]
    assert limits.describe(None) == "full corpus (no limit)"
    assert limits.describe(5) == "5"
