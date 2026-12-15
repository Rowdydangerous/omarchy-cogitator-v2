#!/bin/bash
# Global-CRT lifecycle under an isolated HOME. hyprctl is stubbed so no
# compositor state is touched; the real looknfeel.lua is never read.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fake=$(mktemp -d)
trap 'rm -rf "$fake"' EXIT

mkdir -p "$fake/bin" "$fake/.config/hypr" "$fake/.config/cogitator-v2" "$fake/.local/bin"
printf '#!/bin/bash\nprintf "hyprctl:%%s\\n" "$*" >> "$FAKE_CALLS"\n' > "$fake/bin/hyprctl"
chmod +x "$fake/bin/hyprctl"
export PATH="$fake/bin:$PATH"
export FAKE_CALLS="$fake/calls"
export HOME="$fake"
export XDG_CONFIG_HOME="$fake/.config"
export XDG_STATE_HOME="$fake/.local/state"
printf -- '-- fixture looknfeel.lua\n' > "$fake/.config/hypr/looknfeel.lua"
printf 'CRT_GLOBAL="true"\nCRT_INTENSITY="0.25"\n' > "$fake/.config/cogitator-v2/cogitator.conf"

load() {
  # shellcheck disable=SC1090
  source "$ROOT/scripts/cogitator" --help >/dev/null 2>&1
}
load
LUA="$HOME/.config/hypr/looknfeel.lua"

# Render: tokens resolved, frag exists.
render_crt_frag
[[ -f $CONFIG_DIR/crt.frag ]] || exit 1
grep -q "{{" "$CONFIG_DIR/crt.frag" && exit 1

# Install: markers + backup + reload, exactly one block.
cp "$LUA" "$fake/fixture"
ensure_crt_snippet
grep -c "cogitator-v2-crt-begin" "$LUA" | grep -q "^1$" || exit 1
grep -q "screen_shader" "$LUA" || exit 1
grep -q "hyprctl:reload" "$FAKE_CALLS" || exit 1
compgen -G "$LUA.bak.*" >/dev/null || exit 1
: > "$FAKE_CALLS"
ensure_crt_snippet
grep -c "cogitator-v2-crt-begin" "$LUA" | grep -q "^1$" || exit 1

# Removal restores the fixture byte-for-byte.
# A failed reload must be retried even after the block is gone from disk.
hyprctl() { return 1; }
if remove_crt_snippet; then exit 1; fi
cmp "$fake/fixture" "$LUA"
unset -f hyprctl
: > "$FAKE_CALLS"
remove_crt_snippet
grep -qx "hyprctl:reload" "$FAKE_CALLS"
cmp "$fake/fixture" "$LUA"
grep -q "cogitator-v2" "$LUA" && exit 1
grep -q "fixture" "$LUA" || exit 1

# Foreign shader: refuse, touch nothing.
printf 'hl.config({ decoration = { screen_shader = "/evil.frag" } })\n' >> "$LUA"
: > "$FAKE_CALLS"
ensure_crt_snippet 2>&1 | grep -q "Foreign" || exit 1
grep -q "cogitator-v2-crt-begin" "$LUA" && exit 1

# A broken block must never swallow user settings during cleanup.
for markers in "$CRT_BEGIN" "$CRT_END" "$CRT_END
$CRT_BEGIN" "$CRT_BEGIN
$CRT_BEGIN
$CRT_END" "$CRT_BEGIN
$CHAMFER_BEGIN
$CRT_END
$CHAMFER_END"; do
  printf '%s\nuser_setting = true' "$markers" > "$LUA"
  cp "$LUA" "$fake/original"
  if ensure_crt_snippet 2>"$fake/error"; then exit 1; fi
  cmp "$fake/original" "$LUA"
  if remove_crt_snippet 2>"$fake/error"; then exit 1; fi
  cmp "$fake/original" "$LUA"
  grep -Fq "$LUA" "$fake/error"
  [[ ! -s $FAKE_CALLS ]]
done

printf 'CRT lifecycle test passed.\n'
