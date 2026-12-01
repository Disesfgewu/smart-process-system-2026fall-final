"""AI4I 2020 Predictive Maintenance adapter (UCI ML Repository id 601, CC BY 4.0).

Raw data: ``ai4i2020.csv`` inside the UCI zip, 10,000 rows of synthetic milling data with the
columns UDI, Product ID, Type (L/M/H), Air temperature [K], Process temperature [K],
Rotational speed [rpm], Torque [Nm], Tool wear [min], Machine failure and the five failure-mode
flags TWF, HDF, PWF, OSF, RNF (file encoding: UTF-8 with BOM, CRLF line ends).

Simulation assumption (not part of the dataset): the raw data has no machine or time columns,
so every row is assigned to one of ten machines and an hourly timestamp from its UDI alone::

    machine_id = f"M{((udi - 1) % 10) + 1:02d}"           # M01..M10, round robin
    ts = 2026-10-01T00:00:00+08:00 + ((udi - 1) // 10) hours

UDI 1..10 are therefore the first hour of M01..M10, and the 10,000 rows span 1,000 hours
(2026-10-01 00:00 to 2026-11-11 15:00, Asia/Taipei). The rule is deterministic, so every seed
gives each reading the same machine and time; it lets the assistant answer "which machine,
when" questions but carries no physical meaning beyond the row order of the dataset.
"""

from __future__ import annotations

import csv
import io
import logging
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pydantic

from src.core.config import write_atomic
from src.core.errors import BackendError, NotFoundError, ValidationError
from src.db.models import MachineReading
from src.schemas.machine import PLANT_TZ
from src.services.seeding._io import DEFAULT_HTTP_TIMEOUT, _download_file, _http_client

logger = logging.getLogger(__name__)

AI4I_CSV_NAME = "ai4i2020.csv"
AI4I_MACHINE_COUNT = 10
AI4I_START = datetime(2026, 10, 1, 0, 0, tzinfo=PLANT_TZ)

# CSV header -> MachineReading field.
_COLUMNS: dict[str, str] = {
    "UDI": "udi",
    "Product ID": "product_id",
    "Type": "product_type",
    "Air temperature [K]": "air_temp_k",
    "Process temperature [K]": "process_temp_k",
    "Rotational speed [rpm]": "rotational_speed_rpm",
    "Torque [Nm]": "torque_nm",
    "Tool wear [min]": "tool_wear_min",
    "Machine failure": "machine_failure",
    "TWF": "twf",
    "HDF": "hdf",
    "PWF": "pwf",
    "OSF": "osf",
    "RNF": "rnf",
}
_FLAG_FIELDS = frozenset({"machine_failure", "twf", "hdf", "pwf", "osf", "rnf"})


def simulated_machine_and_time(udi: int) -> tuple[str, datetime]:
    """The documented simulation rule: (machine_id, ts) of the 1-based UDI."""
    if udi < 1:
        raise ValidationError(f"UDI must be >= 1, got {udi}")
    machine_id = f"M{((udi - 1) % AI4I_MACHINE_COUNT) + 1:02d}"
    return machine_id, AI4I_START + timedelta(hours=(udi - 1) // AI4I_MACHINE_COUNT)


def _parse_flag(raw: str, column: str, line_no: int) -> bool:
    value = raw.strip()
    if value not in {"0", "1"}:
        raise ValidationError(f"{AI4I_CSV_NAME} line {line_no}: {column} must be 0/1, got {raw!r}")
    return value == "1"


def parse_ai4i_csv(text: str) -> list[MachineReading]:
    """Parse ai4i2020.csv text into readings with simulated machine ids and timestamps."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    header = [name.strip() for name in reader.fieldnames or []]
    missing = [name for name in _COLUMNS if name not in header]
    if missing:
        raise ValidationError(f"{AI4I_CSV_NAME} is missing columns: {missing}")

    readings: list[MachineReading] = []
    seen: set[int] = set()
    for line_no, raw_row in enumerate(reader, start=2):
        row = {key.strip(): (value or "") for key, value in raw_row.items() if key is not None}
        values: dict[str, object] = {}
        try:
            for column, field in _COLUMNS.items():
                cell = row[column]
                values[field] = (
                    _parse_flag(cell, column, line_no) if field in _FLAG_FIELDS else cell.strip()
                )
            udi = int(str(values["udi"]))
            machine_id, ts = simulated_machine_and_time(udi)
            reading = MachineReading.model_validate(
                {**values, "udi": udi, "machine_id": machine_id, "ts": ts}
            )
        except (ValueError, pydantic.ValidationError) as exc:
            raise ValidationError(f"{AI4I_CSV_NAME} line {line_no}: {exc}") from exc
        if reading.udi in seen:
            raise ValidationError(f"{AI4I_CSV_NAME} line {line_no}: duplicate UDI {reading.udi}")
        seen.add(reading.udi)
        readings.append(reading)
    return readings


class Ai4iSource:
    """Adapter for the UCI AI4I 2020 Predictive Maintenance Dataset (tabular, no images)."""

    name: str = "ai4i-2020"
    license: str = "CC BY 4.0"
    url: str = "https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset"
    ZIP_URL: str = (
        "https://archive.ics.uci.edu/static/public/601/ai4i+2020+predictive+maintenance+dataset.zip"
    )
    ZIP_NAME: str = "ai4i2020.zip"

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        self._transport = transport
        self._timeout = timeout

    def fetch(self, cache_dir: Path) -> None:
        """Download the UCI zip and extract ai4i2020.csv, skipping a cached CSV."""
        csv_path = cache_dir / AI4I_CSV_NAME
        if csv_path.is_file() and csv_path.stat().st_size > 0:
            return
        cache_dir.mkdir(parents=True, exist_ok=True)
        zip_path = cache_dir / self.ZIP_NAME
        with _http_client(self._transport, self._timeout) as client:
            _download_file(self.ZIP_URL, zip_path, client)
        try:
            with zipfile.ZipFile(zip_path) as archive:
                # Read only the expected member by name: no archive paths reach the filesystem.
                data = archive.read(AI4I_CSV_NAME)
        except KeyError as exc:
            raise BackendError(f"{zip_path} does not contain {AI4I_CSV_NAME}") from exc
        except (OSError, zipfile.BadZipFile) as exc:
            zip_path.unlink(missing_ok=True)
            raise BackendError(f"Invalid AI4I zip {zip_path}: {exc}") from exc
        write_atomic(csv_path, data)
        logger.info("Extracted %s (%d bytes)", csv_path, len(data))

    def readings(self, cache_dir: Path) -> list[MachineReading]:
        """Parse the cached CSV into readings (simulated machine ids and timestamps)."""
        csv_path = cache_dir / AI4I_CSV_NAME
        if not csv_path.is_file():
            raise NotFoundError(f"AI4I CSV not found: {csv_path}; run fetch first")
        try:
            text = csv_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise ValidationError(f"Failed to read {csv_path}: {exc}") from exc
        return parse_ai4i_csv(text)
