"""Tests for pipeline.homr_pool — persistent homr worker pool routing."""

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from pipeline import homr_pool
from pipeline.omr_runner import run_homr


class TestPoolRouting:
    def test_run_homr_uses_pool_when_running(self, tmp_path):
        img = str(tmp_path / "in.png")
        with (
            patch.object(homr_pool, "pool_running", return_value=True),
            patch.object(homr_pool, "run_homr_pooled", return_value="<xml/>") as pooled,
            patch("subprocess.run") as sub,
        ):
            result = run_homr(img, str(tmp_path))
        assert result == "<xml/>"
        pooled.assert_called_once_with(img)
        sub.assert_not_called()

    def test_run_homr_falls_back_to_subprocess_when_pool_off(self, tmp_path):
        img = str(tmp_path / "in.png")
        with (
            patch.object(homr_pool, "pool_running", return_value=False),
            patch("subprocess.run") as sub,
        ):
            sub.return_value.returncode = 1
            sub.return_value.stderr = "boom"
            result = run_homr(img, str(tmp_path))
        assert result is None
        sub.assert_called_once()

    def test_pooled_failure_returns_none(self, tmp_path):
        img = str(tmp_path / "in.png")
        with (
            patch.object(homr_pool, "pool_running", return_value=True),
            patch.object(homr_pool, "run_homr_pooled", return_value=None),
        ):
            assert run_homr(img, str(tmp_path)) is None


class TestWorkerTask:
    def test_worker_returns_error_tuple_on_bad_input(self):
        ok, payload = homr_pool._worker_process("/nonexistent/image.png")
        assert ok is False
        assert payload  # error message present

    def test_default_workers_leaves_headroom(self):
        assert 2 <= homr_pool.DEFAULT_WORKERS <= max(2, (np.array(1).size and 16))


class TestPoolLifecycle:
    def test_pool_running_false_before_start(self):
        homr_pool.shutdown_pool()
        assert homr_pool.pool_running() is False


FIXTURE = Path(__file__).parent / "fixtures" / "homr" / "songbird_hades_sys0.png"


class TestProcessingConfig:
    """The config must be built against the installed homr API.

    _worker_process swallows every exception into (False, msg), so a homr
    upgrade that renames a ProcessingConfig field fails silently there:
    every staff yields nothing. Build the real object here instead.
    """

    def test_builds_real_config_on_cpu_without_title_detection(self):
        from homr.main import ProcessingConfig

        config = homr_pool.processing_config()

        assert isinstance(config, ProcessingConfig)
        assert config.transformer_use_gpu is False
        assert config.segnet_use_gpu is False
        assert config.coreml_encoder is False
        assert config.title_detection is False
        assert config.enable_debug is False


class TestModelDownload:
    def test_start_pool_fetches_models_before_spawning_workers(self):
        homr_pool.shutdown_pool()
        calls = []
        with (
            patch.object(homr_pool, "ensure_models", side_effect=lambda: calls.append("models")),
            patch.object(homr_pool, "ProcessPoolExecutor", side_effect=lambda **_: calls.append("pool")),
        ):
            homr_pool.start_pool(workers=1)
        homr_pool._executor = None
        assert calls == ["models", "pool"]

    def test_start_pool_stays_off_when_models_cannot_be_fetched(self):
        homr_pool.shutdown_pool()
        with (
            patch.object(homr_pool, "ensure_models", side_effect=OSError("offline")),
            patch.object(homr_pool, "ProcessPoolExecutor") as executor,
        ):
            homr_pool.start_pool(workers=1)
        executor.assert_not_called()
        assert homr_pool.pool_running() is False


class TestCliFallbackArgs:
    def test_cli_runs_on_cpu_without_title_detection(self, tmp_path):
        img = str(tmp_path / "in.png")
        with (
            patch.object(homr_pool, "pool_running", return_value=False),
            patch("subprocess.run") as sub,
        ):
            sub.return_value.returncode = 1
            sub.return_value.stderr = "boom"
            run_homr(img, str(tmp_path))
        args = sub.call_args.args[0]
        assert args[-1] == img
        assert "--no-title" in args
        assert args[args.index("--gpu") + 1] == "no"


@pytest.mark.skipif(not homr_pool.models_present(), reason="homr models not downloaded")
class TestRealInference:
    """One real homr run on a printed Hadestown staff (bass clef with an 8 below)."""

    def test_reads_octave_clef_time_and_pitches(self, tmp_path):
        img = tmp_path / "staff.png"
        shutil.copy(FIXTURE, img)

        ok, xml = homr_pool._worker_process(str(img))

        assert ok, xml
        root = ET.fromstring(xml)
        clef = root.find(".//clef")
        assert (clef.findtext("sign"), clef.findtext("line")) == ("F", "4")
        assert clef.findtext("clef-octave-change") == "-1"
        time = root.find(".//time")
        assert (time.findtext("beats"), time.findtext("beat-type")) == ("3", "4")
        first = root.find(".//note/pitch")
        # Written C3 under a bass-8vb clef sounds C2 (MusicXML stores sounding pitch).
        assert (first.findtext("step"), first.findtext("octave")) == ("C", "2")
