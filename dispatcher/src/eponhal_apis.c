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
#define _POSIX_C_SOURCE 200809L
#include "eponhal_apis.h"
#include "epon_hal.h"
#include <errno.h>
#include <inttypes.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Typed HAL objects stay here; only text crosses IPC. */
static epon_vl_status_t invalid_request(char *response, size_t capacity,
                                        const char *message)
{
    snprintf(response, capacity, "status: -1\nerror: %s\n", message);
    return EPON_VL_INVALID_REQUEST;
}

/* Command adapters own every output object; only bounded text crosses IPC. */
/* Outside epon_hal_return_t so argument rejection never masquerades as a HAL code. */
#define BAD_ARGS (-1000)
#define ARG_COUNT 16
/* A NULL value is a JSON null: adapters treat it as an omitted selector. */
struct api_args { const char *key[ARG_COUNT]; char *value[ARG_COUNT]; size_t count; };

static int has_key(const struct api_args *a, const char *key)
{
    size_t i;
    for (i = 0; i < a->count; ++i)
        if (!strcmp(a->key[i], key)) return 1;
    return 0;
}

static char *arg(const struct api_args *a, const char *key)
{
    size_t i;
    for (i = 0; i < a->count; ++i)
        if (!strcmp(a->key[i], key)) return a->value[i];
    return NULL;
}

/* long long keeps uint32_t maxima (4294967295) representable on 32-bit targets. */
static int number(const struct api_args *a, const char *key, long long min,
                  long long max, long long *out)
{
    const char *p = arg(a, key), *digit = p;
    char *end;
    long long value;
    if (!p || !*p) return 0;
    if (*digit == '-' && min < 0) ++digit;
    if (!*digit) return 0;
    for (; *digit; ++digit) if (*digit < '0' || *digit > '9') return 0;
    errno = 0;
    value = strtoll(p, &end, 10);
    if (errno || *end || value < min || value > max) return 0;
    *out = value;
    return 1;
}
#define NUM(key, min, max, var) long long var; if (!number(a, key, min, max, &var)) return BAD_ARGS

/* Incremental formatter rejects overflow rather than returning truncated data. */
static int append_text(char *out, size_t cap, size_t *used, const char *format, ...)
{
    int n;
    va_list ap;
    if (*used >= cap) return 0;
    va_start(ap, format);
    n = vsnprintf(out + *used, cap - *used, format, ap);
    va_end(ap);
    if (n < 0 || (size_t)n >= cap - *used) return 0;
    *used += (size_t)n;
    return 1;
}

/*
 * Optional --output-pointer test token. It selects a real local pointer:
 *   BUFFER (default) valid output object, NULL pointer to the HAL otherwise.
 * No address ever crosses IPC.
 */
enum pointer_mode { MODE_BUFFER, MODE_NULL, MODE_BAD };

static enum pointer_mode pointer_mode(const struct api_args *a)
{
    const char *mode = arg(a, "output-pointer");
    if (mode == NULL || !strcmp(mode, "BUFFER") || !strcmp(mode, "DEFAULT"))
        return MODE_BUFFER;
    if (!strcmp(mode, "NULL")) return MODE_NULL;
    return MODE_BAD;
}

/*
 * Optional struct_size test token for structures that carry a struct_size
 * member: native (default) = sizeof, zero = 0, short = sizeof-1, long = sizeof+1.
 * Returns 0 for an unknown token.
 */
static int struct_size(const struct api_args *a, size_t native, uint32_t *size)
{
    const char *mode = arg(a, "struct_size");
    if (mode == NULL || !strcmp(mode, "native") || !strcmp(mode, "NATIVE"))
        *size = (uint32_t)native;
    else if (!strcmp(mode, "zero"))
        *size = 0;
    else if (!strcmp(mode, "short"))
        *size = (uint32_t)native - 1;
    else if (!strcmp(mode, "long"))
        *size = (uint32_t)native + 1;
    else
        return 0;
    return 1;
}

