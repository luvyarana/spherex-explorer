-- The six SPHEREx detectors as coarse spectral bands, named as the ingest
-- worker looks them up (D<DETECTOR header value>). Edges are the nominal
-- band ranges from the SPHEREx instrument description (Crill et al. 2020,
-- Proc. SPIE 11443); per-pixel wavelengths come from each FITS file's own
-- spectral WCS, so these rows only group observations by detector.
-- Safe to run more than once.
INSERT INTO spectral_band (band_name, wavelength_min_um, wavelength_max_um) VALUES
    ('D1', 0.75, 1.11),
    ('D2', 1.11, 1.64),
    ('D3', 1.64, 2.42),
    ('D4', 2.42, 3.82),
    ('D5', 3.82, 4.42),
    ('D6', 4.42, 5.00)
ON CONFLICT (band_name) DO NOTHING;
