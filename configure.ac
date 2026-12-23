# If not stated otherwise in this file or this component's LICENSE file the
# following copyright and licenses apply:
#
# Copyright 2026 RDK Management
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

AC_PREREQ([2.69])
AC_INIT([rdkb-halif-test-epon], [1.0])
AC_CONFIG_SRCDIR([dispatcher/src/eponhal_apis.c])
AC_CONFIG_AUX_DIR([build-aux])
AM_INIT_AUTOMAKE([foreign subdir-objects -Wall nostdinc])
AC_PROG_CC
AM_PROG_AR
AC_PROG_RANLIB
AC_PROG_INSTALL
AC_CHECK_TOOL([NM], [nm], [:])

CFLAGS="$CFLAGS -std=c11"
AC_MSG_CHECKING([for ISO C11 support])
AC_COMPILE_IFELSE([AC_LANG_SOURCE([[
#if !defined(__STDC_VERSION__) || __STDC_VERSION__ < 201112L
#error ISO C11 is required
#endif
_Static_assert(_Generic(1, int: 1, default: 0), "C11 required");
int main(void) { return 0; }
]])], [AC_MSG_RESULT([yes])],
    [AC_MSG_FAILURE([a compiler supporting -std=c11 is required])])

AC_ARG_VAR([EPON_HAL_LIB], [BSP HAL file; takes precedence over EPON_HAL_LIBRARY])
AC_ARG_VAR([EPON_HAL_LIBRARY], [legacy BSP HAL file override])
AC_ARG_VAR([EPON_HAL_INCLUDE_DIR], [directory containing BSP epon_hal.h])
AC_ARG_VAR([EPON_HAL_DEFINITIONS], [server-only definitions, separated by semicolons, without -D])
AC_ARG_VAR([EPON_HAL_EXTRA_LIBRARIES], [extra HAL dependencies, separated by semicolons])
AC_ARG_VAR([COMMON_LIB], [additional server libraries separated by semicolons])
AC_ARG_VAR([NM_TOOL], [target nm command, optionally with arguments; defaults to NM])

vts_quote () {
    printf '"%s"' "$(printf '%s' "[$]1" | sed 's/[[\\$`"]]/\\&/g')"
}
vts_absolute () {
    (cd "$(dirname "[$]1")" && printf '%s/%s\n' "$PWD" "$(basename "[$]1")")
}
vts_find_library () {
    for vts_name in "[$]@"; do
        for vts_ext in so a; do
            vts_file=$(eval "$CC $CFLAGS $CPPFLAGS $LDFLAGS -print-file-name=lib$vts_name.$vts_ext" 2>/dev/null)
            if test -f "$vts_file"; then
                vts_absolute "$vts_file"
                return 0
            fi
        done
    done
    return 1
}
vts_find_header () {
    vts_header=[$]1
    shift
    for vts_suffix in "" "[$]@"; do
        vts_include=${vts_suffix:+$vts_suffix/}$vts_header
        vts_path=$(
            printf '#include <%s>\n' "$vts_include" |
                eval "$CC $CPPFLAGS $CFLAGS -E -x c -" 2>/dev/null |
                sed -n 's/^# [[0-9]][[0-9]]* "\(.*\)".*/\1/p' |
                while IFS= read -r vts_marker; do
                    case "$vts_marker" in
                        */"$vts_header")
                            if test -f "$vts_marker"; then
                                vts_absolute "$vts_marker"
                                break
                            fi ;;
                    esac
                done
        )
        if test -n "$vts_path"; then
            dirname "$vts_path"
            return 0
        fi
    done
    return 1
}
vts_definitions () (
    IFS=';'
    set -f
    for vts_item in [$]1; do
        test -z "$vts_item" || { vts_quote "-D$vts_item"; printf ' '; }
    done
)
vts_libraries () (
    IFS=';'
    set -f
    for vts_item in [$]1; do
        test -n "$vts_item" || continue
        case "$vts_item" in
            -*) ;;
            */*|*.a|*.so|*.so.*)
                vts_item=$(vts_absolute "$vts_item") || exit 1 ;;
            *) vts_item="-l$vts_item" ;;
        esac
        vts_quote "$vts_item"
        printf ' '
    done
)

test -n "$EPON_HAL_INCLUDE_DIR" ||
    EPON_HAL_INCLUDE_DIR=$(vts_find_header epon_hal.h epon rdk hal ccsp)
test -n "$EPON_HAL_LIB" || EPON_HAL_LIB=$EPON_HAL_LIBRARY
test -n "$EPON_HAL_LIB" ||
    EPON_HAL_LIB=$(vts_find_library epon_hal hal_epon epon)
AS_IF([test ! -f "$EPON_HAL_INCLUDE_DIR/epon_hal.h" ||
       test ! -f "$EPON_HAL_LIB"],
    [AC_MSG_ERROR([EPON requires a BSP HAL: set EPON_HAL_LIB and EPON_HAL_INCLUDE_DIR, or supply toolchain search paths])])
EPON_HAL_LIB=$(vts_absolute "$EPON_HAL_LIB")
EPON_HAL_INCLUDE_DIR=$(cd "$EPON_HAL_INCLUDE_DIR" && pwd)
EPON_HAL_CPPFLAGS="-I$(vts_quote "$EPON_HAL_INCLUDE_DIR")"
EPON_HAL_LIBS="$(vts_quote "$EPON_HAL_LIB") $(vts_libraries "$COMMON_LIB") $(vts_libraries "$EPON_HAL_EXTRA_LIBRARIES")"
EPON_SERVER_DEFINITIONS=$(vts_definitions "$EPON_HAL_DEFINITIONS")

# Inspect the selected HAL, never run firmware or any target executable.
test -n "$NM_TOOL" || NM_TOOL=$NM
AS_IF([test -z "$NM_TOOL" || test "$NM_TOOL" = :],
    [AC_MSG_ERROR([EPON HAL export validation requires NM_TOOL or NM])])
vts_library_arg=$(vts_quote "$EPON_HAL_LIB")
vts_exports=$(eval "$NM_TOOL -D --defined-only $vts_library_arg" 2>/dev/null) ||
    vts_exports=$(eval "$NM_TOOL -g --defined-only $vts_library_arg" 2>/dev/null) ||
    AC_MSG_ERROR([cannot inspect BSP EPON HAL exports with NM_TOOL])
vts_export_names=$(printf '%s\n' "$vts_exports" | awk '{print $NF}' | sed 's/@.*//')
# Every adapter in dispatcher/src/eponhal_apis.c is compiled unconditionally,
# including the DPoE CPE MAC table API, so the HAL must export all of them.
for vts_symbol in epon_hal_get_version epon_hal_init epon_hal_deinit \
        epon_hal_get_link_stats epon_hal_get_transceiver_stats \
        epon_hal_get_llid_info epon_hal_get_manufacturer_info \
        epon_hal_clear_stats epon_hal_reset_onu epon_hal_factory_reset \
        epon_hal_get_link_info epon_hal_get_interface_list \
        epon_hal_get_olt_info epon_hal_set_oam_log_mask \
        dpoe_hal_get_cpe_mac_table; do
    printf '%s\n' "$vts_export_names" | grep -F -x -e "$vts_symbol" >/dev/null ||
        AC_MSG_ERROR([$EPON_HAL_LIB does not export $vts_symbol])
done

AC_SUBST([EPON_HAL_CPPFLAGS])
AC_SUBST([EPON_HAL_LIBS])
AC_SUBST([EPON_SERVER_DEFINITIONS])
AC_CONFIG_FILES([Makefile])
AC_OUTPUT
