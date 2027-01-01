# Task A25: the whole pipeline in Docker Compose

Recorded on 1 January 2027 at commit `549fcb4`. One command takes two archive
URLs through ingest, comparison and measurement on the deployed services.

## Run it

Start the services as described in the
[API guide](../../services/api/README.md#run-everything-with-docker-compose-a25),
then:

```sh
SPHEREX_TOKEN=<token> uv run python -m scripts.run_pipeline_demo
```

The token's SHA-256 must be in `SPHEREX_INGEST_TOKENS`. The script only calls
the HTTP API. By default it uses the two Ophelia images of
`data/task-40-demo-manifest.json`, which the ingest worker downloads from IRSA
(about 130 MB in all), and the place of asteroid Ophelia in the second image.
`--manifest`, `--ra` and `--dec` choose other images and positions.

## Recorded run

Fresh database and volumes, PostgreSQL 17, images built from a clean checkout.
In this run the ingest worker copied the two files from a local cache instead
of downloading them, so the download from IRSA was not exercised. Both files
matched the SHA-256 values of the manifest.

| Stage | Result |
| --- | --- |
| Health | 200 with all three workers; 503 after stopping one; 200 again after starting it |
| Ingest | 2 jobs succeeded, each on its first attempt |
| Comparison, 10 arcmin cutout | succeeded; 43 detections, 152 candidate tracks, all provisional |
| Measurement, 2.5-pixel aperture | succeeded; 30 July: 525.7 ± 110.5 µJy, 3 August: 6138.9 ± 127.8 µJy |
| Provenance | both run manifests name commit `549fcb4` and match their stored SHA-256 |

The August flux equals the A17 reference for this file, position and aperture
(6138.88 µJy). The position is brighter in August because Ophelia is there
only then. The two images see it at slightly different wavelengths (1.253 and
1.282 µm), so the values are not a light curve of one passband.

## What the 152 tracks are

They are not discoveries, and none of them is Ophelia. Ophelia moves about
32 arcmin between these images, so it leaves the cutout. With only two images
81 hours apart, any two detections that are not the same star can be joined by
some allowed speed, and nothing is left to test the fit. That is why every
such track is flagged `provisional`. Three or more images are needed to reject
chance links.
