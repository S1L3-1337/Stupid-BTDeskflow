#!/usr/bin/env bash
# Install a per-user btkvm GUI launcher, icon and desktop entry.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
bin="$HOME/.local/bin"
apps="$HOME/.local/share/applications"
icons="$HOME/.local/share/icons/hicolor/scalable/apps"
mkdir -p "$bin" "$apps" "$icons"

cat >"$bin/btkvm-gui" <<EOF
#!/usr/bin/env bash
exec "$root/scripts/btkvm-gui" "\$@"
EOF
chmod +x "$bin/btkvm-gui"

cp -f "$root/assets/btkvm.svg" "$icons/btkvm.svg"

cat >"$apps/btkvm.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=btkvm
Comment=Share a keyboard and mouse between Linux machines over Bluetooth and Wi-Fi
Exec="$root/scripts/btkvm-gui"
Icon=btkvm
Terminal=false
Categories=Utility;
Keywords=keyboard;mouse;bluetooth;kvm;share;
StartupNotify=true
EOF

command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$apps" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && \
    gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
echo "Installed: $bin/btkvm-gui"
echo "Installed: $apps/btkvm.desktop"
echo "Installed: $icons/btkvm.svg"
echo "You can now launch btkvm from the application menu, or run: btkvm-gui"
