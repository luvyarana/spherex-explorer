import numpy as np
import pytest

from spherex_reduction.variability import assess_constant_flux


def test_constant_signed_measurements():
    result = assess_constant_flux([-2, -2, -2], [1, 2, 3])
    assert result.sample_count == 3
    assert result.mean_flux_ujy == pytest.approx(-2)
    assert result.chi_squared == pytest.approx(0)
    assert result.degrees_of_freedom == 2
    assert result.p_value == pytest.approx(1)
    assert result.mean_flux_uncertainty_ujy == pytest.approx(6 / 7)


@pytest.mark.parametrize("scale", [1e-200, 1.0, 1e200])
def test_mean_uncertainty_scales_without_squaring_extreme_errors(scale):
    result = assess_constant_flux([0, 0, 0], np.array([1, 2, 3]) * scale)
    assert result.mean_flux_uncertainty_ujy / scale == pytest.approx(6 / 7)


def test_varying_measurements_use_their_individual_uncertainties():
    result = assess_constant_flux([0, 6, 0], [1, 2, 1])
    assert result.mean_flux_ujy == pytest.approx(2 / 3)
    assert result.chi_squared == pytest.approx(8)
    assert result.p_value == pytest.approx(0.0183156389)


def test_small_sample_suppresses_statistic():
    assert assess_constant_flux([1, 2], [1, 1]) is None


@pytest.mark.parametrize("sigma", [[1, 2], [1, 0, 1], [1, float("nan"), 1]])
def test_bad_uncertainties_are_refused(sigma):
    with pytest.raises(ValueError):
        assess_constant_flux([1, 2, 3], sigma)


def test_seeded_constant_sources_have_nominal_false_positive_rate():
    rng = np.random.default_rng(20260803)
    uncertainties = np.array([0.5, 1.0, 1.5, 2.0, 0.7, 1.2])
    fluxes = 10 + rng.normal(size=(2000, uncertainties.size)) * uncertainties
    p_values = [assess_constant_flux(flux, uncertainties).p_value for flux in fluxes]

    assert np.mean(np.asarray(p_values) < 0.05) == pytest.approx(0.05, abs=0.015)


def test_seeded_variable_sources_are_recovered_at_declared_amplitude():
    rng = np.random.default_rng(20260804)
    uncertainties = np.array([0.5, 1.0, 1.5, 2.0, 0.7, 1.2])
    means = np.array([8, 12, 8, 12, 8, 12])
    fluxes = means + rng.normal(size=(500, uncertainties.size)) * uncertainties
    p_values = [assess_constant_flux(flux, uncertainties).p_value for flux in fluxes]

    assert np.mean(np.asarray(p_values) < 0.05) >= 0.95


def test_extreme_finite_constant_flux_does_not_overflow_the_mean():
    result = assess_constant_flux([1e308] * 3, [1e308] * 3)
    assert result.mean_flux_ujy == pytest.approx(1e308)
    assert result.chi_squared == pytest.approx(0)


def test_unrepresentable_chi_square_is_unavailable():
    assert assess_constant_flux([0, 1, 0], [1e-200] * 3) is None


def test_large_opposite_signed_fluxes_have_finite_standardized_residuals():
    result = assess_constant_flux([1.7e308, 1.7e308, -1.7e308], [1.7e308] * 3)
    expected = 8 / 3
    assert result is not None
    assert result.chi_squared == pytest.approx(expected)


@pytest.mark.parametrize("factor", [1e-6, 1e6])
def test_chi_square_is_invariant_under_common_flux_scale(factor):
    flux = np.array([-2, 3, 8])
    sigma = np.array([1, 2, 3])
    baseline = assess_constant_flux(flux, sigma)
    scaled = assess_constant_flux(flux * factor, sigma * factor)
    assert scaled.mean_flux_ujy == pytest.approx(baseline.mean_flux_ujy * factor)
    assert scaled.chi_squared == pytest.approx(baseline.chi_squared)
    assert scaled.p_value == pytest.approx(baseline.p_value)


