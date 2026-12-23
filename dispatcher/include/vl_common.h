/*
 * If not stated otherwise in this file or this component's LICENSE file the
 * following copyright and licenses apply:
 *
 * Copyright 2026 RDK Management
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
*/
#ifndef EPON_VL_COMMON_H
#define EPON_VL_COMMON_H

#include <stdint.h>

#define EPON_VL_MAGIC UINT32_C(0x45505631) /* "EPV1": EPON VL, protocol version 1 */
#define EPON_VL_MAX_PAYLOAD 8192U
/* Default transport deadline; vl_cli --timeout=SECONDS (1..300) overrides it per call. */
#define EPON_VL_TIMEOUT_MS 10000
/* Used when EPON_VL_SOCKET_PATH is unset/empty and --socket is omitted. */
#define EPON_VL_DEFAULT_SOCKET_PATH "/tmp/epon_vl-run.sock"
#define EPON_VL_MSG_ACK 2U
#define EPON_VL_MSG_REQUEST 3U
#define EPON_VL_MSG_RESPONSE 4U
#define EPON_VL_REQ_HAL 1U
#define EPON_VL_REQ_HAL_JSON 2U

typedef enum {
    EPON_VL_OK = 0,
    EPON_VL_INVALID_REQUEST = 1,
    EPON_VL_HAL_ERROR = 2
} epon_vl_status_t;

/*
 * Wire header: three network-byte-order uint32_t words: magic, type, size.
 * ACK: the same header with type=ACK and size=0.
 * Request payload: HAL request byte (1), followed by a NUL-terminated
 * command string: "--epon-api=NAME [--FIELD=VALUE ...]" or "--list-apis".
 * HAL calls have no API-specific shortcuts. Value-bearing options also
 * accept "--key value". Tokens must not contain whitespace; socket selection
 * is CLI-local and never part of the payload.
 * JSON request payload: request byte (2), an envelope line holding the API
 * name plus optional test selectors ("NAME [--output-pointer=NULL]"), a
 * newline, and a NUL-terminated JSON object. JSON whitespace is preserved.
 * Supported JSON schemas (listed fields may be omitted unless marked required):
 *   epon_hal_init                  {"dpoe_enabled": 0|1 (required),
 *                                   "struct_size": "native"|"zero"|"short"|"long",
 *                                   "callbacks": "valid"|"null"}
 *   epon_hal_get_link_stats        {"struct_size": "native"|"zero"|"short"|"long"}
 *   epon_hal_get_transceiver_stats {"struct_size": ...}
 *   epon_hal_get_manufacturer_info {"struct_size": ...}
 *   epon_hal_get_olt_info          {"struct_size": ...}
 *   epon_hal_set_oam_log_mask      {"oam_log_mask": integer 0..4294967295 (required)}
 * Test selectors choose how the server builds its own local HAL objects:
 *   --output-pointer=NULL passes a NULL object pointer to the HAL;
 *   struct_size zero/short/long sets struct_size to 0, sizeof-1, sizeof+1;
 *   callbacks=null leaves every epon_hal_config_t callback NULL.
 * Strings carry no escapes or control characters. No pointer or struct ever
 * crosses the wire; the HAL state lives in the long-running epon_vl server.
 * Inline document, not a path.
 * API selection, argument validation, and HAL calls belong to the server.
 * Response payload: status byte, followed by NUL-terminated result text
 * whose first line is "status: <epon_hal_return_t>".
 * Exchange: request header, ACK, request payload, response header, ACK,
 * response payload. One request per connection. No pointers/structs on wire.
 */
#endif
