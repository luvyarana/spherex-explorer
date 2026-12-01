-- Run after schema.sql and schema_v2_additions.sql in a test database.
BEGIN;

DO $$
DECLARE
    fixture_band integer;
    reference_id bigint;
    target_id bigint;
    comparison_id bigint;
    rejected_job_id bigint;
    checksum text := repeat('a', 64);
BEGIN
    INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um)
    VALUES ('a2-fixture', 1.1, 1.6)
    RETURNING band_id INTO fixture_band;

    INSERT INTO observation (
        archive_id, band_id, observation_time, ra_center_deg, dec_center_deg,
        data_product, fits_uri, data_release, sha256, retrieved_at, native_time, native_time_scale
    ) VALUES (
        'level2_a2-reference', fixture_band, '2025-08-01T00:00:00Z', 120, 30,
        'spectral_image', 'fixture/reference.fits', 'dr1', checksum,
        '2025-12-01T00:00:00Z', '2025-08-01T00:00:00', 'utc'
    ) RETURNING observation_id INTO reference_id;

    INSERT INTO observation (
        archive_id, band_id, observation_time, ra_center_deg, dec_center_deg,
        data_product, fits_uri
    ) VALUES (
        'level2_a2-target', fixture_band, '2025-08-02T00:00:00Z', 120, 30,
        'spectral_image', 'fixture/target.fits'
    ) RETURNING observation_id INTO target_id;

    INSERT INTO comparison_job (job_type, parameters)
    VALUES ('comparison', '{"fixture":"a2"}')
    RETURNING job_id INTO comparison_id;

    INSERT INTO comparison_input (job_id, observation_id, plane_selector, input_order)
    VALUES (comparison_id, reference_id, 'primary', 1),
           (comparison_id, target_id, 'primary', 2);

    IF NOT EXISTS (
        SELECT 1
        FROM comparison_job j
        JOIN comparison_input i USING (job_id)
        JOIN observation o USING (observation_id)
        WHERE j.job_id = comparison_id AND j.status = 'queued'
          AND i.input_order = 1 AND i.plane_selector = 'primary'
          AND o.archive_id = 'level2_a2-reference' AND o.sha256 = checksum
          AND o.data_release = 'dr1' AND o.retrieved_at = '2025-12-01T00:00:00Z'
    ) THEN
        RAISE EXCEPTION 'A2 reference lineage or ingest provenance did not round-trip';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM comparison_input
        WHERE job_id = comparison_id AND observation_id = target_id
          AND input_order = 2 AND plane_selector = 'primary'
    ) THEN
        RAISE EXCEPTION 'A2 target lineage did not round-trip';
    END IF;
    BEGIN
        INSERT INTO comparison_job (job_type, parameters)
        VALUES ('comparison', '{"fixture":"a2-invalid"}')
        RETURNING job_id INTO rejected_job_id;

        INSERT INTO comparison_input (job_id, observation_id, plane_selector, input_order)
        VALUES (rejected_job_id, reference_id, 'primary', 1),
               (rejected_job_id, -1, 'primary', 2);

        RAISE EXCEPTION 'A2 accepted a comparison input with no observation';
    EXCEPTION WHEN foreign_key_violation THEN
        NULL;
    END;

    IF EXISTS (SELECT 1 FROM comparison_job WHERE job_id = rejected_job_id)
       OR EXISTS (SELECT 1 FROM comparison_input WHERE job_id = rejected_job_id) THEN
        RAISE EXCEPTION 'A2 left a partial comparison after an invalid input';
    END IF;
END;
$$;

ROLLBACK;