static void format_mac(char *buffer, size_t cap, const uint8_t *mac)
{
    snprintf(buffer, cap, "%02x:%02x:%02x:%02x:%02x:%02x",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
}

/* Registered with epon_hal_init when callbacks=valid; they only log. */
static void on_onu_status(epon_onu_status_t status)
{
    fprintf(stderr, "epon status callback: %d\n", (int)status);
}

static void on_alarm(const epon_alarm_info_t *alarm)
{
    if (alarm)
        fprintf(stderr, "epon alarm callback: llid %u active %d\n",
                (unsigned int)alarm->llid, alarm->is_active ? 1 : 0);
    else
        fprintf(stderr, "epon alarm callback: NULL\n");
}

static void on_interface_status(epon_onu_interface_info_t info)
{
    fprintf(stderr, "epon interface callback: %.*s status %d\n",
            (int)sizeof(info.name), info.name, (int)info.status);
}

/* COMMAND get_version| */
static int call_get_version(const struct api_args *a, char *out, size_t cap)
{
    (void)a;
    snprintf(out, cap, "version: %" PRIu32 "\n", epon_hal_get_version());
    return EPON_HAL_SUCCESS;
}

/* COMMAND init|dpoe_enabled ?struct_size ?callbacks ?output-pointer */
static int call_init(const struct api_args *a, char *out, size_t cap)
{
    (void)out; (void)cap;
    epon_hal_config_t config;
    const epon_hal_config_t *config_ptr = &config;
    const char *callbacks = arg(a, "callbacks");
    NUM("dpoe_enabled", 0, 1, dpoe_enabled);
    memset(&config, 0, sizeof(config));
    if (!struct_size(a, sizeof(config), &config.struct_size)) return BAD_ARGS;
    config.dpoe_supported = dpoe_enabled != 0;
    if (callbacks == NULL || !strcmp(callbacks, "valid")) {
        config.status_callback = on_onu_status;
        config.alarm_callback = on_alarm;
        config.interface_status_callback = on_interface_status;
    } else if (strcmp(callbacks, "null") != 0) {
        return BAD_ARGS;
    }
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: config_ptr = NULL; break;
    default: return BAD_ARGS;
    }
    return epon_hal_init(config_ptr);
}

/* COMMAND deinit| */
static int call_deinit(const struct api_args *a, char *out, size_t cap)
{
    (void)a; (void)out; (void)cap;
    return epon_hal_deinit();
}

/* COMMAND get_link_stats|?struct_size ?output-pointer */
static int call_get_link_stats(const struct api_args *a, char *out, size_t cap)
{
    epon_hal_link_stats_t stats;
    epon_hal_link_stats_t *output = &stats;
    size_t used = 0;
    int rc;
    memset(&stats, 0, sizeof(stats));
    if (!struct_size(a, sizeof(stats), &stats.struct_size)) return BAD_ARGS;
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: output = NULL; break;
    default: return BAD_ARGS;
    }
    rc = epon_hal_get_link_stats(output);
    if (rc == EPON_HAL_SUCCESS && output != NULL) {
        append_text(out, cap, &used,
                    "packets_sent: %" PRIu64 "\npackets_received: %" PRIu64 "\n"
                    "bytes_sent: %" PRIu64 "\nbytes_received: %" PRIu64 "\n"
                    "errors_sent: %" PRIu64 "\nerrors_received: %" PRIu64 "\n"
                    "discard_packets_sent: %" PRIu64 "\ndiscard_packets_received: %" PRIu64 "\n"
                    "max_bit_rate: %" PRIu32 "\n"
                    "fec_corrected: %" PRIu64 "\nfec_uncorrectable: %" PRIu64 "\n"
                    "broadcast_packets_sent: %" PRIu64 "\nbroadcast_packets_received: %" PRIu64 "\n"
                    "multicast_packets_sent: %" PRIu64 "\nmulticast_packets_received: %" PRIu64 "\n"
                    "ranging_resyncs: %" PRIu64 "\nmac_resets: %" PRIu64 "\n",
                    stats.packets_sent, stats.packets_received,
                    stats.bytes_sent, stats.bytes_received,
                    stats.errors_sent, stats.errors_received,
                    stats.discard_packets_sent, stats.discard_packets_received,
                    stats.max_bit_rate,
                    stats.fec_corrected, stats.fec_uncorrectable,
                    stats.broadcast_packets_sent, stats.broadcast_packets_received,
                    stats.multicast_packets_sent, stats.multicast_packets_received,
                    stats.ranging_resyncs, stats.mac_resets);
    }
    return rc;
}

