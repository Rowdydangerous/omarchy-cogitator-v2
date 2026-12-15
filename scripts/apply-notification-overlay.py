#!/usr/bin/env python3
"""Stamp the Cogitator herald layout onto an installed notifications clone.

Usage: apply-notification-overlay.py <Service.qml> <card-src>

Centers the legacy popup column or the current toast deck. Only the legacy
service needs a replacement NotificationCard.qml. Idempotent:
a marker comment records application; re-runs are no-ops. Fails loudly
if the stock anchor blocks are absent (upstream drift) so enable never
half-applies.
"""
import shutil
import sys
from pathlib import Path

MARKER = "// cogitator-v2-herald"

COLUMN_STOCK = """      ColumnLayout {
        id: popupColumn
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.topMargin: popupWindow.popupPlacement.margins.top
        anchors.rightMargin: popupWindow.popupPlacement.margins.right
        spacing: Style.space(8)"""

COLUMN_HERALD = """      // cogitator-v2-herald: centered proclamations, non-modal mask.
      ColumnLayout {
        id: popupColumn
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: Math.round(parent.height * 0.22)
        width: Math.min(560, parent.width - 48)
        spacing: Style.space(8)"""

ALIGN_STOCK = """            Layout.preferredWidth: card.implicitWidth
            Layout.alignment: Qt.AlignRight"""
ALIGN_HERALD = """            Layout.preferredWidth: card.implicitWidth
            Layout.alignment: Qt.AlignHCenter"""

CARD_STOCK = """            NotificationCard {
              id: card
              anchors.right: parent.right"""
CARD_HERALD = """            NotificationCard {
              id: card
              anchors.horizontalCenter: parent.horizontalCenter"""

COLUMN_PATCHES = (
    (COLUMN_STOCK, COLUMN_HERALD),
    (ALIGN_STOCK, ALIGN_HERALD),
    (CARD_STOCK, CARD_HERALD),
)

# Keep the narrow layer surface: omitting both horizontal anchors centers
# it. Symmetric motion insets then center the masked deck inside it.
SURFACE_STOCK = """      anchors { top: true; bottom: true; right: true }
      implicitWidth: clipper.width + Style.space(10)

      mask: Region { item: surface.showingNotifications ? deck : null }"""

DECK_COMMON = (
    ("  readonly property int gap: Style.space(6)",
     "  readonly property int gap: Style.space(22)"),
    ("    var room = screen.height - marginsFor(targetDisplayName).top - gap",
     "    var room = screen.height - Math.round(screen.height * 0.22) - gap"),
    (SURFACE_STOCK, SURFACE_STOCK.replace("; right: true", "")),
    ("""        id: clipper
        visible: surface.showingNotifications
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.topMargin: surface.margins.top""",
     """        id: clipper
        visible: surface.showingNotifications
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: Math.round(parent.height * 0.22) - service.gap"""),
)

TOAST_FRAME = """

              Rectangle {
                anchors.fill: parent
                color: "transparent"
                border.width: Style.space(2)
                border.color: toastCard.row.urgency === 2 ? Commons.Color.urgent : Commons.Color.notifications.countdown
                Rectangle {
                  anchors.bottom: parent.top
                  anchors.horizontalCenter: parent.horizontalCenter
                  width: severity.implicitWidth + Style.space(20)
                  height: Style.space(18)
                  color: parent.border.color
                  opacity: toastCard.contentOpacity
                  Text {
                    id: severity
                    anchors.centerIn: parent
                    text: toastCard.row.urgency === 2 ? "CRITICAL" : (toastCard.row.urgency === 0 ? "NOTICE" : "ADVISORY")
                    color: Commons.Color.notifications.background
                    font.family: "monospace"
                    font.bold: true
                    font.pixelSize: Style.space(11)
                  }
                }
              }"""

DECK_PATCHES = DECK_COMMON + (
    ("        width: service.notificationWidth + motionInset + surface.margins.right",
     "        width: service.notificationWidth + 2 * motionInset"),
    ("""          id: deck
          x: clipper.motionInset""",
     """          id: deck
          x: clipper.motionInset
          y: service.gap"""),
    ("""            Toast {
              required property var model
              row: model
              scene: service
              cardWidth: deck.width""",
     """            Toast {
              id: toastCard
              required property var model
              row: model
              scene: service
              cardWidth: deck.width""" + TOAST_FRAME),
)

# 4.6 measures each toast separately. Center the deck, preserving the
# right-relative card coordinates used by its hover and keyboard handlers.
VARIABLE_TOAST = """            Toast {
              id: toastCard
              required property var model
              row: model
              scene: service
              // Positioned explicitly rather than anchored right: Toast mirrors
              // its own subtree in RTL locales, which would flip anchors.right.
              x: deck.width - width
              baseWidth: service.notificationWidth
              maxWidth: surface.maxCardWidth"""
VARIABLE_DECK_PATCHES = DECK_COMMON + (
    ("        width: surface.maxCardWidth + motionInset + surface.margins.right",
     "        width: surface.maxCardWidth + 2 * motionInset"),
    ("""          id: deck
          anchors.right: parent.right
          anchors.rightMargin: surface.margins.right
          width: service.layout.width""",
     """          id: deck
          anchors.horizontalCenter: parent.horizontalCenter
          y: service.gap
          width: service.layout.width"""),
    (VARIABLE_TOAST, VARIABLE_TOAST + TOAST_FRAME),
)


def main():
    service_path = Path(sys.argv[1])
    card_src = Path(sys.argv[2])
    text = service_path.read_text()
    lines = text.splitlines()
    if MARKER in (line.strip() for line in lines):
        print("herald overlay already applied")
        return 0
    deck = "id: surfaceVariants" in text
    patches = DECK_PATCHES if deck else COLUMN_PATCHES
    if deck and "id: toastCard" in text:
        patches = VARIABLE_DECK_PATCHES
    # Hand-styled columns may lack the explanatory comment. Require all
    # three centered blocks, not unrelated alignment hints elsewhere.
    centered = (COLUMN_HERALD.split("\n", 1)[1], ALIGN_HERALD, CARD_HERALD)
    if not deck and all(text.count(block + "\n") == 1 for block in centered) and not any(
        stock in text for stock, _ in patches
    ):
        service_path.write_text(MARKER + "\n" + text)
        print("herald overlay adopted from existing styling")
        return 0
    for stock, herald in patches:
        if text.count(stock + "\n") != 1:
            label = stock.splitlines()[0].strip()
            print(f"DRIFT: expected one stock block starting with {label!r} in {service_path}", file=sys.stderr)
            return 1
        text = text.replace(stock + "\n", herald + "\n")
    if not deck:
        card_dst = service_path.parent / "components" / "NotificationCard.qml"
        shutil.copyfile(card_src, card_dst)
    service_path.write_text(MARKER + "\n" + text)
    print("herald overlay applied")
    return 0


if __name__ == "__main__":
    sys.exit(main())
