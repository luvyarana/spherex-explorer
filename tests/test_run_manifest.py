"""A run manifest names every input, parameter and result of the job."""

import json
from uuid import uuid4

from spherex_reduction import __version__
from spherex_reduction.comparison import compare
from spherex_reduction.run_manifest import comparison_manifest, manifest_bytes


def test_the_manifest_traces_a_run(moving_field, monkeypatch):
    monkeypatch.setenv("SPHEREX_GIT_SHA", "a" * 40)
    inputs = moving_field()
    result = compare(inputs)
    job_id, request = uuid4(), {"algorithm_profile": "validated-v1"}
    stored = manifest_bytes(
        comparison_manifest(result, job_id=job_id, execution_signature="s" * 64, request=request)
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
    assert "different_detector" in manifest["difference_refused_by"]
    detected = {key for epoch in manifest["epochs"] for key in epoch["detections"]}
    [track] = manifest["tracks"]
    assert set(track["members"]) <= detected
    # The same inputs give the same bytes, so a rerun can be compared by hash.
    again = comparison_manifest(
        compare(inputs), job_id=job_id, execution_signature="s" * 64, request=request
    )
    assert manifest_bytes(again) == stored
