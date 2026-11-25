import sys

import pytest


def test_blocked_py_rust_stemmers_does_not_break_loading_fastembed(monkeypatch):
    """Reproduces a company laptop whose Application Control blocks the compiled py_rust_stemmers file."""
    pytest.importorskip("fastembed")
    for name in [m for m in list(sys.modules) if m == "fastembed" or m.startswith("fastembed.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "py_rust_stemmers", None)       # makes `import py_rust_stemmers` fail
    from app import embeddings
    cls = embeddings._load_text_embedding()
    assert cls.__name__ == "TextEmbedding"


def test_other_import_errors_are_not_hidden(monkeypatch):
    from app import embeddings
    import builtins
    real_import = builtins.__import__

    def failing(name, *args, **kwargs):
        if name == "fastembed":
            raise ImportError("DLL load failed while importing onnxruntime")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", failing)
    with pytest.raises(ImportError, match="onnxruntime"):
        embeddings._load_text_embedding()
