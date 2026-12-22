"""Click-through macOS overlays. No synthetic input or accessibility access."""

from io import BytesIO
import sys

from PIL import Image

from arena_battle_guide import render_guide
from arena_choice_overlay import render_choice_overlay
from arena_overlay import render_overlay


def render_offers(size, anchors, offers, hovered=None):
    """The shared renderer samples this neutral backdrop. Never retain a captured frame."""
    width, height = size
    if not anchors or len(anchors) != len(offers) or width < 360 or height < 220:
        return None
    if any(not (0 <= x < width and 0 <= y < height) for x, y in anchors):
        return None
    backdrop = Image.new('RGB', size, '#17232e')
    if offers[0].get('kind') in ('hero', 'package'):
        return render_choice_overlay(backdrop, anchors, offers, hovered)
    return render_overlay(backdrop, anchors, offers)


class NativeLayer:
    """Keep all AppKit window operations on the main thread."""

    def __init__(self):
        self.window = self.key = None

    def show(self, box, *, offers=(), anchors=(), markers=(), hovered=None):
        key = box, offers, anchors, markers, hovered
        if not box or not (markers or offers):
            self.hide()
            return
        if key == self.key or sys.platform != 'darwin':
            return
        size = box[2] - box[0], box[3] - box[1]
        rendered = render_guide(size, markers) if markers else render_offers(size, anchors, offers, hovered)
        if not rendered:
            self.hide()
            return
        (dx, dy), image = rendered
        self._present(box[0] + dx, box[1] + dy, image)
        self.key = key

    def _present(self, x, y, image):
        import AppKit as kit
        from Foundation import NSData

        width, height = image.size
        top = kit.NSScreen.screens()[0].frame().size.height
        frame = ((x, top - y - height), (width, height))
        out = BytesIO()
        image.save(out, format='PNG')
        raw = out.getvalue()
        data = NSData.dataWithBytes_length_(raw, len(raw))
        picture = kit.NSImage.alloc().initWithData_(data)
        if picture is None:
            self.hide()
            return
        picture.setSize_((width, height))
        if self.window is None:
            panel = kit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                frame, kit.NSWindowStyleMaskBorderless | kit.NSWindowStyleMaskNonactivatingPanel,
                kit.NSBackingStoreBuffered, False)
            panel.setReleasedWhenClosed_(False)
            panel.setHasShadow_(False)
            panel.setOpaque_(False)
            panel.setBackgroundColor_(kit.NSColor.clearColor())
            panel.setIgnoresMouseEvents_(True)
            panel.setHidesOnDeactivate_(False)
            panel.setLevel_(kit.NSFloatingWindowLevel)
            panel.setCollectionBehavior_(kit.NSWindowCollectionBehaviorCanJoinAllSpaces |
                                         kit.NSWindowCollectionBehaviorFullScreenAuxiliary)
            self.window = panel
        self.window.setFrame_display_(frame, False)
        view = kit.NSImageView.alloc().initWithFrame_(((0, 0), (width, height)))
        view.setImage_(picture)
        self.window.setContentView_(view)
        self.window.orderFrontRegardless()

    def hide(self):
        if self.window is not None and self.key:
            self.window.orderOut_(None)
        self.key = None

    def close(self):
        if self.window is not None:
            self.window.close()
            self.window = self.key = None
