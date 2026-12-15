# Notifications herald: rowdy.notifications clone

Stock Omarchy notifications render top-right through the first-party
`omarchy.notifications` service. A third-party plugin cannot restyle them
(the shell shares no notification view API), so this uses Omarchy's own
clone mechanism — the single sanctioned takeover path:

```bash
omarchy plugin clone omarchy.notifications
# → ~/.config/omarchy/plugins/rowdy.notifications (clonedFrom routing,
#    replaces the built-in automatically)
```

## Supported notification layouts

`scripts/apply-notification-overlay.py` recognizes two layouts. Both put
notifications at the horizontal center, about 22% down the screen.

**Current stock (`Toast.qml` deck):** Only `Service.qml` changes. The
narrow layer surface is centered and the clipper gets symmetric insets.
The input mask stays on the deck. The adjusted vertical spacing reserves
room for severity tabs, and keyboard reachability uses the new top offset.
Each stock `Toast` gets a palette-colored outline and a severity tab;
`Toast.qml` still owns the content, actions, and timers. No legacy card
or `components/` directory is needed.
The 4.5 fixed-width and 4.6 variable-width decks have separate checks.
For 4.6 the deck stays centered while each toast keeps its own measured
width and right-relative coordinates for pointer and keyboard interaction.

**Vendored service (`popupColumn`):**

* `components/NotificationCard.qml` — rewritten as the Cogitator herald:
  corner-bracket framing, chamfered bottom-right corner (Shape path),
  severity tab straddling the top edge (CRITICAL / ADVISORY / NOTICE),
  glowing phosphor fill + dark text for critical alerts, dark fill +
  phosphor text otherwise, machine-monospace typography. Same
  props/signals contract as stock, so daemon, history, timeouts, DND,
  and actions are untouched. Colors come from `Color.notifications.*`
  tokens, so every palette flows through automatically.
* `Service.qml` popup column — the top-right stack becomes a
  horizontally-centered column at ~22% screen height; card delegates
  center instead of right-aligning. Mask stays on the column (non-modal).

## Managed overlay: herald applies while engaged, prior state on disable

The suite stages the vendored service and installs the card from
`overlays/notifications/`. To check both layouts without changing a live
clone, run `bash tests/notifications-overlay.sh`. It uses disposable copies
of the vendored and installed plugins, and runs bounded Qt 6 lint checks
when available.

* `cogitator enable` snapshots notification state first: if a clone
  already exists, its Service.qml + card are backed up; if none exists,
  one is created with `omarchy plugin clone`. Either way the overlay is
  stamped (receipt `.cogitator-v2-herald`) and the shell restarts.
* `cogitator disable` restores exactly what was captured: pre-existing
  clone files are put back byte-for-byte; a clone we created is removed
  via native `plugin remove` (receipt-guarded) so stock resumes.
* Drift caveat: if upstream refactors the stock service, the applier
  fails loudly instead of half-applying. Re-record the overlay against
  the new stock, or `omarchy plugin remove rowdy.notifications` to fall
  back to stock instantly.
* Proof: `docs/screenshots/notification-herald.png` (critical toast,
  centered, glow fill, tab, brackets, chamfer).
