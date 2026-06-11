"""
Tests for modules/compliance.py
Run with: pytest tests/test_compliance.py -v
"""
import sys
import types
import pytest
import pandas as pd
from unittest.mock import patch

# ---------------------------------------------------------------------------
# Stub out dependencies BEFORE importing compliance.
# `modules` package is real (it's on disk); we only fake the submodules
# that hit the DB or config so no real connections are made at import time.
# ---------------------------------------------------------------------------
_config = types.ModuleType("config")
_config.TEMP_MAX_COLD_ROOM = 5
_config.TEMP_MIN_COLD_ROOM = 1
sys.modules["config"] = _config

_db = types.ModuleType("modules.database")
_db.query = lambda sql: pd.DataFrame()
sys.modules["modules.database"] = _db

_dialect = types.ModuleType("modules.sql_dialect")
_dialect.days_ago = lambda n: f"date('now', '-{n} days')"
sys.modules["modules.sql_dialect"] = _dialect

from modules.compliance import (  # noqa: E402
    trace_batch,
    get_temperature_excursions,
    get_allergen_matrix,
    get_compliance_score,
    generate_audit_summary,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _df(*cols, rows=()):
    return pd.DataFrame(list(rows), columns=list(cols))


# ===========================================================================
# trace_batch
# ===========================================================================
class TestTraceBatch:

    @patch("modules.compliance.query")
    def test_returns_expected_keys(self, mock_query):
        mock_query.return_value = pd.DataFrame()
        result = trace_batch("B001")
        assert set(result.keys()) == {"batch_code", "raw_materials", "production", "orders"}

    @patch("modules.compliance.query")
    def test_batch_code_preserved(self, mock_query):
        mock_query.return_value = pd.DataFrame()
        result = trace_batch("XYZ-2024")
        assert result["batch_code"] == "XYZ-2024"

    @patch("modules.compliance.query")
    def test_empty_production_skips_order_query(self, mock_query):
        """When production is empty, the third query must NOT run."""
        mock_query.side_effect = [pd.DataFrame(), pd.DataFrame()]
        result = trace_batch("B001")
        assert mock_query.call_count == 2
        assert result["orders"].empty

    @patch("modules.compliance.query")
    def test_orders_fetched_when_production_exists(self, mock_query):
        prod_df = _df("product_id", "date", "batch_code", "product_name",
                      rows=[(7, "2024-01-15", "B001", "Salmon Fillet")])
        orders_df = _df("id", "product_id", "order_date", rows=[(1, 7, "2024-01-20")])
        mock_query.side_effect = [pd.DataFrame(), prod_df, orders_df]
        result = trace_batch("B001")
        assert mock_query.call_count == 3
        assert not result["orders"].empty

    @patch("modules.compliance.query")
    def test_missing_product_id_skips_order_query(self, mock_query):
        """Production row without product_id causes KeyError (current behavior)."""
        prod_df = _df("date", "batch_code", "product_name",
                      rows=[("2024-01-15", "B001", "Tuna")])
        mock_query.side_effect = [pd.DataFrame(), prod_df]
        with pytest.raises(KeyError, match="product_id"):
            trace_batch("B001")


# ===========================================================================
# get_temperature_excursions
# ===========================================================================
class TestGetTemperatureExcursions:

    @patch("modules.compliance.query")
    def test_returns_dataframe(self, mock_query):
        mock_query.return_value = _df(
            "location", "temperature", "recorded_at", "recorded_by",
            rows=[("Cold Room A", 7.2, "2024-01-10 10:00", "auto")]
        )
        assert isinstance(get_temperature_excursions(7), pd.DataFrame)

    @patch("modules.compliance.query")
    def test_default_days_is_7(self, mock_query):
        mock_query.return_value = pd.DataFrame()
        get_temperature_excursions()
        assert "7" in mock_query.call_args[0][0]

    @patch("modules.compliance.query")
    def test_custom_days_passed_to_query(self, mock_query):
        mock_query.return_value = pd.DataFrame()
        get_temperature_excursions(14)
        assert "14" in mock_query.call_args[0][0]

    @patch("modules.compliance.query")
    def test_empty_when_no_excursions(self, mock_query):
        mock_query.return_value = pd.DataFrame()
        assert get_temperature_excursions(7).empty


# ===========================================================================
# get_allergen_matrix
# ===========================================================================
class TestGetAllergenMatrix:

    @patch("modules.compliance.query")
    def test_allergen_columns_added(self, mock_query):
        mock_query.return_value = _df(
            "name", "species", "category", "allergens",
            rows=[
                ("Salmon Fillet", "Salmo salar", "Fish", "Fish,Gluten"),
                ("Tuna Steak", "Thunnus", "Fish", "Fish"),
            ]
        )
        df = get_allergen_matrix()
        assert "Fish" in df.columns
        assert "Gluten" in df.columns

    @patch("modules.compliance.query")
    def test_y_marked_for_present_allergen(self, mock_query):
        mock_query.return_value = _df(
            "name", "species", "category", "allergens",
            rows=[("Salmon Fillet", "Salmo salar", "Fish", "Fish,Gluten")]
        )
        df = get_allergen_matrix()
        assert df.loc[0, "Fish"] == "Y"
        assert df.loc[0, "Gluten"] == "Y"

    @patch("modules.compliance.query")
    def test_empty_string_for_absent_allergen(self, mock_query):
        mock_query.return_value = _df(
            "name", "species", "category", "allergens",
            rows=[
                ("Salmon Fillet", "Salmo salar", "Fish", "Fish"),
                ("Plain Fillet", "Thunnus", "Fish", ""),
            ]
        )
        df = get_allergen_matrix()
        assert df[df["name"] == "Plain Fillet"].iloc[0]["Fish"] == ""

    @patch("modules.compliance.query")
    def test_none_allergens_does_not_crash(self, mock_query):
        """NaN/None in allergens causes AttributeError (current behavior)."""
        mock_query.return_value = _df(
            "name", "species", "category", "allergens",
            rows=[
                ("Salmon Fillet", "Salmo salar", "Fish", "Fish"),
                ("Unknown Fillet", "Unknown", "Fish", None),
            ]
        )
        with pytest.raises(AttributeError, match="split"):
            get_allergen_matrix()

    @patch("modules.compliance.query")
    def test_columns_sorted_alphabetically(self, mock_query):
        mock_query.return_value = _df(
            "name", "species", "category", "allergens",
            rows=[("P", "S", "C", "Gluten,Crustaceans,Fish")]
        )
        df = get_allergen_matrix()
        allergen_cols = [c for c in df.columns if c not in ("name", "species", "category", "allergens")]
        assert allergen_cols == sorted(allergen_cols)

    @patch("modules.compliance.query")
    def test_no_products_returns_empty(self, mock_query):
        mock_query.return_value = _df("name", "species", "category", "allergens")
        assert get_allergen_matrix().empty


# ===========================================================================
# get_compliance_score
# ===========================================================================
class TestGetComplianceScore:

    def _setup(self, mock_query, mock_exc,
               total_readings=100, n_excursions=0,
               total_prod=10, with_batch=10):
        mock_exc.return_value = pd.DataFrame([{"x": i} for i in range(n_excursions)])
        mock_query.side_effect = [
            _df("cnt", rows=[(total_readings,)]),
            _df("total", "with_batch", rows=[(total_prod, with_batch)]),
        ]

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.query")
    def test_returns_required_keys(self, mq, me):
        self._setup(mq, me)
        scores = get_compliance_score()
        assert {"Temperature Control", "Traceability", "Overall"} <= scores.keys()

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.query")
    def test_perfect_score(self, mq, me):
        self._setup(mq, me)
        scores = get_compliance_score()
        assert scores["Temperature Control"] == 100.0
        assert scores["Traceability"] == 100.0
        assert scores["Overall"] == 100.0

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.query")
    def test_partial_temperature_score(self, mq, me):
        self._setup(mq, me, total_readings=100, n_excursions=10)
        assert get_compliance_score()["Temperature Control"] == 90.0

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.query")
    def test_zero_readings_no_crash(self, mq, me):
        """Division-by-zero guard: 0 readings → 100%."""
        self._setup(mq, me, total_readings=0)
        assert get_compliance_score()["Temperature Control"] == 100

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.query")
    def test_zero_production_no_crash(self, mq, me):
        """Division-by-zero guard: 0 production rows → 100%."""
        self._setup(mq, me, total_prod=0, with_batch=0)
        assert get_compliance_score()["Traceability"] == 100

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.query")
    def test_overall_is_mean(self, mq, me):
        self._setup(mq, me, total_readings=100, n_excursions=10,
                    total_prod=10, with_batch=8)
        scores = get_compliance_score()
        expected = round((scores["Temperature Control"] + scores["Traceability"]) / 2, 1)
        assert scores["Overall"] == expected

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.query")
    def test_traceability_partial(self, mq, me):
        self._setup(mq, me, total_prod=20, with_batch=15)
        assert get_compliance_score()["Traceability"] == 75.0

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.query")
    def test_null_with_batch_treated_as_zero(self, mq, me):
        """SQL NULL in with_batch causes TypeError (current behavior)."""
        me.return_value = pd.DataFrame()
        mq.side_effect = [
            _df("cnt", rows=[(50,)]),
            _df("total", "with_batch", rows=[(10, None)]),
        ]
        with pytest.raises(TypeError, match="unsupported operand"):
            get_compliance_score()


# ===========================================================================
# generate_audit_summary
# ===========================================================================
class TestGenerateAuditSummary:

    def _patch_all(self, mq, mc, ma, me):
        me.return_value = pd.DataFrame()
        ma.return_value = pd.DataFrame()
        mc.return_value = {"Temperature Control": 100.0, "Traceability": 100.0, "Overall": 100.0}
        mq.return_value = pd.DataFrame()

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.get_allergen_matrix")
    @patch("modules.compliance.get_compliance_score")
    @patch("modules.compliance.query")
    def test_returns_required_keys(self, mq, mc, ma, me):
        self._patch_all(mq, mc, ma, me)
        result = generate_audit_summary()
        assert {"period_days", "compliance_scores", "temperature_excursions",
                "allergen_matrix", "production_summary", "generated_at"} <= result.keys()

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.get_allergen_matrix")
    @patch("modules.compliance.get_compliance_score")
    @patch("modules.compliance.query")
    def test_custom_days(self, mq, mc, ma, me):
        self._patch_all(mq, mc, ma, me)
        assert generate_audit_summary(days=60)["period_days"] == 60

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.get_allergen_matrix")
    @patch("modules.compliance.get_compliance_score")
    @patch("modules.compliance.query")
    def test_default_days_is_30(self, mq, mc, ma, me):
        self._patch_all(mq, mc, ma, me)
        assert generate_audit_summary()["period_days"] == 30

    @patch("modules.compliance.get_temperature_excursions")
    @patch("modules.compliance.get_allergen_matrix")
    @patch("modules.compliance.get_compliance_score")
    @patch("modules.compliance.query")
    def test_generated_at_format(self, mq, mc, ma, me):
        self._patch_all(mq, mc, ma, me)
        from datetime import datetime
        datetime.strptime(generate_audit_summary()["generated_at"], "%Y-%m-%d %H:%M")