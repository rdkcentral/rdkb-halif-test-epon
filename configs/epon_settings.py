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

"""EPON HAL component registration.

Uses the DUT packaging defaults from ``make_component``:
``/usr/bin/epon_cli``, ``/usr/bin/epon_vl``, ``/tmp/epon_vl-run.sock`` and
``configs/epon_hal.json``.  ``epon_hal_get_version`` is the readiness probe
because it is the only EPON HAL API that works before ``epon_hal_init``.
"""
from framework.core.configuration import make_component


def create_component(controller_root):
    return make_component(
        "epon", controller_root,
        selector="--epon-api", magic=0x45505631,
        readiness_api="epon_hal_get_version",
    )
