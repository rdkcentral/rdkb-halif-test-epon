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

"""EPON HAL L2 scenarios: multi-call lifecycle, recovery and readout flows.

L2 case IDs (1-22) are independent of the L1 workbook.  Every case combines
several HAL calls; ``--api`` selects the HAL API a scenario primarily
exercises (for example ``epon_hal_init`` or ``epon_hal_reset_onu``) and
``--case-id`` the row.  Every other HAL API a scenario calls is declared with
``requires_apis`` so the deployed-VL capability gate (``--list-apis``) can
skip, rather than fail, scenarios the DUT cannot serve.

Profile inputs (configs/epon_hal.json or the ``--profile``/``--epon-profile``
override) are read the same way as in L1: the ``capabilities`` section decides
the default DPoE mode and whether transceiver/OLT/DPoE readouts must succeed,
``clear_stats`` supplies counter tolerances, ``oam_log_mask_baseline`` is the
mask restored after OAM changes, ``reset_recovery`` bounds the ONU-reset
recovery wait and the valid rows of ``epon_hal_set_oam_log_mask`` supply the
masks exercised by the OAM scenario.

Every scenario leaves the HAL initialized in the profile's default DPoE mode.
All L2 tests are gated by ``--allow-dut-state-changes`` (tests/conftest.py).
"""
from contextlib import contextmanager
import json
import time

import pytest

from framework.core.core import selected_profile
from framework.raft.execution import assert_equal, field, run
from framework.reports.reporting import emit

COMPONENT = "epon"
pytestmark = [pytest.mark.raft, pytest.mark.component(COMPONENT), pytest.mark.L2]

EPON_HAL_SUCCESS = 0
EPON_HAL_ERROR_INVALID_PARAM = -1
EPON_HAL_ERROR_NOT_INITIALIZED = -2
EPON_HAL_ERROR_NOT_SUPPORTED = -4

EPON_HAL_API_VERSION = (1 << 24) | (0 << 16) | 0     # EPON_HAL_MAKE_VERSION(1, 0, 0)

NATIVE = "native"
ZERO = "zero"
SHORT = "short"
LONG = "long"

CORE_GETTERS = ("get_link_stats", "get_llid_info", "get_manufacturer_info",
                "get_link_info", "get_interface_list")
LINK_COUNTERS = ("packets_sent", "packets_received", "bytes_sent", "bytes_received")
# HAL calls made by _hal_state() around every scenario.
LIFECYCLE_APIS = ("init", "deinit")

DEFAULT_RESET_RECOVERY = {
    "settle_seconds": 5,            # delay after reset_onu before polling getters
    "timeout_seconds": 120,         # max time until get_link_info succeeds again
    "poll_interval_seconds": 5,     # delay between get_link_info polls
}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _json(**parameters):
    return json.dumps(parameters, separators=(",", ":"))


def _api_name(api):
    """Full dispatcher API name for a short ``get_link_info``-style name."""
    return api if "_hal_" in api else f"epon_hal_{api}"


def _hal(raft_env, api, payload=None, *, output_pointer=None):
    return run(COMPONENT, raft_env, _api_name(api), payload, output_pointer=output_pointer)


def _status(result):
    return field(result["output"], "status")


def _expect(result, expected_status, context):
    status = _status(result)
    assert_equal(status, expected_status, f"{context} status")
    assert_equal(result["returncode"], 0 if status == EPON_HAL_SUCCESS else 1,
                 f"{context} CLI exit code")
    return result


def _expect_ok(result, context):
    return _expect(result, EPON_HAL_SUCCESS, context)


def _deinit(raft_env):
    status = _status(_hal(raft_env, "deinit"))
    assert status in (EPON_HAL_SUCCESS, EPON_HAL_ERROR_NOT_INITIALIZED), \
        f"precondition epon_hal_deinit returned {status}"


def _init(raft_env, dpoe):
    _expect_ok(_hal(raft_env, "init", _json(dpoe_enabled=int(dpoe))), "epon_hal_init")


