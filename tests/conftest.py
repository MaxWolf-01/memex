"""Shared fixtures: the `memex` command on a config and data directory of the test's own, and a stand-in embedding model."""

import os
import re
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

# memex_md fixes its paths and opens its log while it is imported, and the test modules import it after this file.
_home = tempfile.TemporaryDirectory(prefix="memex-tests-")
os.environ["XDG_CONFIG_HOME"] = f"{_home.name}/config"
os.environ["XDG_DATA_HOME"] = f"{_home.name}/data"


class WordCountModel:
    """Stands in for SentenceTransformer: a text's vector counts its words, so the cosine distance of two texts can be worked out by hand."""

    DIM = 512

    def __init__(self, name: str, device: str | None = None) -> None:
        self.name = name
        self.device = device
        self.vocabulary: dict[str, int] = {}

    def get_embedding_dimension(self) -> int:
        return self.DIM

    def encode(self, texts: str | list[str], **_options: object) -> np.ndarray:
        if isinstance(texts, str):
            return self._vector(texts)
        return np.array([self._vector(text) for text in texts])

    def _vector(self, text: str) -> np.ndarray:
        vector = np.zeros(self.DIM)
        for word in re.findall(r"\w+", text.lower()):
            vector[self.vocabulary.setdefault(word, len(self.vocabulary)) % self.DIM] += 1
        return vector / np.linalg.norm(vector)


@pytest.fixture
def sentence_transformers(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """sentence-transformers as installed, with the stand-in model and none loaded yet."""
    from memex_md import embeddings

    module = SimpleNamespace(SentenceTransformer=WordCountModel)
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    monkeypatch.setattr(embeddings, "_model", None)
    monkeypatch.setattr(embeddings, "_model_key", None)
    return module


@pytest.fixture
def no_sentence_transformers(monkeypatch: pytest.MonkeyPatch) -> None:
    """sentence-transformers as not installed, whatever this environment holds."""
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)


@dataclass
class Ran:
    code: int
    out: str
    err: str


@dataclass
class Memex:
    """Runs `memex` with the given arguments; `config`, `data` and `log` are the paths it uses."""

    run: Callable[..., Ran]
    config: Path
    data: Path
    log: Path

    def __call__(self, *args: object) -> Ran:
        return self.run(*args)


@pytest.fixture
def memex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Memex:
    from memex_md import cli, config

    home = tmp_path / "memex-home"
    config_path, data, log = home / "config.toml", home / "data", home / "memex.log"
    for module in (cli, config):
        monkeypatch.setattr(module, "CONFIG_PATH", config_path)
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(cli, "LOG_FILE", log)

    def run(*args: object) -> Ran:
        monkeypatch.setattr(sys, "argv", ["memex", *map(str, args)])
        capsys.readouterr()
        code = 0
        try:
            cli.main()
        except SystemExit as stop:
            code = stop.code if isinstance(stop.code, int) else 1
        captured = capsys.readouterr()
        return Ran(code, captured.out, captured.err)

    return Memex(run, config_path, data, log)
