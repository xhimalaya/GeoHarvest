from datetime import date
import numpy as np

from backend.core.processing.workflows.lst import decode_temperature, monthly_anomaly


def test_landsat_qa_and_monthly_support():
    dn = np.array([40000, 40000, 40000])
    np.testing.assert_allclose(decode_temperature(dn, np.array([0, 8, 0]), np.array([100, 100, 201])),
                               [285.7208, np.nan, np.nan], atol=1e-4)
    days = [date(2020,4,1), date(2020,4,2), date(2021,4,1), date(2022,4,1), date(2022,4,2)]
    values = np.array([[276, 276], [280, 280], [282, np.nan], [282, 282], [286, 286]])
    result = monthly_anomaly(days, values, (2022,4), [2020,2021], min_target_days=2, min_reference_years=2)
    np.testing.assert_allclose(result["anomaly"], [4, np.nan])
    np.testing.assert_equal(result["valid_reference_years"], [2, 1])
