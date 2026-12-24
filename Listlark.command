#!/bin/bash
# Listlark for macOS: double-click this file to start Listlark and open it in the browser.
#
# It looks for Python 3.11 or newer (LISTLARK_PYTHON, if set, is tried first) and says where to get it if there is
# none. The first time, it asks whether Listlark should start by itself from then on. Your settings and data are not
# kept here but in your own data folder (python3 -m listlark paths says where).
#
# Written for the bash that comes with macOS (3.2). Loaded with LISTLARK_LAUNCHER_LOAD_ONLY=1, it only defines its
# functions (the tests use that).

LISTLARK_MINIMUM="3.11"
LISTLARK_DOWNLOAD="https://www.python.org/downloads/macos/"
LISTLARK_NAMES="python3.14 python3.13 python3.12 python3.11 python3"
LISTLARK_PLACES="/opt/homebrew/bin/python3 /usr/local/bin/python3"
LISTLARK_FRAMEWORKS="/Library/Frameworks/Python.framework/Versions"

# Is this the Python of the system (/usr/bin/python3) without the developer tools that it is only a front for?
# Running it then opens a window that offers to install them: it is not tried.
listlark_system_python_missing() {
    [ "$1" = "/usr/bin/python3" ] && ! xcode-select -p </dev/null >/dev/null 2>&1
}

# Can this interpreter run Listlark?
listlark_new_enough() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' </dev/null >/dev/null 2>&1
}

# Every interpreter worth trying, one path per line, in order of preference
listlark_candidates() {
    if [ -n "$LISTLARK_PYTHON" ]; then
        command -v "$LISTLARK_PYTHON" 2>/dev/null
    fi
    for listlark_name in $LISTLARK_NAMES; do
        command -v "$listlark_name" 2>/dev/null
    done
    for listlark_place in $LISTLARK_PLACES; do
        echo "$listlark_place"
    done
    for listlark_place in "$LISTLARK_FRAMEWORKS"/3.*/bin/python3; do
        echo "$listlark_place"
    done
}

# The first interpreter that can run Listlark, or nothing (status 1)
listlark_find_python() {
    while IFS= read -r listlark_candidate; do
        if [ -z "$listlark_candidate" ] || [ -d "$listlark_candidate" ] || [ ! -x "$listlark_candidate" ]; then
            continue
        fi
        if listlark_system_python_missing "$listlark_candidate"; then
            continue
        fi
        if listlark_new_enough "$listlark_candidate"; then
            echo "$listlark_candidate"
            return 0
        fi
    done <<EOF
$(listlark_candidates)
EOF
    return 1
}

listlark_main() {
    case "$0" in                        # the folder of this file, where the code is
        */*) cd "${0%/*}" || exit 1 ;;
    esac
    listlark_python="$(listlark_find_python)"
    if [ -z "$listlark_python" ]; then
        echo
        echo "Listlark needs Python $LISTLARK_MINIMUM or newer, and it is not on this Mac."
        echo "Download it from $LISTLARK_DOWNLOAD (the macOS installer), install it,"
        echo "and then double-click Listlark.command again."
        echo
        read -r -p "Press Enter to close this window. " _
        exit 1
    fi
    "$listlark_python" -m listlark run --offer-autostart "$@"
    listlark_status=$?
    if [ "$listlark_status" -ne 0 ] && [ "$listlark_status" -ne 130 ]; then
        echo
        echo "Listlark stopped with an error (see above)."
        read -r -p "Press Enter to close this window. " _
    fi
    exit "$listlark_status"
}

if [ -z "$LISTLARK_LAUNCHER_LOAD_ONLY" ]; then
    listlark_main "$@"
fi