@contextmanager
def _hal_state(raft_env, capabilities, *, initialized=True, dpoe=None):
    """Establish the precondition; always end initialized in the default DPoE mode."""
    _deinit(raft_env)
    if initialized:
        _init(raft_env, capabilities["dpoe"] if dpoe is None else dpoe)
    try:
        yield
    finally:
        _deinit(raft_env)
        _init(raft_env, capabilities["dpoe"])


def _read_core_getters(raft_env, context):
    for api in CORE_GETTERS:
        _expect_ok(_hal(raft_env, api), f"{context}: epon_hal_{api}")


def _rows(api, case_type, rows, *, requires=()):
    """(case_id, label, *inputs) rows -> hal_case params keyed on a deployed HAL API.

    ``api`` is the HAL API the scenario primarily exercises (short or full name);
    pass a callable taking the row inputs when that API is itself a row input.
    ``requires`` lists every other HAL API the scenario calls.  Both feed
    ``framework.core.core.required_apis``, so each name must be one the EPON VL
    reports through ``--list-apis`` -- never a synthetic scenario label, which
    would make the capability gate skip the whole scenario.
    """
    params = []
    for case_id, label, *inputs in rows:
        primary = _api_name(api(*inputs) if callable(api) else api)
        marks = [pytest.mark.hal_case(api=primary, case_type=case_type, case_id=case_id)]
        extra = list(dict.fromkeys(
            name for name in map(_api_name, requires) if name != primary))
        if extra:
            marks.append(pytest.mark.requires_apis(*extra))
        params.append(pytest.param(*inputs, id=f"case{case_id:03d}-{label}", marks=marks))
    return params


# --------------------------------------------------------------------------- #
# Profile fixture sections
# --------------------------------------------------------------------------- #
@pytest.fixture
def capabilities(request):
    """'capabilities' profile section: {dpoe, transceiver_stats, olt_info} booleans."""
    section = selected_profile(request.config, COMPONENT).get("capabilities")
    assert isinstance(section, dict) and all(
        isinstance(section.get(key), bool) for key in ("dpoe", "transceiver_stats", "olt_info")), \
        "Profile must define 'capabilities' with boolean dpoe, transceiver_stats, olt_info"
    return section


@pytest.fixture
def clear_stats_tolerance(request):
    section = selected_profile(request.config, COMPONENT).get("clear_stats")
    assert isinstance(section, dict) and all(
        isinstance(section.get(key), int) and not isinstance(section.get(key), bool)
        and section[key] >= 0 for key in ("packet_tolerance", "byte_tolerance")), \
        "Profile must define 'clear_stats' with non-negative packet_tolerance/byte_tolerance"
    return section


@pytest.fixture
def oam_log_mask_baseline(request):
    value = selected_profile(request.config, COMPONENT).get("oam_log_mask_baseline")
    assert isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFFFFFFFF, \
        "Profile must define a uint32 'oam_log_mask_baseline'"
    return value


@pytest.fixture
def oam_log_masks(request):
    """Masks of the valid rows of 'epon_hal_set_oam_log_mask' plus their expected status."""
    section = selected_profile(request.config, COMPONENT).get("epon_hal_set_oam_log_mask")
    assert isinstance(section, dict), "Profile must define 'epon_hal_set_oam_log_mask'"
    valid = section.get("valid", {})
    cases = valid.get("cases")
    assert cases, "'epon_hal_set_oam_log_mask' must define at least one valid case"
    masks = [case["parameters"]["oam_log_mask"] for case in cases]
    assert all(isinstance(mask, int) and 0 <= mask <= 0xFFFFFFFF for mask in masks), \
        "'epon_hal_set_oam_log_mask' valid cases: 'oam_log_mask' must be uint32"
    return masks, valid.get("expected_status", EPON_HAL_SUCCESS)


@pytest.fixture
def reset_recovery(request):
    """'reset_recovery' profile section merged over DEFAULT_RESET_RECOVERY."""
    section = selected_profile(request.config, COMPONENT).get("reset_recovery", {})
    assert isinstance(section, dict), "'reset_recovery' must be an object"
    timing = {**DEFAULT_RESET_RECOVERY, **section}
    for key in DEFAULT_RESET_RECOVERY:
        value = timing[key]
        assert isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0, \
            f"reset_recovery.{key} must be a non-negative number"
    return timing


