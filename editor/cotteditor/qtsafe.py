"""Qt helpers that avoid deleting widgets while they are handling an event."""

def set_scroll_widget(area, w):
    """Replace a scroll area's contents without deleting the old widget immediately: a panel is often rebuilt from
    inside an event of one of its own widgets (double-click on a list item, a button), and deleting that widget while
    Qt is still in its event handler crashes the editor (access violation, verified 2026-10-07)."""
    old = area.takeWidget()
    area.setWidget(w)
    if old is not None:
        old.hide()
        old.deleteLater()