/* COMMAND get_transceiver_stats|?struct_size ?output-pointer */
static int call_get_transceiver_stats(const struct api_args *a, char *out, size_t cap)
{
    epon_hal_transceiver_stats_t stats;
    epon_hal_transceiver_stats_t *output = &stats;
    size_t used = 0;
    int rc;
    memset(&stats, 0, sizeof(stats));
    if (!struct_size(a, sizeof(stats), &stats.struct_size)) return BAD_ARGS;
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: output = NULL; break;
    default: return BAD_ARGS;
    }
    rc = epon_hal_get_transceiver_stats(output);
    if (rc == EPON_HAL_SUCCESS && output != NULL) {
        append_text(out, cap, &used,
                    "transmit_optical_level: %.3f\noptical_signal_level: %.3f\n"
                    "lower_optical_threshold: %.3f\nupper_optical_threshold: %.3f\n"
                    "lower_transmit_power_threshold: %.3f\nupper_transmit_power_threshold: %.3f\n"
                    "bias_current: %.3f\ntemperature: %.3f\nsupply_voltage: %.3f\n",
                    (double)stats.transmit_optical_level, (double)stats.optical_signal_level,
                    (double)stats.lower_optical_threshold, (double)stats.upper_optical_threshold,
                    (double)stats.lower_transmit_power_threshold,
                    (double)stats.upper_transmit_power_threshold,
                    (double)stats.bias_current, (double)stats.temperature,
                    (double)stats.supply_voltage);
    }
    return rc;
}

/* COMMAND get_llid_info|?output-pointer */
static int call_get_llid_info(const struct api_args *a, char *out, size_t cap)
{
    epon_llid_list_t list;
    epon_llid_list_t *output = &list;
    size_t used = 0;
    int rc;
    memset(&list, 0, sizeof(list));
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: output = NULL; break;
    default: return BAD_ARGS;
    }
    rc = epon_hal_get_llid_info(output);
    if (rc == EPON_HAL_SUCCESS && output != NULL) {
        uint32_t i;
        append_text(out, cap, &used, "max_llid_count: %" PRIu32 "\nllid_count: %" PRIu32 "\n",
                    list.max_llid_count, list.llid_count);
        for (i = 0; list.llid_list != NULL && i < list.llid_count; ++i) {
            char mac[18];
            format_mac(mac, sizeof(mac), list.llid_list[i].local_mac_address);
            if (!append_text(out, cap, &used,
                             "llid[%" PRIu32 "]: value=%u mode=%d state=%d forwarding_state=%d "
                             "encryption_enabled=%d local_mac_address=%s\n", i,
                             (unsigned int)list.llid_list[i].llid_value,
                             (int)list.llid_list[i].mode, (int)list.llid_list[i].state,
                             (int)list.llid_list[i].forwarding_state,
                             list.llid_list[i].encryption_enabled ? 1 : 0, mac))
                break;
        }
    }
    /* The HAL allocates llid_list on success; the caller releases it. */
    if (output != NULL && list.llid_list != NULL)
        free(list.llid_list);
    return rc;
}

/* COMMAND get_manufacturer_info|?struct_size ?output-pointer */
static int call_get_manufacturer_info(const struct api_args *a, char *out, size_t cap)
{
    epon_onu_manufacturer_info_t info;
    epon_onu_manufacturer_info_t *output = &info;
    size_t used = 0;
    int rc;
    memset(&info, 0, sizeof(info));
    if (!struct_size(a, sizeof(info), &info.struct_size)) return BAD_ARGS;
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: output = NULL; break;
    default: return BAD_ARGS;
    }
    rc = epon_hal_get_manufacturer_info(output);
    if (rc == EPON_HAL_SUCCESS && output != NULL) {
        append_text(out, cap, &used,
                    "manufacturer: %.*s\nmodel_number: %.*s\nhardware_version: %.*s\n"
                    "software_version: %.*s\nserial_number: %.*s\n"
                    "vendor_oui: %02x%02x%02x\n",
                    (int)sizeof(info.manufacturer), info.manufacturer,
                    (int)sizeof(info.model_number), info.model_number,
                    (int)sizeof(info.hardware_version), info.hardware_version,
                    (int)sizeof(info.software_version), info.software_version,
                    (int)sizeof(info.serial_number), info.serial_number,
                    info.vendor_oui[0], info.vendor_oui[1], info.vendor_oui[2]);
    }
    return rc;
}

/* COMMAND clear_stats| */
static int call_clear_stats(const struct api_args *a, char *out, size_t cap)
{
    (void)a; (void)out; (void)cap;
    return epon_hal_clear_stats();
}

