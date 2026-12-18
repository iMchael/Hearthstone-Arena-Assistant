"""Visual guidance for the current, confirmed Hearthstone decision only."""

from dataclasses import dataclass, replace
import math

from PIL import Image, ImageDraw

from arena_overlay import Overlay, _centered_text, _font


# Coordinates relative to the client centre line at a reference height of 480.
# The hand fans to the left of the mana tray. Narrow hands have a fixed pitch.
_HAND = ((0, 0), (-42, -42), (-71, -13), (-100, 16), (-128, 43),
         (-143, 65), (-147, 71), (-149, 74), (-152, 75), (-154, 77), (-156, 79))


@dataclass(frozen=True)
class Marker:
    step: int  # 0 is the first action's target.
    x: float
    y: float
    rx: float
    ry: float
    fan: tuple = ()


def _hand(slot, count):
    start, end = _HAND[count]
    pitch = (end - start) / max(count - 1, 1)

    def edge(index):
        u = (index - (count - 1) / 2) / max(4, count - 1)
        gem = start + pitch * index
        # Card faces overlap. Bound the exposed strip with the next card's left edge.
        y = 413 + (97 * u * u - 20 * u) * min(1, (count - 1) / 7)
        return (gem - 8, y), (gem - 8 - (480 - y) * u * .85, 480)

    left, bottom_left = edge(slot - 1)
    if slot < count:
        right, bottom_right = edge(slot)
    else:
        tilt = min(1, (count - 1) / 4)
        right = left[0] + 61, left[1] + 23 * tilt
        bottom_right = bottom_left[0] + 66, 480
    x, y = (left[0] + right[0]) / 2, (left[1] + right[1]) / 2
    return Marker(0, x, (y + 480) / 2, (right[0] - left[0]) / 2, (480 - y) / 2,
                  (bottom_left, left, right, bottom_right))


def _areas(position):
    """Map live entity IDs, never card IDs or list order, to unambiguous slots."""
    areas = {}
    for key, coord, kind in (("own_hero", (0, 366, 43, 48), "attack"),
                             ("opponent_hero", (0, 85, 43, 48), None),
                             ("hero_power", (79, 366, 30, 31), "hero_power")):
        row = position.get(key) or {}
        if type(row.get("entity_id")) is int:
            areas[row["entity_id"]] = (row, kind, Marker(0, *coord))

    for side, y in (("own", 261), ("opponent", 181), ("hand", None)):
        if side == "hand":
            rows = position.get("own_hand") or ()
            count = position.get("own_hand_count")
        else:
            locations = "own_locations" if side == "own" else "enemy_locations"
            rows = [*(position.get(side + "_board") or ()), *(position.get(locations) or ())]
            count = position.get(side + "_board_slots")
        slots = [r.get("zone_position") for r in rows]
        if (type(count) is not int or not 1 <= count <= (10 if y is None else 7)
                or len(rows) != count or any(type(i) is not int for i in slots)
                or set(slots) != set(range(1, count + 1))):
            continue
        for row, slot in zip(rows, slots):
            if type(row.get("entity_id")) is not int:
                continue
            if y is None:
                kind, marker = "play", _hand(slot, count)
            else:
                kind = "location" if row.get("card_type") == "LOCATION" else "attack"
                marker = Marker(0, (slot - (count + 1) / 2) * 61.3, y, 27, 35)
            areas[row["entity_id"]] = (row, None if side == "opponent" else kind, marker)
    return areas


def guide_markers(position, plan):
    if (not position or not plan or plan.get("status") != "ready" or position.get("finished")
            or position.get("own_turn") is not True or position.get("decision_ready") is not True
            or position.get("choice") or position.get("mulligan")):
        return ()
    areas = _areas(position)
    markers, seen = [], set()
    for step, action in enumerate(plan.get("actions") or (), 1):
        entity = action.get("source_entity_id")
        if type(entity) is not int or entity not in areas or entity in seen:
            if step == 1:
                return ()
            continue
        row, kind, area = areas[entity]
        if not kind or action.get("kind") != kind:
            if step == 1:
                return ()
            continue
        if step == 1:
            required = {"attack": "can_attack", "play": "legal"}.get(kind, "ready")
            if row.get(required) is not True or row.get("legal") is False:
                return ()
            target = action.get("target_id")
            allowed = row.get("legal_targets")
            if kind == "location":
                # A transformed location can reuse the same entity and slot.
                if action.get("card_id") and action["card_id"] != row.get("card_id"):
                    return ()
                if target is not None and allowed is None:
                    return ()
            if target is not None:
                if (type(target) is not int or target == entity or target not in areas
                        or (allowed is not None and target not in allowed)):
                    return ()
                markers.append(areas[target][2])
            elif kind == "attack":
                return ()
        seen.add(entity)
        markers.append(replace(area, step=step))
    return tuple(markers)


