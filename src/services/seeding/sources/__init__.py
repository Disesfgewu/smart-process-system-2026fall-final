"""Public manufacturing dataset adapters (DatasetSource protocol and registry).

Modules: ``base`` (the ``DatasetSource`` protocol, ``DEFAULT_SEED`` and
``allocate_slice_counts``), ``tl_caxton`` (TL-Caxton, additive manufacturing) and
``mvtec_loco`` (MVTec LOCO AD splicing_connectors). ``SOURCES`` maps each image source name to
its default adapter instance; ``ai4i`` (AI4I 2020 machine sensors, ``Ai4iSource``) is tabular
and is loaded by ``seed`` separately into ``machine_readings``.
"""

from src.services.seeding.sources.ai4i import (
    AI4I_CSV_NAME,
    Ai4iSource,
    parse_ai4i_csv,
    simulated_machine_and_time,
)
from src.services.seeding.sources.base import DEFAULT_SEED, DatasetSource, allocate_slice_counts
from src.services.seeding.sources.mvtec_loco import MVTEC_LOCO_MAX_LONG_SIDE, MvtecLocoSource
from src.services.seeding.sources.tl_caxton import (
    TL_CAXTON_EXPECTED_SIZE,
    TL_CAXTON_GOOD_FLOW_MAX,
    TL_CAXTON_GOOD_FLOW_MIN,
    TL_CAXTON_MIN_BRIGHTNESS,
    TL_CAXTON_TEACHING_BBOX,
    TlCaxtonSource,
)

SOURCES: dict[str, DatasetSource] = {
    "tl-caxton": TlCaxtonSource(),
    "mvtec-loco": MvtecLocoSource(),
}

__all__ = [
    "AI4I_CSV_NAME",
    "DEFAULT_SEED",
    "MVTEC_LOCO_MAX_LONG_SIDE",
    "SOURCES",
    "TL_CAXTON_EXPECTED_SIZE",
    "TL_CAXTON_GOOD_FLOW_MAX",
    "TL_CAXTON_GOOD_FLOW_MIN",
    "TL_CAXTON_MIN_BRIGHTNESS",
    "TL_CAXTON_TEACHING_BBOX",
    "Ai4iSource",
    "DatasetSource",
    "MvtecLocoSource",
    "TlCaxtonSource",
    "allocate_slice_counts",
    "parse_ai4i_csv",
    "simulated_machine_and_time",
]