/* COMMAND reset_onu| */
static int call_reset_onu(const struct api_args *a, char *out, size_t cap)
{
    (void)a; (void)out; (void)cap;
    return epon_hal_reset_onu();
}

/* COMMAND factory_reset| */
static int call_factory_reset(const struct api_args *a, char *out, size_t cap)
{
    (void)a; (void)out; (void)cap;
    return epon_hal_factory_reset();
}

/* COMMAND get_link_info|?output-pointer */
static int call_get_link_info(const struct api_args *a, char *out, size_t cap)
{
    epon_hal_link_info_t info;
    epon_hal_link_info_t *output = &info;
    int rc;
    memset(&info, 0, sizeof(info));
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: output = NULL; break;
    default: return BAD_ARGS;
    }
    rc = epon_hal_get_link_info(output);
    if (rc == EPON_HAL_SUCCESS && output != NULL)
        snprintf(out, cap, "mode: %.*s\nencryption: %d\n",
                 (int)sizeof(info.mode), info.mode, (int)info.encryption);
    return rc;
}

/* COMMAND get_interface_list|?output-pointer */
static int call_get_interface_list(const struct api_args *a, char *out, size_t cap)
{
    epon_interface_list_t list;
    epon_interface_list_t *output = &list;
    size_t used = 0;
    int rc;
    memset(&list, 0, sizeof(list));
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: output = NULL; break;
    default: return BAD_ARGS;
    }
    rc = epon_hal_get_interface_list(output);
    if (rc == EPON_HAL_SUCCESS && output != NULL) {
        uint32_t i;
        append_text(out, cap, &used, "interface_count: %" PRIu32 "\n", list.interface_count);
        for (i = 0; i < list.interface_count && i < EPON_HAL_MAX_INTERFACES; ++i)
            if (!append_text(out, cap, &used, "interface[%" PRIu32 "]: name=%.*s status=%d\n", i,
                             (int)sizeof(list.interface[i].name), list.interface[i].name,
                             (int)list.interface[i].status))
                break;
    }
    return rc;
}

/* COMMAND get_olt_info|?struct_size ?output-pointer */
static int call_get_olt_info(const struct api_args *a, char *out, size_t cap)
{
    epon_olt_info_t info;
    epon_olt_info_t *output = &info;
    int rc;
    memset(&info, 0, sizeof(info));
    if (!struct_size(a, sizeof(info), &info.struct_size)) return BAD_ARGS;
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: output = NULL; break;
    default: return BAD_ARGS;
    }
    rc = epon_hal_get_olt_info(output);
    if (rc == EPON_HAL_SUCCESS && output != NULL) {
        char mac[18];
        format_mac(mac, sizeof(mac), info.mac_address);
        snprintf(out, cap, "mac_address: %s\nvendor_oui: %02x%02x%02x\n", mac,
                 info.vendor_oui[0], info.vendor_oui[1], info.vendor_oui[2]);
    }
    return rc;
}

/* COMMAND set_oam_log_mask|oam_log_mask */
static int call_set_oam_log_mask(const struct api_args *a, char *out, size_t cap)
{
    (void)out; (void)cap;
    NUM("oam_log_mask", 0, 4294967295LL, mask);
    return epon_hal_set_oam_log_mask((uint32_t)mask);
}

/* COMMAND dpoe_hal_get_cpe_mac_table|?output-pointer */
static int call_get_cpe_mac_table(const struct api_args *a, char *out, size_t cap)
{
    dpoe_cpe_mac_table_t table;
    dpoe_cpe_mac_table_t *output = &table;
    size_t used = 0;
    int rc;
    memset(&table, 0, sizeof(table));
    switch (pointer_mode(a)) {
    case MODE_BUFFER: break;
    case MODE_NULL: output = NULL; break;
    default: return BAD_ARGS;
    }
    rc = dpoe_hal_get_cpe_mac_table(output);
    if (rc == EPON_HAL_SUCCESS && output != NULL) {
        uint64_t total = (uint64_t)table.static_cpe_count + table.dynamic_cpe_count, i;
        append_text(out, cap, &used,
                    "max_cpe: %" PRIu32 "\nstatic_cpe_count: %" PRIu32 "\ndynamic_cpe_count: %" PRIu32 "\n",
                    table.max_cpe, table.static_cpe_count, table.dynamic_cpe_count);
        for (i = 0; table.cpe_list != NULL && i < total; ++i) {
            char mac[18];
            format_mac(mac, sizeof(mac), table.cpe_list[i].mac_address);
            if (!append_text(out, cap, &used,
                             "cpe[%" PRIu64 "]: mac_address=%s type=%d age_time=%" PRIu32 "\n", i,
                             mac, (int)table.cpe_list[i].type, table.cpe_list[i].age_time))
                break;
        }
    }
    /* The HAL allocates cpe_list on success; the caller releases it. */
    if (output != NULL && table.cpe_list != NULL)
        free(table.cpe_list);
    return rc;
}