@pytest.mark.parametrize("minimum", [1, 2.5, float("nan"), float("inf")])
def test_invalid_epoch_minimum_is_refused(minimum):
    with pytest.raises(ValueError, match="integer of at least two"):
        assess_constant_flux([1, 2, 3], [1, 1, 1], min_epochs=minimum)


def test_explicit_epoch_minimum_controls_sample_size():
    assert assess_constant_flux([1, 2], [1, 1], min_epochs=2) is not None
    assert assess_constant_flux([1, 2, 3], [1, 1, 1], min_epochs=4) is None


def test_passband_series_excludes_limits_gaps_and_missing_uncertainty():
    from types import SimpleNamespace

    from spherex_reduction.variability import assess_passband_series

    def point(key, status="measured", uncertainty=1):
        return SimpleNamespace(
            archive_id=key,
            status=status,
            flux_ujy=10,
            flux_uncertainty_ujy=uncertainty,
        )

    points = [point(str(i)) for i in range(3)]
    points += [point("limit", "upper_limit"), point("gap", "masked")]
    points += [point("missing", uncertainty=None)]
    result = assess_passband_series(points)
    assert result.sample_count == 3
    assert result.mean_flux_ujy == pytest.approx(10)
    with pytest.raises(ValueError, match="distinct observations"):
        assess_passband_series(points + [points[0]])
    assert assess_passband_series(points[1:]) is None


@pytest.mark.parametrize("uncertainty", [None, 0, -1, float("nan"), float("inf")])
def test_passband_series_omits_unusable_uncertainties(uncertainty):
    from types import SimpleNamespace

    from spherex_reduction.variability import assess_passband_series

    points = [
        SimpleNamespace(archive_id=str(i), status="measured", flux_ujy=-2, flux_uncertainty_ujy=1)
        for i in range(3)
    ]
    points.append(
        SimpleNamespace(
            archive_id="bad", status="measured", flux_ujy=999, flux_uncertainty_ujy=uncertainty
        )
    )
    result = assess_passband_series(iter(points))
    assert result.sample_count == 3
    assert result.mean_flux_ujy == pytest.approx(-2)


@pytest.mark.parametrize("flux", [None, float("nan"), float("inf")])
def test_passband_series_refuses_invalid_measured_flux(flux):
    from types import SimpleNamespace

    from spherex_reduction.variability import assess_passband_series

    point = SimpleNamespace(
        archive_id="bad", status="measured", flux_ujy=flux, flux_uncertainty_ujy=1
    )
    with pytest.raises(ValueError, match="finite flux"):
        assess_passband_series([point])


def test_weighted_mean_uncertainty_matches_seeded_measurement_scatter():
    rng = np.random.default_rng(22022)
    sigma = np.array([0.5, 1.0, 1.5, 2.0, 0.7, 1.2])
    samples = 10 + rng.normal(size=(2000, sigma.size)) * sigma
    results = [assess_constant_flux(sample, sigma) for sample in samples]
    pulls = [(result.mean_flux_ujy - 10) / result.mean_flux_uncertainty_ujy for result in results]
    assert abs(np.mean(pulls)) < 0.08
    assert np.std(pulls, ddof=1) == pytest.approx(1, abs=0.06)


def test_light_curve_statistics_keep_passbands_separate_and_exclude_unassigned():
    from types import SimpleNamespace

    from spherex_reduction.variability import assess_light_curve

    def series(offset):
        return tuple(
            SimpleNamespace(
                archive_id=str(i), status="measured", flux_ujy=offset, flux_uncertainty_ujy=1
            )
            for i in range(3)
        )

    curve = SimpleNamespace(
        passbands={"a": series(10), "b": series(-5), "short": series(100)[:2]},
        unassigned=(object(),),
    )
    results = assess_light_curve(curve)
    assert results["a"].mean_flux_ujy == pytest.approx(10)
    assert results["b"].mean_flux_ujy == pytest.approx(-5)
    assert results["short"] is None
    assert len(results) == 3
    with pytest.raises(ValueError, match="integer of at least two"):
        assess_light_curve(SimpleNamespace(passbands={}), min_epochs=1)
