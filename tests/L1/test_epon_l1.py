# Copyright 2025 RDK Management
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""EPON HAL L1 tests: one parametrized test per HAL API.

Each EPON L1 workbook row (EPON_HAL/EPON_HAL_L1_TestCases.xlsx) becomes one
pytest parameter.  As for the other components, rows are either *static*
(declared in this file with ``hal_case`` marks) or *dynamic* (read from the
``valid``/``invalid`` groups of configs/epon_hal.json or the selected
``--profile``/``--epon-profile`` override).

Static rows cover the APIs whose inputs are fixed by the HAL contract:
version, init/deinit, the struct-based getters (NULL pointer and
``struct_size`` rejection), ``clear_stats``, ``reset_onu``, ``factory_reset``
and ``dpoe_hal_get_cpe_mac_table``.  ``epon_hal_set_oam_log_mask`` is dynamic:
its mask values and the expected status (``0`` or ``-4`` when OAM logging is
unsupported) are lab specific and come from the JSON profile.

Capability-dependent valid rows (transceiver statistics, OLT information,
DPoE CPE MAC table) expect ``EPON_HAL_SUCCESS`` when the profile
``capabilities`` section marks the feature supported, and
``EPON_HAL_ERROR_NOT_SUPPORTED`` otherwise.

Every test establishes its own HAL precondition (initialized, uninitialized,
DPoE mode or "after factory reset") and leaves the HAL initialized in the
profile's default DPoE mode afterwards.  Rows that change DUT state are
marked ``dut_write`` and run only with ``--allow-dut-state-changes``.

