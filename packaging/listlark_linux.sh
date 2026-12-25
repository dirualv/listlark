#!/bin/sh
# Opens Listlark, and leaves it in the menu of applications for the next time (the menu points to this folder: if it is
# moved, run this again).

here="$(dirname -- "$(readlink -f -- "$0")")"
menu="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

case "$here" in
    *[\"\\\$\`%]*) ;;          # signs that would have to be written in another way there
    *)
        if mkdir -p "$menu" 2>/dev/null; then
            cat >"$menu/listlark.desktop" <<END
[Desktop Entry]
Type=Application
Name=Listlark
Comment=A private organizer for your job search
Exec="$here/listlark"
Icon=$here/app/web/icons/icon-512.png
Terminal=false
Categories=Office;
END
        fi
        ;;
esac

unset PYTHONHOME PYTHONPATH
cd "$here/app" && PYTHONDONTWRITEBYTECODE=1 exec "$here/python/bin/python3" -s -m listlark open
