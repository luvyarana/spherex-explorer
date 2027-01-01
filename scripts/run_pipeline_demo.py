"""Take a running SPHEREx Explorer through ingest, comparison and measurement.

    SPHEREX_TOKEN=<token> uv run python -m scripts.run_pipeline_demo --base-url http://127.0.0.1:8000

The script only calls the HTTP API, so the deployed workers do all the work:
they download each exposure of the manifest from IRSA (about 65 MB each), run
tracking on a cutout around one sky position, and measure that position in
every image. It stops with the job's reason code if a job does not succeed.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

import httpx

FINISHED = {"succeeded", "rejected", "failed"}


class DemoFailed(RuntimeError):
    """A step did not give the result the demonstration needs."""


def _get(client: httpx.Client, url: str, **params: object) -> dict:
    return client.get(url, params=params).raise_for_status().json()


def _submit(client: httpx.Client, route: str, body: dict) -> dict:
    response = client.post(route, json=body)
    if response.status_code != 202:
        raise DemoFailed(f"{route} answered {response.status_code}: {response.text}")
    return response.json()


def _until(check: Callable[[], dict | None], what: str, timeout: float, pause) -> dict:
    deadline = time.monotonic() + timeout
    while (result := check()) is None:
        if time.monotonic() > deadline:
            raise DemoFailed(f"{what} took longer than {timeout:g} seconds")
        pause(1.0)
    return result


def _finish(client: httpx.Client, job: dict, what: str, timeout: float, pause) -> dict:
    def check() -> dict | None:
        status = _get(client, job["status_url"])
        return status if status["state"] in FINISHED else None

    status = _until(check, what, timeout, pause)
    if status["state"] != "succeeded":
        raise DemoFailed(f"{what} was {status['state']}: {status['reason_code']}")
    return status


def run_demo(
    client: httpx.Client,
    exposures: list[dict],
    position: dict[str, float],
    *,
    width_arcmin: float = 10.0,
    aperture_radius_pix: float = 2.5,
    timeout: float = 900.0,
    pause: Callable[[float], None] = time.sleep,
) -> dict:
    """Run the three stages and return what the API reported for each."""

    def ready() -> dict | None:
        try:
            response = client.get("/v1/health")
        except httpx.TransportError:  # the API is still starting
            return None
        return response.json() if response.status_code == 200 else None

    health = _until(ready, "waiting for the database and the three workers", 60, pause)

    queued = [
        _submit(client, "/v1/observations/ingest", {"archive_url": item["archive_url"]})
        for item in exposures
    ]
    ingests = []
    for item, job in zip(exposures, queued, strict=True):
        status = _finish(client, job, f"ingest of {item['product_id']}", timeout, pause)
        [recorded] = _get(client, f"/v1/provenance/{job['job_id']}")["inputs"]
        if recorded["sha256"] != item["sha256"]:
            raise DemoFailed(f"{item['product_id']} is not the file named in the manifest")
        [observation] = status["output_observation_ids"]
        ingests.append(
            {"job_id": job["job_id"], "observation_id": observation, "sha256": recorded["sha256"]}
        )
    inputs = [
        {"observation_id": item["observation_id"], "order": order}
        for order, item in enumerate(ingests, start=1)
    ]

    job = _submit(
        client,
        "/v1/comparisons",
        {
            "inputs": inputs,
            "algorithm_profile": "validated-v1",
            "cutout": {**position, "width_arcmin": width_arcmin},
        },
    )
    status = _finish(client, job, "comparison", timeout, pause)
    comparison = {
        "job_id": job["job_id"],
        "tracks": [_get(client, f"/v1/tracks/{track}") for track in status["output_track_ids"]],
    }

    job = _submit(
        client,
        "/v1/measurements",
        {"inputs": inputs, "position": position, "aperture_radius_pix": aperture_radius_pix},
    )
    [source] = _finish(client, job, "measurement", timeout, pause)["output_source_ids"]
    measurement = {
        "job_id": job["job_id"],
        "source_id": source,
        "spectrum": _get(client, f"/v1/sources/{source}/spectrum")["samples"],
        "light_curve": _get(client, f"/v1/sources/{source}/lightcurve")["points"],
    }
    return {
        "health": health,
        "position": position,
        "ingests": ingests,
        "comparison": comparison,
        "measurement": measurement,
    }


def summary(result: dict) -> str:
    """The result in a few lines for a person to read."""
    tracks = result["comparison"]["tracks"]
    provisional = sum(track["provisional"] for track in tracks)
    lines = [
        f"Ingested {len(result['ingests'])} images; every SHA-256 matches the manifest.",
        f"Comparison: {len(tracks)} candidate track(s), {provisional} provisional.",
        "Measurement at RA {ra_deg}, Dec {dec_deg}:".format(**result["position"]),
    ]
    for point in result["measurement"]["light_curve"]:
        flux, sigma = point["flux_ujy"], point["flux_uncertainty_ujy"]
        value = "no flux" if flux is None else f"{flux:.1f} uJy"
        if flux is not None and sigma is not None:
            value += f" +/- {sigma:.1f}"
        lines.append(f"  {point['observation_time']}  {point['status']}: {value}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--manifest", type=Path, default=Path("docs/research/data/task-40-demo-manifest.json")
    )
    # The default is asteroid Ophelia's place in the second image (A17).
    parser.add_argument("--ra", type=float, default=38.222978)
    parser.add_argument("--dec", type=float, default=12.247950)
    parser.add_argument("--width-arcmin", type=float, default=10.0)
    parser.add_argument("--timeout", type=float, default=900.0, help="seconds allowed per job")
    parser.add_argument("--output", type=Path, help="also write the full result as JSON")
    args = parser.parse_args()
    token = os.environ.get("SPHEREX_TOKEN")
    if not token:
        parser.error("Set SPHEREX_TOKEN to a token whose digest is in SPHEREX_INGEST_TOKENS.")
    exposures = json.loads(args.manifest.read_text())["exposures"]
    with httpx.Client(
        base_url=args.base_url, headers={"Authorization": f"Bearer {token}"}, timeout=30.0
    ) as client:
        try:
            result = run_demo(
                client,
                exposures,
                {"ra_deg": args.ra, "dec_deg": args.dec},
                width_arcmin=args.width_arcmin,
                timeout=args.timeout,
            )
        except (DemoFailed, httpx.HTTPError) as error:
            raise SystemExit(f"Demonstration stopped: {error}") from None
    print(summary(result))
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