/* Register adapters with required keys and ?optional keys. */
struct api_entry {
    const char *name;
    const char *options;
    int (*call)(const struct api_args *, char *, size_t);
};
static const struct api_entry api_entries[] = {
    {"epon_hal_get_version", "", call_get_version},
    {"epon_hal_init", "dpoe_enabled ?struct_size ?callbacks ?output-pointer", call_init},
    {"epon_hal_deinit", "", call_deinit},
    {"epon_hal_get_link_stats", "?struct_size ?output-pointer", call_get_link_stats},
    {"epon_hal_get_transceiver_stats", "?struct_size ?output-pointer", call_get_transceiver_stats},
    {"epon_hal_get_llid_info", "?output-pointer", call_get_llid_info},
    {"epon_hal_get_manufacturer_info", "?struct_size ?output-pointer", call_get_manufacturer_info},
    {"epon_hal_clear_stats", "", call_clear_stats},
    {"epon_hal_reset_onu", "", call_reset_onu},
    {"epon_hal_factory_reset", "", call_factory_reset},
    {"epon_hal_get_link_info", "?output-pointer", call_get_link_info},
    {"epon_hal_get_interface_list", "?output-pointer", call_get_interface_list},
    {"epon_hal_get_olt_info", "?struct_size ?output-pointer", call_get_olt_info},
    {"epon_hal_set_oam_log_mask", "oam_log_mask", call_set_oam_log_mask},
    {"dpoe_hal_get_cpe_mac_table", "?output-pointer", call_get_cpe_mac_table},
};

static const struct api_entry *find_entry(const char *name)
{
    size_t i;
    for (i = 0; i < sizeof(api_entries) / sizeof(api_entries[0]); ++i)
        if (!strcmp(name, api_entries[i].name)) return &api_entries[i];
    return NULL;
}

/* Validate required and optional fields independently of their argv order. */
static int valid_options(const struct api_entry *entry, const struct api_args *a)
{
    const char *cursor = entry->options;
    size_t matched = 0;
    while (*cursor) {
        const char *key;
        size_t length, i;
        int optional = *cursor == '?';
        int found = 0;
        if (optional) ++cursor;
        key = cursor;
        while (*cursor && *cursor != ' ') ++cursor;
        length = (size_t)(cursor - key);
        for (i = 0; i < a->count; ++i) {
            if (strlen(a->key[i]) == length && !strncmp(a->key[i], key, length)) {
                found = 1; ++matched; break;
            }
        }
        if (!optional && !found) return 0;
        while (*cursor == ' ') ++cursor;
    }
    return matched == a->count;
}

static epon_vl_status_t format_api_result(int rc, const char *result,
                                          char *response, size_t cap)
{
    size_t used = 0;
    if (rc == BAD_ARGS) return invalid_request(response, cap, "invalid argument value");
    /* Non-zero HAL codes (-1, -2, -4, ...) are reported verbatim in "status:". */
    if (!append_text(response, cap, &used, "status: %d\n", rc) ||
        (rc == EPON_HAL_SUCCESS && !append_text(response, cap, &used, "%s", result)) ||
        (rc != EPON_HAL_SUCCESS && !append_text(response, cap, &used, "error: HAL operation failed\n"))) {
        snprintf(response, cap, "status: -1\nerror: response too large\n");
        return EPON_VL_HAL_ERROR;
    }
    return rc == EPON_HAL_SUCCESS ? EPON_VL_OK : EPON_VL_HAL_ERROR;
}