def render_guide(size, markers):
    """Draw a small transparent layer. Bright rim and one arrow for the next action."""
    width, height = size
    if not markers or width < 300 or height < 240:
        return None
    unit = min(height / 480, width / 640)
    cx, cy = width / 2, (height - 480 * unit) / 2
    left = max(0, int(cx + min(m.x - m.rx - 32 for m in markers) * unit))
    top = max(0, int(cy + min(m.y - m.ry - 25 for m in markers) * unit))
    right = min(width, math.ceil(cx + max(m.x + m.rx + 32 for m in markers) * unit))
    bottom = min(height, math.ceil(cy + max(m.y + m.ry + 10 for m in markers) * unit))
    samples = 2 if unit < 2 else 1
    image = Image.new("RGBA", ((right - left) * samples, (bottom - top) * samples))
    draw = ImageDraw.Draw(image)
    scale = samples * unit

    def point(x, y):
        return round((cx - left) * samples + x * scale), round((cy - top) * samples + y * scale)

    def px(n):
        return max(1, round(n * scale))

    for m in sorted(markers, key=lambda a: a.step, reverse=True):
        bright = m.step <= 1
        layers = ((10, (0, 108, 255, 50)), (6, (0, 124, 255, 140)),
                  (4, "#0072fe"), (1.6, "#8efaff")) if bright else ((3, (0, 70, 180, 152)), (1, "#4ab2ff"))
        for thickness, ink in layers:
            if m.fan:
                draw.line([point(*p) for p in m.fan], fill=ink, width=px(thickness), joint="curve")
            else:
                rx, ry = m.rx + thickness / 2, m.ry + thickness / 2
                draw.ellipse((*point(m.x - rx, m.y - ry), *point(m.x + rx, m.y + ry)),
                             outline=ink, width=px(thickness))

    first = next(m for m in markers if m.step == 1)
    target = next((m for m in markers if not m.step), None)
    if target:
        dx, dy = target.x - first.x, target.y - first.y
        distance = math.hypot(dx, dy)
        if distance:
            dx, dy = dx / distance, dy / distance
            def reach(m):
                return 1 / math.hypot(dx / m.rx, dy / m.ry)
            # Stop at the target rim. Even adjacent minions get a directional cue.
            stop = distance - reach(target) + 1
            start = min(reach(first) - 2, stop - 21)
            def arrow(t, normal=0):
                return point(first.x + dx * t - dy * normal, first.y + dy * t + dx * normal)
            if start > 0:
                for thickness, color in ((6, (0, 44, 120, 180)), (4, "#008aff"), (1.6, "#b7faff")):
                    draw.line((arrow(start), arrow(stop - 5)), fill=color, width=px(thickness))
                draw.polygon([arrow(stop), arrow(stop - 12, 8), arrow(stop - 9), arrow(stop - 12, -8)],
                             fill="#aef6ff", outline="#006add", width=px(1))

    for m in markers:
        if not m.step:
            continue
        x, y = (m.x, m.y - m.ry - 7) if m.fan else (m.x - m.rx * .78, m.y - m.ry * .74)
        r = 10 if m.step == 1 else 8
        draw.ellipse((*point(x - r, y - r), *point(x + r, y + r)),
                     fill="#0268e2" if m.step == 1 else "#062d60",
                     outline="#d4ffff" if m.step == 1 else "#64bbff", width=px(1.2))
        font = _font(px((13 if r == 10 else 10) if m.step < 10 else 8))
        label = str(m.step)
        x, y = point(x, y)
        _centered_text(draw, x - font.getlength(label) / 2, y, label, font, "#ffffff")
    if samples > 1:
        image = image.resize((right - left, bottom - top), Image.Resampling.LANCZOS)
    return (left, top), image


class BattleGuideOverlay(Overlay):
    _key = None

    def update(self, box, position, plan):
        markers = guide_markers(position, plan) if box else ()
        if not markers:
            if self._key is not None:
                self.hide()
                self._key = None
            return
        key = (box, markers)
        if key != self._key:
            self._present(box[:2], render_guide((box[2] - box[0], box[3] - box[1]), markers))
            self._key = key
