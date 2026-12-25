"""Tests for the embedding device setting: config round trip and model loading."""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from memex_md import embeddings
from memex_md.config import load_config, save_config


@pytest.fixture
def config_path(tmp_path: Path):
    path = tmp_path / "config.toml"
    with patch("memex_md.config.CONFIG_PATH", path):
        yield path


class TestDeviceConfig:
    def test_device_read_from_defaults(self, config_path: Path):
        config_path.write_text('[defaults]\nmodel = "some/model"\ndevice = "cpu"\n')
        assert load_config().device == "cpu"

    def test_device_absent_means_auto(self, config_path: Path):
        config_path.write_text('[defaults]\nmodel = "some/model"\n')
        assert load_config().device is None

    def test_rewrite_keeps_device(self, config_path: Path):
        """vault:add and vault:remove rewrite the whole file; the device must survive that."""
        config_path.write_text('[defaults]\nmodel = "some/model"\ndevice = "cpu"\n')
        save_config(load_config())
        assert load_config().device == "cpu"

    def test_rewrite_without_device_adds_none(self, config_path: Path):
        config_path.write_text('[defaults]\nmodel = "some/model"\n')
        save_config(load_config())
        assert "device" not in config_path.read_text()


@pytest.mark.usefixtures("sentence_transformers")
class TestModelDevice:
    def test_device_reaches_sentence_transformers(self):
        with patch("sentence_transformers.SentenceTransformer") as st:
            embeddings.get_model("some/model", "cpu")
        st.assert_called_once_with("some/model", device="cpu")

    def test_device_change_reloads(self):
        with patch("sentence_transformers.SentenceTransformer", side_effect=lambda *a, **k: MagicMock()) as st:
            first = embeddings.get_model("some/model", "cpu")
            assert embeddings.get_model("some/model", "cpu") is first
            embeddings.get_model("some/model", "cuda")
        assert [c.kwargs["device"] for c in st.call_args_list] == ["cpu", "cuda"]

    @pytest.mark.parametrize("set_by_user", ["0", None])
    def test_progress_bars_are_off_only_while_the_model_loads(self, monkeypatch, set_by_user):
        if set_by_user is None:
            monkeypatch.delenv("TQDM_DISABLE", raising=False)
        else:
            monkeypatch.setenv("TQDM_DISABLE", set_by_user)
        during_load = []
        with patch(
            "sentence_transformers.SentenceTransformer",
            side_effect=lambda *a, **k: during_load.append(os.environ["TQDM_DISABLE"]),
        ):
            embeddings.get_model("some/model")
        assert during_load == ["1"]
        assert os.environ.get("TQDM_DISABLE") == set_by_user