/* The frame owns this mutable command buffer for the duration of dispatch. */
epon_vl_status_t eponhal_dispatch_command(char *command, char *response, size_t cap)
{
    struct api_args args = {0};
    const char *name = NULL;
    char *save = NULL, *token;
    const struct api_entry *entry = NULL;
    size_t i, used = 0;
    int rc;
    char result[EPON_VL_MAX_PAYLOAD] = {0};
    if (!response || cap == 0) return EPON_VL_INVALID_REQUEST;
    if (!command) return invalid_request(response, cap, "missing command");
    token = strtok_r(command, " \t\r\n", &save);
    while (token) {
        char *key;
        char *value;
        char *equals;

        if (strcmp(token, "--list-apis") == 0) {
            if (name)
                return invalid_request(response, cap, "multiple commands");
            name = "list";
        } else {
            /* All HAL APIs use the same --epon-api selector. */
            if (strncmp(token, "--", 2) != 0 || !token[2])
                return invalid_request(response, cap,
                                       "expected --key=value or --key value");

            key = token + 2;
            equals = strchr(key, '=');
            if (equals) {
                *equals = 0;
                value = equals + 1;
            } else {
                value = strtok_r(NULL, " \t\r\n", &save);
            }

            if (!value || !*value || strncmp(value, "--", 2) == 0)
                return invalid_request(response, cap, "missing option value");

            if (strcmp(key, "epon-api") == 0) {
                if (name)
                    return invalid_request(response, cap, "multiple commands");
                name = value;
            } else {
                if (!*key || args.count == ARG_COUNT || has_key(&args, key))
                    return invalid_request(response, cap,
                                           "duplicate or excessive options");
                args.key[args.count] = key;
                args.value[args.count] = value;
                ++args.count;
            }
        }
        token = strtok_r(NULL, " \t\r\n", &save);
    }
    if (!name)
        return invalid_request(response, cap, "missing API selector");
    if (!strcmp(name, "list")) {
        if (args.count) return invalid_request(response, cap, "list takes no arguments");
        if (!append_text(response, cap, &used, "status: 0\n")) return EPON_VL_HAL_ERROR;
        for (i = 0; i < sizeof(api_entries) / sizeof(api_entries[0]); ++i)
            if (!append_text(response, cap, &used, "api: %s options: %s\n",
                             api_entries[i].name, api_entries[i].options)) {
                snprintf(response, cap, "status: -1\nerror: response too large\n");
                return EPON_VL_HAL_ERROR;
            }
        return EPON_VL_OK;
    }

    entry = find_entry(name);
    if (!entry) return invalid_request(response, cap, "unknown or disabled API; use --list-apis");
    if (!valid_options(entry, &args))
        return invalid_request(response, cap,
            "missing required or unknown API options; use --list-apis");
    rc = entry->call(&args, result, sizeof(result));
    return format_api_result(rc, result, response, cap);
}

/*
 * Deliberately narrow JSON schema: API-specific literal keys with integer,
 * string, or null (string fields only) values. No nested objects, booleans,
 * arrays, or unknown fields, and strings carry no escapes or control
 * characters. Any subset of an API's fields may appear (each at most once);
 * required fields are enforced afterwards by the shared options table.
 * Parse the entire document before invoking any HAL operation.
 */
struct json_field { const char *key; char type; /* 'i' integer, 's' string|null */ };

static char *json_space(char *cursor)
{
    return cursor + strspn(cursor, " \t\r\n");
}

static int parse_json(char *json, struct api_args *args,
                      const struct json_field *fields, size_t count)
{
    char *cursor = json_space(json);
    if (!count || *cursor != '{') return 0;
    cursor = json_space(cursor + 1);
    if (*cursor == '}') return *json_space(cursor + 1) == 0;
    for (;;) {
        char *key, *end, *value = NULL, *terminate = NULL;
        size_t k;
        int separator;
        if (*cursor != '"') return 0;
        key = ++cursor;
        end = strchr(cursor, '"');
        if (!end) return 0;
        *end = 0;
        cursor = json_space(end + 1);
        for (k = 0; k < count; ++k)
            if (!strcmp(key, fields[k].key)) break;
        if (k == count || has_key(args, fields[k].key) || args->count == ARG_COUNT) return 0;
        if (*cursor != ':') return 0;
        cursor = json_space(cursor + 1);
        if (fields[k].type == 's') {
            if (!strncmp(cursor, "null", 4)) {
                cursor += 4; /* value stays NULL: treated as an omitted selector */
            } else {
                char *p;
                if (*cursor != '"') return 0;
                value = ++cursor;
                end = strchr(cursor, '"');
                if (!end) return 0;
                for (p = value; p < end; ++p)
                    if (*p == '\\' || (unsigned char)*p < 0x20) return 0;
                *end = 0;
                cursor = end + 1;
            }
        } else {
            value = cursor;
            if (*cursor == '-') ++cursor;
            if (*cursor < '0' || *cursor > '9') return 0;
            /* JSON forbids leading zeroes; values such as 01 fail at delimiter. */
            if (*cursor == '0') ++cursor;
            else while (*cursor >= '0' && *cursor <= '9') ++cursor;
            terminate = cursor;
        }
        cursor = json_space(cursor);
        separator = *cursor;
        if (separator != ',' && separator != '}') return 0;
        if (terminate) {
            /* Normalize JSON negative zero before existing numeric validation. */
            if (value[0] == '-' && value[1] == '0' && terminate - value == 2) ++value;
            *terminate = 0;
        }
        args->key[args->count] = fields[k].key;
        args->value[args->count++] = value;
        ++cursor;
        if (separator == '}') break;
        cursor = json_space(cursor);
    }
    return *json_space(cursor) == 0;
}

