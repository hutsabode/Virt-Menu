"""The drawing on the Move screen of the MeshCentral computers. It is the one of Move Programs, and only tells their monitors from those of this computer, and where they are drawn."""
from . import far, look
from .programs_pages import ProgramDesk, strongest

GAP = 0.06                                      # the free room around them, as a part of the height of this computer's monitors


def beside(own, others):
    """All monitors for this drawing, as wall.Piece: others stand to the right of own, two below each other. They have no place in Arrange, because they stand on other desks. In the narrow strip for
    monitors without a place they were a quarter as large as the others, and here they are what it is all about."""
    placed = [p for p in own if p.where is not None]
    if not placed:
        return own + others
    top, low = min(p.where[1] for p in placed), max(p.where[1] + p.size[1] for p in placed)
    gap = round((low - top) * GAP)
    x, y, wide, out = max(p.where[0] + p.size[0] for p in placed) + gap, top, 0, []
    for n, p in enumerate(others):
        if n % 2 == 0 and n:                    # the next column
            x, y, wide = x + wide + gap, top, 0
        out.append(p._replace(where=(x, y)))
        y, wide = y + p.size[1] + gap, max(wide, p.size[0])
    return own + out


class MeshDesk(ProgramDesk):
    """The monitors at MeshCentral computers are a grey between the text and the ground of the desktop, light or dark, so that one sees at a glance which monitors are not on this desk."""

    def colours(self, p):
        if far.is_far(p.owner):
            other = look.mix(self.tile, self.line_colour, 0.45)
            return other, self.line_colour, strongest(other)
        return super().colours(p)
