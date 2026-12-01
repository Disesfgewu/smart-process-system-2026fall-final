"""Offline tests for the AI4I 2020 source: CSV parsing, simulation rule and zip download."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from src.core.errors import BackendError, NotFoundError, ValidationError
from src.schemas.machine import PLANT_TZ, FailureType
from src.services.seeding import Ai4iSource
from src.services.seeding.sources import (
    AI4I_CSV_NAME,
    parse_ai4i_csv,
    simulated_machine_and_time,
)
from tests.helpers import FIXTURE_AI4I_CSV

_HEADER = (
    "UDI,Product ID,Type,Air temperature [K],Process temperature [K],Rotational speed [rpm],"
    "Torque [Nm],Tool wear [min],Machine failure,TWF,HDF,PWF,OSF,RNF"
)


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buf.getvalue()


def test_simulation_rule_maps_udi_to_machine_and_hour() -> None:
    assert simulated_machine_and_time(1) == ("M01", datetime(2026, 10, 1, 0, tzinfo=PLANT_TZ))
    assert simulated_machine_and_time(10) == ("M10", datetime(2026, 10, 1, 0, tzinfo=PLANT_TZ))
    assert simulated_machine_and_time(11) == ("M01", datetime(2026, 10, 1, 1, tzinfo=PLANT_TZ))
    assert simulated_machine_and_time(3794) == (
        "M04",
        datetime(2026, 10, 16, 19, tzinfo=PLANT_TZ),
    )
    # The last of the 10,000 rows: hour 999 after the start.
    assert simulated_machine_and_time(10000) == (
        "M10",
        datetime(2026, 11, 11, 15, tzinfo=PLANT_TZ),
    )
    with pytest.raises(ValidationError):
        simulated_machine_and_time(0)


def test_parse_fixture_csv_with_bom_and_crlf() -> None:
    raw = FIXTURE_AI4I_CSV.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw

    readings = parse_ai4i_csv(raw.decode("utf-8"))  # BOM left in: the parser strips it
    assert len(readings) == 29
    first = readings[0]
    assert first.udi == 1
    assert first.machine_id == "M01"
    assert first.product_id == "M14860"
    assert first.product_type == "M"
    assert first.air_temp_k == pytest.approx(298.1)
    assert first.process_temp_k == pytest.approx(308.6)
    assert first.rotational_speed_rpm == pytest.approx(1551)
    assert first.torque_nm == pytest.approx(42.8)
    assert first.tool_wear_min == pytest.approx(0)
    assert first.machine_failure is False
    assert first.failure_types() == []

    by_udi = {r.udi: r for r in readings}
    assert by_udi[70].failure_types() == [FailureType.PWF, FailureType.OSF]
    assert by_udi[3612].failure_types() == [FailureType.TWF, FailureType.RNF]
    # RNF without the machine-failure label is kept as-is (a known quirk of the raw data).
    assert by_udi[1222].machine_failure is False and by_udi[1222].rnf is True
    assert by_udi[3237].machine_id == "M07" and by_udi[3237].hdf is True


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("UDI,Type\n1,L\n", "missing columns"),
        (f"{_HEADER}\n1,L1,L,298,308,1500,40,0,2,0,0,0,0,0\n", "must be 0/1"),
        (f"{_HEADER}\n1,L1,X,298,308,1500,40,0,0,0,0,0,0,0\n", "line 2"),
        (f"{_HEADER}\n1,L1,L,hot,308,1500,40,0,0,0,0,0,0,0\n", "line 2"),
        (
            f"{_HEADER}\n1,L1,L,298,308,1500,40,0,0,0,0,0,0,0\n"
            "1,L2,L,298,308,1500,40,0,0,0,0,0,0,0\n",
            "duplicate UDI",
        ),
    ],
)
def test_parse_rejects_malformed_csv(body: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        parse_ai4i_csv(body)


def test_fetch_downloads_zip_once_extracts_csv_and_reports_errors(tmp_path: Path) -> None:
    payload = _zip_bytes({AI4I_CSV_NAME: FIXTURE_AI4I_CSV.read_bytes()})
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, content=payload)

    source = Ai4iSource(transport=httpx.MockTransport(handler), timeout=5.0)
    cache = tmp_path / "ai4i"
    source.fetch(cache)
    assert calls == [Ai4iSource.ZIP_URL]
    assert (cache / AI4I_CSV_NAME).read_bytes() == FIXTURE_AI4I_CSV.read_bytes()
    assert len(source.readings(cache)) == 29

    source.fetch(cache)  # cached CSV: no second download
    assert len(calls) == 1

    failing = Ai4iSource(transport=httpx.MockTransport(lambda _r: httpx.Response(503)))
    with pytest.raises(BackendError):
        failing.fetch(tmp_path / "down")

    wrong_member = _zip_bytes({"other.csv": b"x"})
    wrong = Ai4iSource(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=wrong_member))
    )
    with pytest.raises(BackendError, match=AI4I_CSV_NAME):
        wrong.fetch(tmp_path / "wrong")

    not_zip = Ai4iSource(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"no"))
    )
    with pytest.raises(BackendError, match="Invalid AI4I zip"):
        not_zip.fetch(tmp_path / "notzip")
    assert not (tmp_path / "notzip" / Ai4iSource.ZIP_NAME).exists()

    with pytest.raises(NotFoundError):
        Ai4iSource().readings(tmp_path / "empty")
