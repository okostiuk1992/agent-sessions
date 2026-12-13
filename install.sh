#!/bin/sh
# Put sessions-start and sessions-stop in ~/.local/bin, start the page and open its Settings,
# where you can turn on start at login and the menu bar icon.
set -e
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "Agent Sessions needs Python 3.12 or later as python3."; exit 1; }
dir=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$HOME/.local/bin"
for name in sessions-start sessions-stop; do
  ln -sf "$dir/bin/$name" "$HOME/.local/bin/$name"
done
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Add ~/.local/bin to your PATH to run sessions-start and sessions-stop." ;; esac
"$dir/bin/sessions-start"
sleep 2
open http://127.0.0.1:7340/settings