struct json_api {
    const char *name;
    const struct json_field *fields;
    size_t count;
    const char *error;
};
static const struct json_field init_fields[] = {
    {"dpoe_enabled", 'i'}, {"struct_size", 's'}, {"callbacks", 's'}};
static const struct json_field sized_fields[] = {{"struct_size", 's'}};
static const struct json_field mask_fields[] = {{"oam_log_mask", 'i'}};
static const struct json_api json_apis[] = {
    {"epon_hal_init", init_fields, 3,
     "expected JSON integer field dpoe_enabled and optional string fields struct_size, callbacks"},
    {"epon_hal_get_link_stats", sized_fields, 1,
     "expected JSON string field struct_size"},
    {"epon_hal_get_transceiver_stats", sized_fields, 1,
     "expected JSON string field struct_size"},
    {"epon_hal_get_manufacturer_info", sized_fields, 1,
     "expected JSON string field struct_size"},
    {"epon_hal_get_olt_info", sized_fields, 1,
     "expected JSON string field struct_size"},
    {"epon_hal_set_oam_log_mask", mask_fields, 1,
     "expected JSON integer field oam_log_mask"},
};

/* PUBLIC_INTERFACE */
epon_vl_status_t eponhal_dispatch_json(char *request, char *response, size_t cap)
{
    struct api_args args = {0};
    char result[EPON_VL_MAX_PAYLOAD] = {0};
    char *json, *save = NULL, *name, *token;
    const struct api_entry *entry;
    size_t i;
    int rc;
    if (!response || cap == 0) return EPON_VL_INVALID_REQUEST;
    if (!request || !(json = strchr(request, '\n')))
        return invalid_request(response, cap, "missing JSON API envelope");
    *json++ = 0;
    /* Envelope line: API name, then optional --key=value test selectors
     * (currently --output-pointer) that the CLI keeps outside the JSON. */
    name = strtok_r(request, " \t\r", &save);
    if (!name)
        return invalid_request(response, cap, "missing JSON API name");
    while ((token = strtok_r(NULL, " \t\r", &save)) != NULL) {
        char *equals;
        if (strncmp(token, "--", 2) != 0 || !(equals = strchr(token + 2, '=')) ||
            equals == token + 2 || !equals[1])
            return invalid_request(response, cap, "expected --key=value envelope selectors");
        *equals = 0;
        if (args.count == ARG_COUNT || has_key(&args, token + 2))
            return invalid_request(response, cap, "duplicate or excessive options");
        args.key[args.count] = token + 2;
        args.value[args.count++] = equals + 1;
    }
    for (i = 0; i < sizeof(json_apis) / sizeof(json_apis[0]); ++i) {
        const struct json_api *api = &json_apis[i];
        if (strcmp(name, api->name)) continue;
        if (!parse_json(json, &args, api->fields, api->count))
            return invalid_request(response, cap, api->error);
        entry = find_entry(name);
        if (!entry || !valid_options(entry, &args))
            return invalid_request(response, cap,
                "missing required or unknown API options; use --list-apis");
        rc = entry->call(&args, result, sizeof(result));
        return format_api_result(rc, result, response, cap);
    }
    return invalid_request(response, cap,
        "JSON is supported only for init, get_link_stats, get_transceiver_stats, "
        "get_manufacturer_info, get_olt_info and set_oam_log_mask");
}