# --------------------------------------------------------------------------- #
# Case 1: lifecycle
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="lifecycle")
@pytest.mark.parametrize("expected_version", _rows("init", "valid", [
    (1, "lifecycle", EPON_HAL_API_VERSION),
], requires=("get_version", *LIFECYCLE_APIS, *CORE_GETTERS)))
def test_01_epon_lifecycle(raft_env, capabilities, expected_version):
    """L2 case 1: version check, init + read, deinit + rejection, reinit + read."""
    with _hal_state(raft_env, capabilities, initialized=False):
        version = _hal(raft_env, "get_version")
        assert_equal(field(version["output"], "version"), expected_version, "epon_hal_get_version")
        _init(raft_env, capabilities["dpoe"])
        _read_core_getters(raft_env, "after init")
        _expect_ok(_hal(raft_env, "deinit"), "epon_hal_deinit")
        _expect(_hal(raft_env, "get_link_info"), EPON_HAL_ERROR_NOT_INITIALIZED,
                "epon_hal_get_link_info after deinit")
        _init(raft_env, capabilities["dpoe"])
        _read_core_getters(raft_env, "after reinit")


# --------------------------------------------------------------------------- #
# Cases 2-7: each getter rejects a deinitialized HAL and works after reinit
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="lifecycle")
@pytest.mark.parametrize("api", _rows(lambda api: api, "invalid", [
    (2, "link_stats", "get_link_stats"),
    (3, "transceiver_stats", "get_transceiver_stats"),
    (4, "llid_info", "get_llid_info"),
    (5, "manufacturer_info", "get_manufacturer_info"),
    (6, "link_info", "get_link_info"),
    (7, "interface_list", "get_interface_list"),
], requires=LIFECYCLE_APIS))
def test_02_epon_deinit_reinit(raft_env, capabilities, api):
    """L2 cases 2-7: getter returns NOT_INITIALIZED after deinit, then succeeds after reinit."""
    supported = api != "get_transceiver_stats" or capabilities["transceiver_stats"]
    expected = EPON_HAL_SUCCESS if supported else EPON_HAL_ERROR_NOT_SUPPORTED
    with _hal_state(raft_env, capabilities, initialized=False):
        _expect(_hal(raft_env, api), EPON_HAL_ERROR_NOT_INITIALIZED, f"epon_hal_{api} before init")
        _init(raft_env, capabilities["dpoe"])
        _expect(_hal(raft_env, api), expected, f"epon_hal_{api} after init")
        _expect_ok(_hal(raft_env, "deinit"), "epon_hal_deinit")
        _expect(_hal(raft_env, api), EPON_HAL_ERROR_NOT_INITIALIZED, f"epon_hal_{api} after deinit")
        _init(raft_env, capabilities["dpoe"])
        _expect(_hal(raft_env, api), expected, f"epon_hal_{api} after reinit")


# --------------------------------------------------------------------------- #
# Cases 8-11: invalid init is rejected, corrected init recovers
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="lifecycle")
@pytest.mark.parametrize("output_pointer, struct_size", _rows("init", "invalid", [
    (8, "null_config", "NULL", NATIVE),
    (9, "size_zero", "DEFAULT", ZERO),
    (10, "size_short", "DEFAULT", SHORT),
    (11, "size_long", "DEFAULT", LONG),
], requires=(*LIFECYCLE_APIS, *CORE_GETTERS)))
def test_03_epon_invalid_init_recovery(raft_env, capabilities, output_pointer, struct_size):
    """L2 cases 8-11: rejected init leaves the HAL uninitialized; a valid init then works."""
    with _hal_state(raft_env, capabilities, initialized=False):
        _expect(_hal(raft_env, "init",
                     _json(dpoe_enabled=int(capabilities["dpoe"]), struct_size=struct_size),
                     output_pointer=None if output_pointer == "DEFAULT" else output_pointer),
                EPON_HAL_ERROR_INVALID_PARAM, "epon_hal_init (invalid)")
        _expect(_hal(raft_env, "get_link_info"), EPON_HAL_ERROR_NOT_INITIALIZED,
                "epon_hal_get_link_info after rejected init")
        _init(raft_env, capabilities["dpoe"])
        _read_core_getters(raft_env, "after corrected init")


