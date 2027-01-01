"""Framework capture: DLT streaming/filtering, packet sniffing."""

import pytest

from framework.base import BaseTestCase

pytestmark = pytest.mark.framework
offline = pytest.mark.offline


class TestDltFilterRules(BaseTestCase):
    @offline
    def test_dlt_filter_rules(self):
        from framework.logs import DltFilter, filter_dlt

        records = [
            {"context": "DEM", "level": "ERROR", "message": "DTC stored"},
            {"context": "BOOT", "level": "INFO", "message": "ECU running"},
            {"context": "DEM", "level": "INFO", "message": "cleared"},
        ]
        assert len(filter_dlt(records, context="DEM")) == 2
        assert len(filter_dlt(records, max_level="WARN")) == 1
        assert len(filter_dlt(
            records, contexts=("DEM", "BOOT"), levels=("INFO",)
        )) == 2
        assert filter_dlt(records, regex=r"DTC.*stored")
        assert DltFilter(contains="running").matches(records[1])
