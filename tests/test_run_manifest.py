"""A run manifest names every input, parameter and result of the job."""

import json
from hashlib import sha256
from uuid import UUID, uuid4

from spherex_reduction import __version__
from spherex_reduction.comparison import compare
from spherex_reduction.difference_mode import difference_targets
from spherex_reduction.run_manifest import _header, comparison_manifest, manifest_bytes


def test_a_build_without_a_commit_says_so(monkeypatch):
    monkeypatch.setenv("SPHEREX_GIT_SHA", "")  # what Docker passes when the build sets none
    assert _header(uuid4(), None, {})["git_sha"] is None


def test_the_manifest_traces_a_run(moving_field, monkeypatch, tmp_path):
    monkeypatch.setenv("SPHEREX_GIT_SHA", "a" * 40)
    inputs = moving_field()
    result = compare(inputs)
    differences = difference_targets(result, None, tmp_path)
    job_id, request = uuid4(), {"algorithm_profile": "validated-v1"}
    stored = manifest_bytes(
        comparison_manifest(
            result, differences, job_id=job_id, execution_signature="s" * 64, request=request
        )
    )
    manifest = json.loads(stored)
    assert manifest["job_id"] == str(job_id)
    assert manifest["execution_signature"] == "s" * 64
    assert (manifest["pipeline_version"], manifest["git_sha"]) == (__version__, "a" * 40)
    assert manifest["request"] == request
    assert [(i["order"], i["sha256"]) for i in manifest["inputs"]] == [
        (order, item.sha256) for order, item in enumerate(inputs, start=1)
    ]
    assert manifest["mode"] == "direct_tracking"
    refused = [pair["refused_by"] for pair in manifest["differences"]]
    assert refused == ["suitability:different_detector"] * 2  # one entry per target
    detected = {key for epoch in manifest["epochs"] for key in epoch["detections"]}
    [track] = manifest["tracks"]
    assert set(track["members"]) <= detected
    # The same inputs give the same bytes, so a rerun can be compared by hash.
    again = comparison_manifest(
        compare(inputs),
        differences,
        job_id=job_id,
        execution_signature="s" * 64,
        request=request,
    )
    assert manifest_bytes(again) == stored


def test_a_formed_difference_is_recorded_with_its_gates_and_residuals(
    differenceable_pair, tmp_path
):
    result = compare(differenceable_pair)

    def stored(directory):
        differences = difference_targets(result, None, directory)
        return manifest_bytes(
            comparison_manifest(
                result, differences, job_id=UUID(int=1), execution_signature=None, request={}
            )
        )

    first = stored(tmp_path / "a")
    manifest = json.loads(first)
    assert manifest["mode"] == "difference"
    [pair] = manifest["differences"]
    assert pair["refused_by"] is None
    assert pair["gates"]["psf_match"]["open"] and pair["gates"]["noise"]["open"]
    file = tmp_path / "a" / "difference_2.fits"
    assert pair["fits_sha256"] == sha256(file.read_bytes()).hexdigest()
    detected = {key for epoch in manifest["epochs"] for key in epoch["detections"]}
    assert any(residual["detections"] for residual in pair["residuals"])
    assert all(set(residual["detections"]) <= detected for residual in pair["residuals"])
    # No path is recorded, so a rerun elsewhere gives the same bytes.
    assert stored(tmp_path / "b") == first
