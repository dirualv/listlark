#!/bin/sh
# Listlark for Linux (and any other system with a POSIX shell): run ./listlark.sh to start Listlark and open it in the
# browser.
#
# It looks for Python 3.11 or newer (LISTLARK_PYTHON, if set, is tried first) and says how to get it if there is
# none. The first time, it asks whether Listlark should start by itself from then on. Your settings and data are not
# kept here but in your own data folder (python3 -m listlark paths says where).
#
# Loaded with LISTLARK_LAUNCHER_LOAD_ONLY=1, it only defines its functions (the tests use that).

LISTLARK_MINIMUM="3.11"
LISTLARK_DOWNLOAD="https://www.python.org/downloads/"
LISTLARK_NAMES="python3.14 python3.13 python3.12 python3.11 python3"
LISTLARK_PLACES="/usr/local/bin/python3 /usr/bin/python3"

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
}

# The first interpreter that can run Listlark, or nothing (status 1)
listlark_find_python() {
    listlark_candidates | while IFS= read -r listlark_candidate; do
        if [ -z "$listlark_candidate" ] || [ -d "$listlark_candidate" ] || [ ! -x "$listlark_candidate" ]; then
            continue
        fi
        if listlark_new_enough "$listlark_candidate"; then
            echo "$listlark_candidate"
            break
        fi
    done | {
        IFS= read -r listlark_found || exit 1
        echo "$listlark_found"
    }
}

listlark_main() {
    case "$0" in                        # the folder of this file, where the code is
        */*) cd "${0%/*}" || exit 1 ;;
    esac
    listlark_python="$(listlark_find_python)"
    if [ -z "$listlark_python" ]; then
        echo
        echo "Listlark needs Python $LISTLARK_MINIMUM or newer, and it was not found."
        echo "Install it with your system's package manager (for example: sudo apt install python3,"
        echo "or sudo dnf install python3) or from $LISTLARK_DOWNLOAD, then run ./listlark.sh again."
        exit 1
    fi
    exec "$listlark_python" -m listlark run --offer-autostart "$@"
}

if [ -z "$LISTLARK_LAUNCHER_LOAD_ONLY" ]; then
    listlark_main "$@"
fi
