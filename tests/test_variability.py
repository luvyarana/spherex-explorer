import pytest

from spherex_reduction.variability import assess_constant_flux


def test_constant_signed_measurements():
    result = assess_constant_flux([-2, -2, -2], [1, 2, 3])
    assert result.sample_count == 3
    assert result.mean_flux_ujy == pytest.approx(-2)
    assert result.chi_squared == pytest.approx(0)
    assert result.degrees_of_freedom == 2
    assert result.p_value == pytest.approx(1)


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