# --------------------------------------------------------------------------- #
# Cases 12-17: NULL getter rejection does not disturb the active lifecycle
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="robustness")
@pytest.mark.parametrize("api", _rows(lambda api: api, "invalid", [
    (12, "link_stats", "get_link_stats"),
    (13, "transceiver_stats", "get_transceiver_stats"),
    (14, "llid_info", "get_llid_info"),
    (15, "manufacturer_info", "get_manufacturer_info"),
    (16, "link_info", "get_link_info"),
    (17, "interface_list", "get_interface_list"),
], requires=(*LIFECYCLE_APIS, *CORE_GETTERS)))
def test_04_epon_invalid_getter_recovery(raft_env, capabilities, api):
    """L2 cases 12-17: NULL output pointer -> INVALID_PARAM; the HAL keeps working."""
    supported = api != "get_transceiver_stats" or capabilities["transceiver_stats"]
    expected = EPON_HAL_SUCCESS if supported else EPON_HAL_ERROR_NOT_SUPPORTED
    with _hal_state(raft_env, capabilities):
        _expect(_hal(raft_env, api, output_pointer="NULL"), EPON_HAL_ERROR_INVALID_PARAM,
                f"epon_hal_{api} with NULL")
        _expect(_hal(raft_env, api), expected, f"epon_hal_{api} after NULL rejection")
        _read_core_getters(raft_env, "after NULL rejection")


# --------------------------------------------------------------------------- #
# Case 18: clear statistics
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="statistics")
@pytest.mark.parametrize("_", _rows("clear_stats", "valid", [(18, "clear_stats", None)],
                                    requires=(*LIFECYCLE_APIS, "get_link_stats")))
def test_05_epon_clear_stats(raft_env, capabilities, clear_stats_tolerance, _):
    """L2 case 18: read, clear, read again; counters are within the profile tolerances."""
    with _hal_state(raft_env, capabilities):
        before = _expect_ok(_hal(raft_env, "get_link_stats"), "epon_hal_get_link_stats before clear")
        emit("BEFORE", {name: field(before["output"], name) for name in LINK_COUNTERS})
        _expect_ok(_hal(raft_env, "clear_stats"), "epon_hal_clear_stats")
        after = _expect_ok(_hal(raft_env, "get_link_stats"), "epon_hal_get_link_stats after clear")
        for name in LINK_COUNTERS:
            tolerance = clear_stats_tolerance[
                "packet_tolerance" if name.startswith("packets") else "byte_tolerance"]
            value = field(after["output"], name)
            assert 0 <= value <= tolerance, f"{name}={value} exceeds tolerance {tolerance}"


# --------------------------------------------------------------------------- #
# Case 19: OAM configuration
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="oam")
@pytest.mark.parametrize("_", _rows("set_oam_log_mask", "valid", [(19, "oam_masks", None)],
                                    requires=(*LIFECYCLE_APIS, "get_link_info")))
def test_06_epon_oam_configuration(raft_env, capabilities, oam_log_masks, oam_log_mask_baseline, _):
    """L2 case 19: apply every profile mask with interleaved getters, then restore the baseline."""
    masks, expected = oam_log_masks
    with _hal_state(raft_env, capabilities):
        try:
            for mask in masks:
                _expect(_hal(raft_env, "set_oam_log_mask", _json(oam_log_mask=mask)), expected,
                        f"epon_hal_set_oam_log_mask({mask})")
                _expect_ok(_hal(raft_env, "get_link_info"), f"epon_hal_get_link_info after mask {mask}")
        finally:
            _expect(_hal(raft_env, "set_oam_log_mask", _json(oam_log_mask=oam_log_mask_baseline)),
                    expected, "epon_hal_set_oam_log_mask restore baseline")


