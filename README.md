# RDK-B EPON HAL VTS component tests

EPON HAL dispatcher, command-line client, host-side pytest suites, and component
configuration for the RDK-B VTS test controller.

This is a component source repository, **not a standalone runnable controller**.
It does not bundle the shared VTS framework, pytest bootstrap, runner, reporting,
Python RAFT, credentials, or a private rack configuration.

## Source layout

- `cli/`: EPON command-line client and generic client interface.
- `dispatcher/include/`, `dispatcher/src/`: HAL adapters, server, and transport.
- `configure.ac`, `Makefile.am`: authored Autotools build inputs.
- `configs/epon_settings.py`: shared-controller component registration.
- `configs/epon_hal.json`: host-side case profile; review capabilities and
  expected values for the approved lab.
- `tests/L1/test_epon_l1.py`: API-level cases.
- `tests/L2/test_epon_l2.py`: multi-call lifecycle and recovery scenarios.

The native sources and host files were assembled from the local
`TEST_CONTROLLER` EPON component without changing their behavior. The existing
upstream repository history and governance files are retained; the local
component's differently encoded LICENSE was intentionally not copied.

## Native build and installation

Use Autoconf 2.69 or later, Automake, a C11 compiler, archiver, and an appropriate
BSP toolchain. The target BSP must provide `epon_hal.h` and a compatible EPON HAL
library. Configure checks required exports, including
`dpoe_hal_get_cpe_mac_table`; a disabled profile capability does not remove that
link-time requirement.

For a separately provisioned, compatible toolchain and BSP, the build sequence
is as follows (replace the example absolute BSP paths):

```sh
autoreconf -fi
./configure EPON_HAL_INCLUDE_DIR=/absolute/path/to/bsp/include \
    EPON_HAL_LIB=/absolute/path/to/bsp/lib/libepon_hal.so
make
```

For cross compilation, supply the BSP's compiler, sysroot, `--host`, and target
`NM`/`NM_TOOL` as required. Other configure inputs include
`EPON_HAL_DEFINITIONS`, `EPON_HAL_EXTRA_LIBRARIES`, and `COMMON_LIB`
(semicolon-separated lists). A full target build has not been established by
source assembly or syntax-only checks.

| Contract | Value |
| --- | --- |
| Native build outputs | `vl_cli`, `epon_vl` |
| Installed DUT executables | `/usr/bin/epon_cli`, `/usr/bin/epon_vl` |
| Default socket | `/tmp/epon_vl-run.sock` |
| API selector | `--epon-api` |
| Protocol magic | `0x45505631` |
| Readiness API | `epon_hal_get_version` |
| Default host profile | `configs/epon_hal.json` |

`make install DESTDIR=...` stages the client as `epon_cli` and the server as
`epon_vl`; it does not supply BSP HAL libraries. Do not rename the intermediate
`vl_cli` output mechanically. No deployment or DUT execution is part of the
source preparation procedure.

`EXTRA_DIST` currently includes LICENSE only, in addition to Automake's normal
source distribution inputs. Git tracks the host tests and profiles separately.
Do not assume `make dist` provides a complete host-controller suite.

## Assemble into a shared controller workspace

Use the integration instructions in
[rdkb-vts-raft-test-controller](https://github.com/rdkcentral/rdkb-vts-raft-test-controller).
Its source-storage layout must first be assembled into a **separate workspace**:

1. Place the shared runner, dependency setup, requirements, and `pytest.ini` at
   the workspace root.
2. Place the controller package initializer, `core/`, `dut/`, `misc/`, `raft/`,
   and `reports/` (including its template) under `framework/`.
3. Place the controller's shared `conftest.py` at `tests/conftest.py`.
4. Copy this repository's two `configs/` files into workspace `configs/`.
5. Copy these L1/L2 modules into workspace `tests/L1/epon/` and
   `tests/L2/epon/` respectively. The repository's flat per-level layout is
   also compatible with marker-driven selection.
6. Provision a reviewed Python RAFT revision under `third_party/python_raft/`
   and install the controller/RAFT dependencies.
7. Keep approved rack/device configuration outside version control. Compatible
   CLI/server binaries and HAL libraries must be provisioned separately.

The VTS controller's `framework` package is not Python RAFT's package of the
same name. Do not substitute one for the other. The controller derives its
default root from `framework/core/configuration.py` using `parents[2]`.
A standalone component checkout intentionally has no runner or shared bootstrap.

From a correctly assembled workspace, safe collection can be requested without
a rack file or hardware access:

```sh
python run_tests.py --component epon --level L1 L2 -- --collect-only -q
```

Collection imports trusted settings/tests but does not execute test bodies.
It is not a passing hardware test. Do not run pytest execution directly from
this checkout expecting shared safety policy to be present.

## Safety and known release limitations

**Do not execute these suites on hardware until their safety and recovery
requirements have been reviewed and separately approved.**

- Existing getter cases use lifecycle helpers that deinitialize/reinitialize
  EPON. Some lack `dut_write` markers. L1 selection without write approval is
  therefore not a guarantee of read-only operation.
- Shared bootstrap gates marked writes and all L2 execution with
  `--allow-dut-state-changes`; that flag is not sufficient destructive approval
  for factory reset. Dedicated reset approval, recovery and reprovisioning
  arrangements are required, including cases using reset as a precondition.
- Init/reset operations need reviewed end-to-end timeout budgets.
- Target BSP headers, libraries and required exports, including DPoE, still
  require compatibility verification.
- Registration/recovery assertions require review before claiming full hardware
  coverage. Successful API return status alone does not establish registration.
- Optional service stopping is a separate controller opt-in. Do not enable it
  during source review or offline validation.
- Source assembly preserves current tests rather than redesigning these cases.

Never commit real credentials, private rack files, logs, virtual environments,
caches, native binaries, or generated build products. Ignore rules reduce
accidental inclusion but are not secret detection; review all proposed files.

## Yocto integration and publication

The companion layer recipe is `meta-rdkb-vts/recipes-vts/vts-epon.bb` in the
parent integration workspace. It fetches Git sources and selectively stages
only root `cli/`, `dispatcher/`, `configure.ac`, `Makefile.am`, and `LICENSE`.
Tests and profiles remain host-side; do not add unstaged host files to native
distribution requirements without coordinating recipe staging.

Verified upstream state: remote `develop`, `main`, and
`feature/vts_pytest_hal_1.0.0` all point to scaffold-only commit
`99c8d52bb90991ac06c6110fc78a47050fca355d` (governance files only). The EPON
`feature/vts_pytest_hal_1.3.4` branch used by sibling components does not
exist. The scaffold commit is **not** a buildable recipe revision.

The recipe tracks `feature/vts_pytest_hal_1.0.0` with `SRCREV = "${AUTOREV}"`,
like the sibling `vts-*` recipes, so the layer parses today. Until the native
sources in this repository are committed and pushed to that branch, the recipe
fails at `do_unpack` in `vts_stage_component` with a clear "Required upstream
directory is missing" error. Review the changes, resolve applicable
attribution, and commit/publish through the upstream contribution process
yourself; afterwards, pin `SRCREV` to that exact commit for reproducible
release builds and recheck the LICENSE MD5.

## License and contributions

Preserve [LICENSE](LICENSE), [COPYING](COPYING), [NOTICE](NOTICE), and
[CONTRIBUTING.md](CONTRIBUTING.md), including the upstream CLA requirements.
The retained upstream Apache-2.0 LICENSE has MD5
`175792518e4ac015ab6696d16c4f607e`.
The upstream NOTICE still contains attribution placeholders; the repository
owner must resolve applicable notices before publication or redistribution.
