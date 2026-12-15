#!/bin/bash
# Exercise both generations through the installer, on disposable clones.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
APPLY="$ROOT/scripts/apply-notification-overlay.py"
CARD="$ROOT/overlays/notifications/NotificationCard.qml"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fixture="$tmp/vendored"
cp -R "$ROOT/plugins/notifications" "$fixture"

"$APPLY" "$fixture/Service.qml" "$CARD" | grep -q "herald overlay applied"
"$APPLY" "$fixture/Service.qml" "$CARD" | grep -q "already applied"
grep -q "anchors.horizontalCenter: parent.horizontalCenter" "$fixture/Service.qml"
grep -q "Layout.alignment: Qt.AlignHCenter" "$fixture/Service.qml"
cmp "$CARD" "$fixture/components/NotificationCard.qml"

# Adopt: herald-shaped but unmarked (hand-styled before management) is
# stamped, not failed.
adopt="$tmp/adopt"
mkdir -p "$adopt/components"
cp "$CARD" "$adopt/components/NotificationCard.qml"
tail -n +2 "$fixture/Service.qml" > "$adopt/Service.qml"
"$APPLY" "$adopt/Service.qml" "$CARD" | grep -q "adopted"
"$APPLY" "$adopt/Service.qml" "$CARD" | grep -q "already applied"

# Drift: stock blocks absent and no marker -> loud failure, nothing written.
drift="$tmp/drift"
mkdir -p "$drift/components"
printf '// unrelated file\n' > "$drift/Service.qml"
if "$APPLY" "$drift/Service.qml" "$CARD" >/dev/null 2>&1; then
  echo "drift case should have failed" >&2
  exit 1
fi
test ! -e "$drift/components/NotificationCard.qml"
cmp "$drift/Service.qml" <(printf '// unrelated file\n')

refuse_drift() {
  cp -R "$1" "$tmp/before"
  if "$APPLY" "$1/Service.qml" "$CARD" >"$tmp/log" 2>&1; then
    echo "accepted unexpected layout in $1" >&2
    exit 1
  fi
  grep -q 'DRIFT:' "$tmp/log"
  diff -r "$tmp/before" "$1"
  rm -r "$tmp/before"
}

# Partial centering is not a hand-styled clone.
cp -R "$ROOT/plugins/notifications" "$tmp/partial"
sed -i '0,/anchors.right: parent.right/s//anchors.horizontalCenter: parent.horizontalCenter/; s/Qt.AlignRight/Qt.AlignHCenter/' "$tmp/partial/Service.qml"
refuse_drift "$tmp/partial"

stock=/usr/share/omarchy/shell/plugins/notifications
deck="$tmp/installed"
cp -R "$stock" "$deck"
"$APPLY" "$deck/Service.qml" "$CARD" | grep -q "herald overlay applied"
if [[ -f $stock/Toast.qml ]]; then
  grep -Fq 'anchors { top: true; bottom: true }' "$deck/Service.qml"
  grep -Fq 'anchors.horizontalCenter: parent.horizontalCenter' "$deck/Service.qml"
  grep -Fq 'parent.height * 0.22' "$deck/Service.qml"
  grep -Fq 'mask: Region { item: surface.showingNotifications ? deck : null }' "$deck/Service.qml"
  grep -Fq '"CRITICAL"' "$deck/Service.qml"
  cmp "$stock/Toast.qml" "$deck/Toast.qml"
  test ! -e "$deck/components/NotificationCard.qml"
  cp -R "$stock" "$tmp/changed"
  sed -i 's/cardWidth: deck.width/cardWidth: 350/;s/maxWidth: surface.maxCardWidth/maxWidth: 350/' "$tmp/changed/Service.qml"
  refuse_drift "$tmp/changed"
  cp -R "$stock" "$tmp/remasked"
  sed -i 's/? deck : null/? clipper : null/' "$tmp/remasked/Service.qml"
  refuse_drift "$tmp/remasked"
  cp -R "$stock" "$tmp/ambiguous"
  cat "$stock/Service.qml" >> "$tmp/ambiguous/Service.qml"
  refuse_drift "$tmp/ambiguous"
else
  cmp "$CARD" "$deck/components/NotificationCard.qml"
fi
cp -R "$deck" "$tmp/first"
"$APPLY" "$deck/Service.qml" "$CARD" | grep -q "already applied"
diff -r "$tmp/first" "$deck"

# Qt 5's qmllint cannot parse the vendored service. Use Qt 6 when present.
lint=/usr/lib/qt6/bin/qmllint
if [[ -x $lint ]]; then
  for qml in "$fixture/Service.qml" "$fixture/components/NotificationCard.qml" "$deck/Service.qml"; do
    timeout -k 2s 10s "$lint" "$qml" >"$tmp/lint" 2>&1 || {
      cat "$tmp/lint" >&2
      exit 1
    }
  done
fi

printf 'Notifications overlay test passed.\n'