# --------------------------------------------------------------------------- #
# Case 20: DPoE mode transition
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="dpoe")
@pytest.mark.parametrize("_", _rows("dpoe_hal_get_cpe_mac_table", "valid",
                                    [(20, "dpoe_toggle", None)],
                                    requires=(*LIFECYCLE_APIS, *CORE_GETTERS)))
def test_07_epon_dpoe_mode_transition(raft_env, capabilities, _):
    """L2 case 20: disabled -> enabled -> disabled DPoE lifecycles with CPE table checks."""
    enabled_expected = EPON_HAL_SUCCESS if capabilities["dpoe"] else EPON_HAL_ERROR_NOT_SUPPORTED
    with _hal_state(raft_env, capabilities, initialized=False):
        for dpoe, expected in ((False, EPON_HAL_ERROR_NOT_SUPPORTED),
                               (True, enabled_expected),
                               (False, EPON_HAL_ERROR_NOT_SUPPORTED)):
            _init(raft_env, dpoe)
            _read_core_getters(raft_env, f"dpoe={int(dpoe)}")
            _expect(_hal(raft_env, "dpoe_hal_get_cpe_mac_table"), expected,
                    f"dpoe_hal_get_cpe_mac_table dpoe={int(dpoe)}")
            _expect_ok(_hal(raft_env, "deinit"), f"epon_hal_deinit dpoe={int(dpoe)}")


# --------------------------------------------------------------------------- #
# Case 21: registration readout
# --------------------------------------------------------------------------- #
@pytest.mark.feature(name="registration")
@pytest.mark.parametrize("_", _rows("get_olt_info", "valid", [(21, "olt_readout", None)],
                                    requires=(*LIFECYCLE_APIS, *CORE_GETTERS)))
def test_08_epon_registration_readout(raft_env, capabilities, _):
    """L2 case 21: fresh init, then OLT information and core getter readout."""
    olt_expected = EPON_HAL_SUCCESS if capabilities["olt_info"] else EPON_HAL_ERROR_NOT_SUPPORTED
    with _hal_state(raft_env, capabilities):
        _expect(_hal(raft_env, "get_olt_info"), olt_expected, "epon_hal_get_olt_info")
        _read_core_getters(raft_env, "registration readout")


# --------------------------------------------------------------------------- #
# Case 22: ONU reset recovery
# --------------------------------------------------------------------------- #
def _wait_for_link_info(raft_env, timing):
    deadline = time.monotonic() + timing["timeout_seconds"]
    while True:
        status = _status(_hal(raft_env, "get_link_info"))
        if status == EPON_HAL_SUCCESS:
            return
        if time.monotonic() >= deadline:
            pytest.fail(f"epon_hal_get_link_info did not recover after reset_onu "
                        f"within {timing['timeout_seconds']}s (last status {status})")
        time.sleep(timing["poll_interval_seconds"])


@pytest.mark.feature(name="reset")
@pytest.mark.parametrize("_", _rows("reset_onu", "valid", [(22, "onu_reset", None)],
                                    requires=(*LIFECYCLE_APIS, *CORE_GETTERS, "get_olt_info")))
def test_09_epon_onu_reset_recovery(raft_env, capabilities, reset_recovery, _):
    """L2 case 22: readout, one ONU reset, recovered readout within the profile window."""
    olt_expected = EPON_HAL_SUCCESS if capabilities["olt_info"] else EPON_HAL_ERROR_NOT_SUPPORTED
    with _hal_state(raft_env, capabilities):
        _read_core_getters(raft_env, "before reset_onu")
        _expect_ok(_hal(raft_env, "reset_onu"), "epon_hal_reset_onu")
        time.sleep(reset_recovery["settle_seconds"])
        _wait_for_link_info(raft_env, reset_recovery)
        _read_core_getters(raft_env, "after reset_onu")
        _expect(_hal(raft_env, "get_olt_info"), olt_expected, "epon_hal_get_olt_info after reset_onu")