Return codes (epon_hal.h): ``EPON_HAL_SUCCESS`` = 0,
``EPON_HAL_ERROR_INVALID_PARAM`` = -1, ``EPON_HAL_ERROR_NOT_INITIALIZED`` = -2,
``EPON_HAL_ERROR_NOT_SUPPORTED`` = -4.
"""
from contextlib import contextmanager
import json

import pytest

from framework.core.core import selected_profile
from framework.raft.execution import assert_equal, field, run

COMPONENT = "epon"
pytestmark = [pytest.mark.raft, pytest.mark.component(COMPONENT), pytest.mark.L1]

EPON_HAL_SUCCESS = 0
EPON_HAL_ERROR_INVALID_PARAM = -1
EPON_HAL_ERROR_NOT_INITIALIZED = -2
EPON_HAL_ERROR_NOT_SUPPORTED = -4

EPON_HAL_API_VERSION = (1 << 24) | (0 << 16) | 0     # EPON_HAL_MAKE_VERSION(1, 0, 0)

NATIVE = "native"           # struct_size = sizeof(<struct>)
ZERO = "zero"               # struct_size = 0
SHORT = "short"             # struct_size = sizeof(<struct>) - 1
LONG = "long"               # struct_size = sizeof(<struct>) + 1

CAPABILITY_KEYS = ("dpoe", "transceiver_stats", "olt_info")
LINK_COUNTERS = ("packets_sent", "packets_received", "bytes_sent", "bytes_received")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _cases(api, rows):
    """Turn (case_type, *inputs, expected_status) rows into hal_case params.

    Case IDs are numbered per case type in declaration order, as in the other
    components; an optional trailing ``dut_write=True`` keyword marks the row.
    """
    counters = {"valid": 0, "invalid": 0}
    params = []
    for row in rows:
        values, marks = list(row), []
        if isinstance(values[-1], dict):
            if values.pop().get("dut_write"):
                marks.append(pytest.mark.dut_write)
        case_type = values[0]
        counters[case_type] += 1
        marks.insert(0, pytest.mark.hal_case(api=api, case_type=case_type,
                                             case_id=counters[case_type]))
        params.append(pytest.param(*values, marks=marks))
    return params


def _json(**parameters):
    return json.dumps(parameters, separators=(",", ":"))


def _hal(raft_env, api, payload=None, *, output_pointer=None):
    """Run ``epon_hal_<api>`` (or a full API name) through the DUT CLI."""
    name = api if "_hal_" in api else f"epon_hal_{api}"
    return run(COMPONENT, raft_env, name, payload, output_pointer=output_pointer)


def _status(result):
    return field(result["output"], "status")


def _check(result, case_type, expected_status, context):
    """Assert the API status and the CLI exit code (0 iff status is 0)."""
    status = _status(result)
    assert_equal(status, expected_status, f"{context} [{case_type}] status")
    assert_equal(result["returncode"], 0 if status == EPON_HAL_SUCCESS else 1,
                 f"{context} [{case_type}] CLI exit code")
    return status


def _expected_if(supported):
    return EPON_HAL_SUCCESS if supported else EPON_HAL_ERROR_NOT_SUPPORTED


def _deinit(raft_env):
    """Deinitialize; an already uninitialized HAL (-2) is also acceptable."""
    status = _status(_hal(raft_env, "deinit"))
    assert status in (EPON_HAL_SUCCESS, EPON_HAL_ERROR_NOT_INITIALIZED), \
        f"precondition epon_hal_deinit returned {status}"


def _init(raft_env, dpoe):
    assert_equal(_status(_hal(raft_env, "init", _json(dpoe_enabled=int(dpoe)))),
                 EPON_HAL_SUCCESS, "precondition epon_hal_init status")


def _factory_reset(raft_env):
    assert_equal(_status(_hal(raft_env, "factory_reset")), EPON_HAL_SUCCESS,
                 "precondition epon_hal_factory_reset status")


@contextmanager
def _hal_state(raft_env, capabilities, *, initialized=True, dpoe=None,
               after_factory_reset=False):
    """Establish the HAL precondition and restore the default initialized state.

    ``initialized=False`` leaves the HAL deinitialized; ``after_factory_reset``
    runs a factory reset from an initialized HAL and leaves it uninitialized as
    the contract requires.  On exit the HAL is always re-initialized with the
    profile's default DPoE mode (restore semantics as for setter tests).
    """
    default_dpoe = capabilities["dpoe"]
    _deinit(raft_env)
    if initialized or after_factory_reset:
        _init(raft_env, default_dpoe if dpoe is None else dpoe)
    if after_factory_reset:
        _factory_reset(raft_env)
    try:
        yield
    finally:
        _deinit(raft_env)
        _init(raft_env, default_dpoe)


def _getter(raft_env, api, output_pointer, struct_size):
    payload = None if struct_size in (None, NATIVE) else _json(struct_size=struct_size)
    return _hal(raft_env, api, payload,
                output_pointer=None if output_pointer == "DEFAULT" else output_pointer)


def _getter_rows(initialized_rows):
    """Standard getter rows: (case_type, output_pointer, struct_size, initialized, expected)."""
    return [("valid", "DEFAULT", NATIVE, True, EPON_HAL_SUCCESS), *initialized_rows,
            ("invalid", "DEFAULT", NATIVE, False, EPON_HAL_ERROR_NOT_INITIALIZED)]


def _run_getter_case(raft_env, capabilities, api, case_type, output_pointer, struct_size,
                     initialized, expected_status, *, dpoe=None, after_factory_reset=False):
    with _hal_state(raft_env, capabilities, initialized=initialized, dpoe=dpoe,
                    after_factory_reset=after_factory_reset):
        _check(_getter(raft_env, api, output_pointer, struct_size), case_type,
               expected_status, f"epon_hal_{api}")


# --------------------------------------------------------------------------- #
# Profile fixture sections
# --------------------------------------------------------------------------- #
@pytest.fixture
def capabilities(request):
    """'capabilities' profile section: {dpoe, transceiver_stats, olt_info} booleans."""
    section = selected_profile(request.config, COMPONENT).get("capabilities")
    if not isinstance(section, dict) or any(
            not isinstance(section.get(key), bool) for key in CAPABILITY_KEYS):
        raise pytest.UsageError(
            "EPON profile must define 'capabilities' with boolean "
            + ", ".join(CAPABILITY_KEYS))
    return section


@pytest.fixture
def clear_stats_tolerance(request):
    """'clear_stats' profile section: packet/byte tolerances after clearing."""
    section = selected_profile(request.config, COMPONENT).get("clear_stats")
    if not isinstance(section, dict) or any(
            not isinstance(section.get(key), int) or isinstance(section.get(key), bool)
            or section[key] < 0 for key in ("packet_tolerance", "byte_tolerance")):
        raise pytest.UsageError(
            "EPON profile must define 'clear_stats' with non-negative integer "
            "'packet_tolerance' and 'byte_tolerance'")
    return section


@pytest.fixture
def oam_log_mask_baseline(request):
    """'oam_log_mask_baseline' profile value restored after mask changes (no getter exists)."""
    value = selected_profile(request.config, COMPONENT).get("oam_log_mask_baseline")
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 0xFFFFFFFF:
        raise pytest.UsageError("EPON profile must define a uint32 'oam_log_mask_baseline'")
    return value


# --------------------------------------------------------------------------- #
# epon_hal_get_version (row 1)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="version")
@pytest.mark.parametrize("case_type, expected_version", _cases(
    "epon_hal_get_version", [("valid", EPON_HAL_API_VERSION)]))
def test_01_epon_hal_get_version(raft_env, case_type, expected_version):
    """Row 1: the version matches EPON_HAL_API_VERSION regardless of init state."""
    result = _hal(raft_env, "get_version")
    assert_equal(field(result["output"], "version"), expected_version,
                 f"epon_hal_get_version [{case_type}] version")
    assert_equal(result["returncode"], 0, f"epon_hal_get_version [{case_type}] CLI exit code")


# --------------------------------------------------------------------------- #
# epon_hal_init (rows 2-7, 60)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="lifecycle")
@pytest.mark.dut_write
@pytest.mark.parametrize("case_type, output_pointer, struct_size, callbacks, precondition, expected_status", _cases(
    "epon_hal_init", [
        ("valid", "DEFAULT", NATIVE, "valid", "uninitialized", EPON_HAL_SUCCESS),                  # row 2
        ("valid", "DEFAULT", NATIVE, "valid", "after_factory_reset", EPON_HAL_SUCCESS),            # row 60
        ("invalid", "NULL", NATIVE, "valid", "uninitialized", EPON_HAL_ERROR_INVALID_PARAM),       # row 3
        ("invalid", "DEFAULT", ZERO, "valid", "uninitialized", EPON_HAL_ERROR_INVALID_PARAM),      # row 4
        ("invalid", "DEFAULT", SHORT, "valid", "uninitialized", EPON_HAL_ERROR_INVALID_PARAM),     # row 5
        ("invalid", "DEFAULT", LONG, "valid", "uninitialized", EPON_HAL_ERROR_INVALID_PARAM),      # row 6
        ("invalid", "DEFAULT", NATIVE, "null", "uninitialized", EPON_HAL_ERROR_INVALID_PARAM),     # row 7
    ]))
def test_02_epon_hal_init(raft_env, capabilities, case_type, output_pointer, struct_size,
                          callbacks, precondition, expected_status):
    """Rows 2-7, 60: init accepts a valid config and rejects NULL/bad size/NULL callbacks.

    ``output_pointer="NULL"`` passes a NULL config pointer; ``struct_size`` and
    ``callbacks`` describe how the CLI fills ``epon_hal_config_t``.
    """
    with _hal_state(raft_env, capabilities, initialized=False,
                    after_factory_reset=(precondition == "after_factory_reset")):
        result = _hal(raft_env, "init",
                      _json(dpoe_enabled=int(capabilities["dpoe"]), struct_size=struct_size,
                            callbacks=callbacks),
                      output_pointer=None if output_pointer == "DEFAULT" else output_pointer)
        _check(result, case_type, expected_status, "epon_hal_init")


# --------------------------------------------------------------------------- #
# epon_hal_deinit (rows 8-9)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="lifecycle")
@pytest.mark.dut_write
@pytest.mark.parametrize("case_type, initialized, expected_status", _cases(
    "epon_hal_deinit", [
        ("valid", True, EPON_HAL_SUCCESS),                      # row 8
        ("invalid", False, EPON_HAL_ERROR_NOT_INITIALIZED),     # row 9
    ]))
def test_03_epon_hal_deinit(raft_env, capabilities, case_type, initialized, expected_status):
    """Rows 8-9: deinit succeeds once and is rejected when the HAL is not initialized."""
    with _hal_state(raft_env, capabilities, initialized=initialized):
        _check(_hal(raft_env, "deinit"), case_type, expected_status, "epon_hal_deinit")


# --------------------------------------------------------------------------- #
# epon_hal_get_link_stats (rows 10-14, 59)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="statistics")
@pytest.mark.parametrize("case_type, output_pointer, struct_size, precondition, expected_status", _cases(
    "epon_hal_get_link_stats", [
        ("valid", "DEFAULT", NATIVE, "initialized", EPON_HAL_SUCCESS),                      # row 10
        ("invalid", "NULL", NATIVE, "initialized", EPON_HAL_ERROR_INVALID_PARAM),           # row 11
        ("invalid", "DEFAULT", ZERO, "initialized", EPON_HAL_ERROR_INVALID_PARAM),          # row 12
        ("invalid", "DEFAULT", SHORT, "initialized", EPON_HAL_ERROR_INVALID_PARAM),         # row 13
        ("invalid", "DEFAULT", NATIVE, "uninitialized", EPON_HAL_ERROR_NOT_INITIALIZED),    # row 14
        ("invalid", "DEFAULT", NATIVE, "after_factory_reset", EPON_HAL_ERROR_NOT_INITIALIZED,
         {"dut_write": True}),                                                              # row 59
    ]))
def test_04_epon_hal_get_link_stats(raft_env, capabilities, case_type, output_pointer,
                                    struct_size, precondition, expected_status):
    """Rows 10-14, 59: link statistics readout, parameter rejection and init-state checks."""
    _run_getter_case(raft_env, capabilities, "get_link_stats", case_type, output_pointer,
                     struct_size, precondition == "initialized", expected_status,
                     after_factory_reset=(precondition == "after_factory_reset"))


# --------------------------------------------------------------------------- #
# epon_hal_get_transceiver_stats (rows 15-19)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="statistics")
@pytest.mark.parametrize("case_type, output_pointer, struct_size, initialized, expected_status", _cases(
    "epon_hal_get_transceiver_stats", [
        ("valid", "DEFAULT", NATIVE, True, "capability"),                               # row 15
        ("invalid", "NULL", NATIVE, True, EPON_HAL_ERROR_INVALID_PARAM),                # row 16
        ("invalid", "DEFAULT", ZERO, True, EPON_HAL_ERROR_INVALID_PARAM),               # row 17
        ("invalid", "DEFAULT", LONG, True, EPON_HAL_ERROR_INVALID_PARAM),               # row 18
        ("invalid", "DEFAULT", NATIVE, False, EPON_HAL_ERROR_NOT_INITIALIZED),          # row 19
    ]))
def test_05_epon_hal_get_transceiver_stats(raft_env, capabilities, case_type, output_pointer,
                                           struct_size, initialized, expected_status):
    """Rows 15-19: transceiver statistics (SUCCESS, or NOT_SUPPORTED per profile capability)."""
    if expected_status == "capability":
        expected_status = _expected_if(capabilities["transceiver_stats"])
    _run_getter_case(raft_env, capabilities, "get_transceiver_stats", case_type,
                     output_pointer, struct_size, initialized, expected_status)


# --------------------------------------------------------------------------- #
# epon_hal_get_llid_info (rows 20-22)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="link_info")
@pytest.mark.parametrize("case_type, output_pointer, struct_size, initialized, expected_status", _cases(
    "epon_hal_get_llid_info", _getter_rows([
        ("invalid", "NULL", NATIVE, True, EPON_HAL_ERROR_INVALID_PARAM),                # row 21
    ])))
def test_06_epon_hal_get_llid_info(raft_env, capabilities, case_type, output_pointer,
                                   struct_size, initialized, expected_status):
    """Rows 20-22: LLID list readout, NULL rejection and uninitialized rejection."""
    _run_getter_case(raft_env, capabilities, "get_llid_info", case_type, output_pointer,
                     struct_size, initialized, expected_status)


# --------------------------------------------------------------------------- #
# epon_hal_get_manufacturer_info (rows 23-27)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="device_info")
@pytest.mark.parametrize("case_type, output_pointer, struct_size, initialized, expected_status", _cases(
    "epon_hal_get_manufacturer_info", [
        ("valid", "DEFAULT", NATIVE, True, EPON_HAL_SUCCESS),                           # row 23
        ("invalid", "NULL", NATIVE, True, EPON_HAL_ERROR_INVALID_PARAM),                # row 24
        ("invalid", "DEFAULT", ZERO, True, EPON_HAL_ERROR_INVALID_PARAM),               # row 25
        ("invalid", "DEFAULT", SHORT, True, EPON_HAL_ERROR_INVALID_PARAM),              # row 26
        ("invalid", "DEFAULT", NATIVE, False, EPON_HAL_ERROR_NOT_INITIALIZED),          # row 27
    ]))
def test_07_epon_hal_get_manufacturer_info(raft_env, capabilities, case_type, output_pointer,
                                           struct_size, initialized, expected_status):
    """Rows 23-27: manufacturer information readout and parameter/state rejection."""
    _run_getter_case(raft_env, capabilities, "get_manufacturer_info", case_type,
                     output_pointer, struct_size, initialized, expected_status)


# --------------------------------------------------------------------------- #
# epon_hal_clear_stats (rows 28-29)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="statistics")
@pytest.mark.dut_write
@pytest.mark.parametrize("case_type, initialized, expected_status", _cases(
    "epon_hal_clear_stats", [
        ("valid", True, EPON_HAL_SUCCESS),                      # row 28
        ("invalid", False, EPON_HAL_ERROR_NOT_INITIALIZED),     # row 29
    ]))
def test_08_epon_hal_clear_stats(raft_env, capabilities, clear_stats_tolerance, case_type,
                                 initialized, expected_status):
    """Rows 28-29: clearing resets link counters (within profile tolerances)."""
    with _hal_state(raft_env, capabilities, initialized=initialized):
        _check(_hal(raft_env, "clear_stats"), case_type, expected_status, "epon_hal_clear_stats")
        if expected_status != EPON_HAL_SUCCESS:
            return
        stats = _hal(raft_env, "get_link_stats")
        assert_equal(_status(stats), EPON_HAL_SUCCESS, "epon_hal_get_link_stats after clear status")
        for name in LINK_COUNTERS:
            tolerance = clear_stats_tolerance[
                "packet_tolerance" if name.startswith("packets") else "byte_tolerance"]
            value = field(stats["output"], name)
            assert 0 <= value <= tolerance, \
                f"epon_hal_clear_stats [{case_type}] {name}={value} exceeds tolerance {tolerance}"


# --------------------------------------------------------------------------- #
# epon_hal_get_link_info (rows 30-32)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="link_info")
@pytest.mark.parametrize("case_type, output_pointer, struct_size, initialized, expected_status", _cases(
    "epon_hal_get_link_info", _getter_rows([
        ("invalid", "NULL", NATIVE, True, EPON_HAL_ERROR_INVALID_PARAM),                # row 31
    ])))
def test_09_epon_hal_get_link_info(raft_env, capabilities, case_type, output_pointer,
                                   struct_size, initialized, expected_status):
    """Rows 30-32: link information readout, NULL rejection and uninitialized rejection."""
    _run_getter_case(raft_env, capabilities, "get_link_info", case_type, output_pointer,
                     struct_size, initialized, expected_status)


# --------------------------------------------------------------------------- #
# epon_hal_get_interface_list (rows 33-35)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="link_info")
@pytest.mark.parametrize("case_type, output_pointer, struct_size, initialized, expected_status", _cases(
    "epon_hal_get_interface_list", _getter_rows([
        ("invalid", "NULL", NATIVE, True, EPON_HAL_ERROR_INVALID_PARAM),                # row 34
    ])))
def test_10_epon_hal_get_interface_list(raft_env, capabilities, case_type, output_pointer,
                                        struct_size, initialized, expected_status):
    """Rows 33-35: interface list readout, NULL rejection and uninitialized rejection."""
    _run_getter_case(raft_env, capabilities, "get_interface_list", case_type, output_pointer,
                     struct_size, initialized, expected_status)


# --------------------------------------------------------------------------- #
# epon_hal_get_olt_info (rows 36-40)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="link_info")
@pytest.mark.parametrize("case_type, output_pointer, struct_size, initialized, expected_status", _cases(
    "epon_hal_get_olt_info", [
        ("valid", "DEFAULT", NATIVE, True, "capability"),                               # row 36
        ("invalid", "NULL", NATIVE, True, EPON_HAL_ERROR_INVALID_PARAM),                # row 37
        ("invalid", "DEFAULT", ZERO, True, EPON_HAL_ERROR_INVALID_PARAM),               # row 38
        ("invalid", "DEFAULT", LONG, True, EPON_HAL_ERROR_INVALID_PARAM),               # row 39
        ("invalid", "DEFAULT", NATIVE, False, EPON_HAL_ERROR_NOT_INITIALIZED),          # row 40
    ]))
def test_11_epon_hal_get_olt_info(raft_env, capabilities, case_type, output_pointer,
                                  struct_size, initialized, expected_status):
    """Rows 36-40: OLT information (SUCCESS, or NOT_SUPPORTED per profile capability)."""
    if expected_status == "capability":
        expected_status = _expected_if(capabilities["olt_info"])
    _run_getter_case(raft_env, capabilities, "get_olt_info", case_type, output_pointer,
                     struct_size, initialized, expected_status)


# --------------------------------------------------------------------------- #
# epon_hal_set_oam_log_mask (rows 41-51) - dynamic
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="oam")
@pytest.mark.dut_write
@pytest.mark.profile(section="epon_hal_set_oam_log_mask", groups=("valid", "invalid"),
                     inputs={"oam_log_mask": "oam_log_mask", "initialized": "initialized"},
                     expected={"expected_status": "expected_status"})
def test_12_epon_hal_set_oam_log_mask(raft_env, capabilities, oam_log_mask_baseline, api_name,
                                      case_type, oam_log_mask, initialized, expected_status):
    """Rows 41-51: OAM log mask values from the profile; rejected when uninitialized.

    There is no mask getter, so the profile's ``oam_log_mask_baseline`` is
    written back after each valid case.
    """
    with _hal_state(raft_env, capabilities, initialized=bool(initialized)):
        try:
            _check(run(COMPONENT, raft_env, api_name,
                       parameters_json=_json(oam_log_mask=oam_log_mask)),
                   case_type, expected_status, api_name)
        finally:
            if initialized:
                assert_equal(_status(run(COMPONENT, raft_env, api_name,
                                         parameters_json=_json(oam_log_mask=oam_log_mask_baseline))),
                             expected_status if case_type == "valid" else EPON_HAL_SUCCESS,
                             f"{api_name} restore baseline status")


# --------------------------------------------------------------------------- #
# dpoe_hal_get_cpe_mac_table (rows 52-55)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="dpoe")
@pytest.mark.dut_write
@pytest.mark.parametrize("case_type, output_pointer, dpoe_enabled, initialized, expected_status", _cases(
    "dpoe_hal_get_cpe_mac_table", [
        ("valid", "DEFAULT", True, True, "capability"),                                 # row 52
        ("invalid", "NULL", True, True, EPON_HAL_ERROR_INVALID_PARAM),                  # row 53
        ("invalid", "DEFAULT", False, True, EPON_HAL_ERROR_NOT_SUPPORTED),              # row 54
        ("invalid", "DEFAULT", True, False, EPON_HAL_ERROR_NOT_INITIALIZED),            # row 55
    ]))
def test_13_dpoe_hal_get_cpe_mac_table(raft_env, capabilities, case_type, output_pointer,
                                       dpoe_enabled, initialized, expected_status):
    """Rows 52-55: CPE MAC table needs an initialized HAL in DPoE mode.

    The init DPoE mode is a test input, so the row is marked dut_write.
    """
    if expected_status == "capability":
        expected_status = _expected_if(capabilities["dpoe"])
    _run_getter_case(raft_env, capabilities, "dpoe_hal_get_cpe_mac_table", case_type,
                     output_pointer, NATIVE, initialized, expected_status, dpoe=dpoe_enabled)


# --------------------------------------------------------------------------- #
# epon_hal_reset_onu (rows 56-57)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="reset")
@pytest.mark.dut_write
@pytest.mark.parametrize("case_type, initialized, expected_status", _cases(
    "epon_hal_reset_onu", [
        ("valid", True, EPON_HAL_SUCCESS),                      # row 56
        ("invalid", False, EPON_HAL_ERROR_NOT_INITIALIZED),     # row 57
    ]))
def test_14_epon_hal_reset_onu(raft_env, capabilities, case_type, initialized, expected_status):
    """Rows 56-57: ONU reset succeeds when initialized and is rejected otherwise."""
    with _hal_state(raft_env, capabilities, initialized=initialized):
        _check(_hal(raft_env, "reset_onu"), case_type, expected_status, "epon_hal_reset_onu")
        if expected_status == EPON_HAL_SUCCESS:
            assert_equal(_status(_hal(raft_env, "get_link_info")), EPON_HAL_SUCCESS,
                         "epon_hal_get_link_info after reset_onu status")


# --------------------------------------------------------------------------- #
# epon_hal_factory_reset (row 58)
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="reset")
@pytest.mark.dut_write
@pytest.mark.parametrize("case_type, initialized, expected_status", _cases(
    "epon_hal_factory_reset", [
        ("valid", True, EPON_HAL_SUCCESS),                      # row 58
    ]))
def test_15_epon_hal_factory_reset(raft_env, capabilities, case_type, initialized,
                                   expected_status):
    """Row 58: factory reset succeeds; re-initialization is required afterwards (rows 59-60)."""
    with _hal_state(raft_env, capabilities, initialized=initialized):
        _check(_hal(raft_env, "factory_reset"), case_type, expected_status,
               "epon_hal_factory_reset")
