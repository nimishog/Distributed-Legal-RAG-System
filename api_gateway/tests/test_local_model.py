"""EMBEDDING_MODEL=local:<name> selects a locally trained ONNX model
(rag_common.embedding.LocalOnnxModel) baked into the image."""

import pytest

from rag_common.embedding import is_local_model, resolve_local_model


def test_local_names_resolve_against_local_models_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_MODELS_DIR", str(tmp_path))
    assert resolve_local_model("local:arctic-s-ft-v1") == str(tmp_path / "arctic-s-ft-v1")
    assert resolve_local_model("snowflake/snowflake-arctic-embed-s") == "snowflake/snowflake-arctic-embed-s"


def test_default_dir_is_the_image_path(monkeypatch):
    monkeypatch.delenv("LOCAL_MODELS_DIR", raising=False)
    assert resolve_local_model("local:m") == "/opt/local-models/m"


def test_fastembed_names_are_not_local():
    assert is_local_model("snowflake/snowflake-arctic-embed-s") is False


def test_a_local_model_directory_is_detected(monkeypatch, tmp_path):
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "model.onnx").write_bytes(b"")
    monkeypatch.setenv("LOCAL_MODELS_DIR", str(tmp_path))
    assert is_local_model("local:m") is True
    assert is_local_model(str(tmp_path / "m")) is True


def test_missing_local_model_fails_loudly(monkeypatch, tmp_path):
    # Never fall back to another model: corpus and query vectors would no
    # longer be comparable.
    monkeypatch.setenv("LOCAL_MODELS_DIR", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        is_local_model("local:missing")
