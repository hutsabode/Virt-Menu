"""Puts the boxes of the sound graph in order. This is layout.py of Patchwire 2.2.0 (MIT licence), by the same person as virtual-virtman. Only the
parameters tidy and seconds of arrange() were added, and declutter() was made faster with the same result.

Auto-arrange: a layered (Sugiyama-style) layout that keeps signal flowing
left to right and orders boxes to minimise crossing cables.

1. Layers: longest-path layering on the box graph (cycles broken), boxes with
   no outputs pushed to the far right, inputs on the far left.
2. Long cables get invisible dummy points in the layers they pass through.
3. Ordering: repeated barycentre sweeps (down and up), then adjacent swaps
   ("transpose"), keeping the order with the fewest crossings, counted at
   port level.
4. Heights: each box is pulled towards the ports it connects to, without
   overlapping, then the whole drawing is centred on the origin.
"""
from __future__ import annotations

import bisect
import functools
import time
from collections import defaultdict

GAP_X = 150
GAP_Y = 28
ROW = 19
HEAD = 46


def _port_offset(item, port_id):
    pi = item.ports.get(port_id)
    return pi.pos().y() if pi else item.height / 2


def arrange(items: dict, graph, square=True, target=1.0, tidy=True, seconds=None):
    """items: node_id -> NodeItem (visible boxes).  Returns (positions, crossings_before,
    crossings_after) where positions maps node_id -> (x, y).
    seconds: the longest time to spend on moving boxes off cables; see declutter()."""
    ids = list(items)
    if not ids:
        return {}, 0, 0
    W = 230
    # ---- edges between visible boxes, port level
    pedges = []   # (u, v, out_port, in_port)
    for l in graph.links.values():
        if l.out_node in items and l.in_node in items and l.out_node != l.in_node:
            pedges.append((l.out_node, l.in_node, l.out_port, l.in_port))
    succ, pred = defaultdict(set), defaultdict(set)
    for u, v, _, _ in pedges:
        succ[u].add(v)
        pred[v].add(u)

    # ---- break cycles (DFS, drop back edges)
    state, back = {}, set()

    def dfs(u):
        state[u] = 1
        for v in sorted(succ[u]):
            if state.get(v) == 1:
                back.add((u, v))
            elif v not in state:
                dfs(v)
        state[u] = 2
    import sys
    sys.setrecursionlimit(max(1000, len(ids) * 4))
    for u in sorted(ids, key=lambda i: (len(pred[i]) > 0, i)):
        if u not in state:
            dfs(u)
    dag_succ = {u: {v for v in succ[u] if (u, v) not in back} for u in ids}
    dag_pred = defaultdict(set)
    for u, vs in dag_succ.items():
        for v in vs:
            dag_pred[v].add(u)

    # ---- longest-path layering
    layer = {}

    def lay(v):
        if v in layer:
            return layer[v]
        layer[v] = 0
        layer[v] = max((lay(u) + 1 for u in dag_pred[v]), default=0)
        return layer[v]
    for v in ids:
        lay(v)
    connected = {u for e in pedges for u in e[:2]}
    maxl = max((layer[v] for v in connected), default=0)
    for v in ids:
        n = items[v].node
        if v in connected:
            if not dag_succ[v] and dag_pred[v]:
                layer[v] = max(maxl, layer[v])     # pure destinations to the right
            elif not dag_pred[v] and dag_succ[v]:
                # pull sources right next to their first consumer
                layer[v] = max(0, min(layer[s] for s in dag_succ[v]) - 1)
        else:
            # unconnected boxes: inputs left, outputs right, everything else in the middle
            if n.is_sink and not n.is_stream:
                layer[v] = max(maxl, 1)
            elif n.is_source and not n.is_stream:
                layer[v] = 0
            else:
                layer[v] = min(1, max(maxl, 1))
    nlayers = max(layer.values()) + 1

    # ---- dummy nodes for long edges
    # segment endpoints carry "slots": real ports or dummy ids
    layers = defaultdict(list)
    for v in ids:
        layers[layer[v]].append(("n", v))
    segs = []      # (upper_key, lower_key, upper_port, lower_port) between adjacent layers
    dcount = 0
    for (u, v, op, ip) in pedges:
        if (u, v) in back or layer[v] <= layer[u]:
            continue   # back / same-layer edges are drawn but not optimised
        prev, prev_port = ("n", u), op
        for L in range(layer[u] + 1, layer[v]):
            d = ("d", dcount)
            dcount += 1
            layers[L].append(d)
            segs.append((prev, d, prev_port, None))
            prev, prev_port = d, None
        segs.append((prev, ("n", v), prev_port, ip))

    def height(k):
        return items[k[1]].height if k[0] == "n" else 10

    @functools.lru_cache(maxsize=None)      # asked for thousands of times, and the boxes don't change meanwhile
    def port_y(k, port):
        return _port_offset(items[k[1]], port) if k[0] == "n" and port is not None else height(k) / 2

    # initial order: by kind then name, so unconnected boxes look tidy
    def initial(k):
        if k[0] == "d":
            return (1, "", k[1])
        n = items[k[1]].node
        return (0 if n.is_stream else 1, n.label.lower(), k[1])
    order = {L: sorted(layers[L], key=initial) for L in range(nlayers)}
    key_layer = {}
    for L, ks in order.items():
        for k in ks:
            key_layer[k] = L
    inter = defaultdict(list)     # upper layer index -> list of segments
    for s in segs:
        inter[key_layer[s[0]]].append(s)

    def coords(o):
        """vertical position of every slot (stacked, used for ordering/crossings)."""
        pos = {}
        for L, ks in o.items():
            y = 0.0
            for k in ks:
                pos[k] = y
                y += height(k) + GAP_Y
        return pos

    def crossings(o):
        pos = coords(o)
        total = 0
        for L, ss in inter.items():
            pts = sorted(((pos[a] + port_y(a, pa), pos[b] + port_y(b, pb)) for a, b, pa, pb in ss))
            # Two cables cross when the one that starts higher ends lower. In the order of their starts, that is each earlier
            # cable that ends below this one. A sorted list of the ends so far counts those without comparing each pair.
            ends = []
            for _start, end in pts:
                total += len(ends) - bisect.bisect_right(ends, end)
                bisect.insort(ends, end)
        return total

    def sweep(o, down=True):
        pos = coords(o)
        rng = range(1, nlayers) if down else range(nlayers - 2, -1, -1)
        for L in rng:
            bary = {}
            for k in o[L]:
                vals = []
                for a, b, pa, pb in segs:
                    if down and b == k and key_layer[a] == L - 1:
                        vals.append(pos[a] + port_y(a, pa))
                    elif not down and a == k and key_layer[b] == L + 1:
                        vals.append(pos[b] + port_y(b, pb))
                bary[k] = sum(vals) / len(vals) if vals else None
            # keep boxes without neighbours where they are
            cur = o[L]
            fixed = {k: i for i, k in enumerate(cur)}
            o[L] = sorted(cur, key=lambda k: (bary[k] if bary[k] is not None
                                              else pos[k], fixed[k]))
            pos = coords(o)
        return o

    def transpose(o):
        improved = True
        rounds = 0
        best = crossings(o)
        while improved and rounds < 6:
            improved = False
            rounds += 1
            for L in range(nlayers):
                for i in range(len(o[L]) - 1):
                    o[L][i], o[L][i + 1] = o[L][i + 1], o[L][i]
                    c = crossings(o)
                    if c < best:
                        best, improved = c, True
                    else:
                        o[L][i], o[L][i + 1] = o[L][i + 1], o[L][i]
        return o, best

    before = geometric_crossings({v: (items[v].pos().x(), items[v].pos().y()) for v in ids}, items, pedges)

    best = {L: list(ks) for L, ks in order.items()}
    best_c = crossings(best)
    o = {L: list(ks) for L, ks in order.items()}
    for it in range(12):
        o = sweep(o, down=(it % 2 == 0))
        c = crossings(o)
        if c < best_c:
            best, best_c = {L: list(ks) for L, ks in o.items()}, c
        if best_c == 0:
            break
    if best_c and len(segs) < 400:
        best, best_c = transpose(best)

    # ---- vertical placement: pull towards neighbours, no overlap
    pos = coords(best)
    for _ in range(4):
        for L in range(nlayers):
            ks = best[L]
            want = {}
            for k in ks:
                vals = []
                for a, b, pa, pb in segs:
                    if b == k:
                        vals.append(pos[a] + port_y(a, pa) - port_y(b, pb))
                    elif a == k:
                        vals.append(pos[b] + port_y(b, pb) - port_y(a, pa))
                want[k] = sum(vals) / len(vals) if vals else pos[k]
            # forward pass: keep order and spacing
            y = None
            new = {}
            for k in ks:
                t = want[k]
                if y is not None and t < y:
                    t = y
                new[k] = t
                y = t + height(k) + GAP_Y
            # backward pass: pull up boxes that were pushed down too far
            y = None
            for k in reversed(ks):
                if y is not None and new[k] + height(k) + GAP_Y > y:
                    new[k] = y - height(k) - GAP_Y
                y = new[k]
            # forward again to guarantee no overlap
            y = None
            for k in ks:
                if y is not None and new[k] < y:
                    new[k] = y
                y = new[k] + height(k) + GAP_Y
            pos.update(new)

    out = {}
    for L, ks in best.items():
        for k in ks:
            if k[0] == "n":
                out[k[1]] = (L * (W + GAP_X), pos[k])
    if square:
        out = squarify(out, best, items, W, target)
    # move boxes that sit on top of cables to a free spot in their own column(s)
    cols = defaultdict(set)
    for v, (x, _) in out.items():
        cols[layer[v]].add(round(x))
    all_x = sorted({x for xs in cols.values() for x in xs})
    allowed = {v: (all_x if v not in connected else sorted(cols[layer[v]])) for v in out}
    LAST["covered_before"] = covered_cables(out, items, pedges, W)
    if tidy:
        out = declutter(out, items, pedges, allowed, W, seconds=seconds)
    LAST["covered_after"] = covered_cables(out, items, pedges, W)
    # centre on the origin
    if out:
        xs = [x for x, _ in out.values()]
        ys = [y for _, y in out.values()]
        ye = [out[v][1] + items[v].height for v in out]
        cx = (min(xs) + max(xs) + W) / 2
        cy = (min(ys) + max(ye)) / 2
        out = {v: (x - cx, y - cy) for v, (x, y) in out.items()}
    after = geometric_crossings({v: out[v] for v in ids}, items, pedges)
    return out, before, after


SUB_GAP = 50       # gap between the sub-columns of one split column


def _aspect_cost(width, height, target=1.0):
    """How far width:height is from the wanted shape (target = width / height)."""
    import math
    return abs(math.log(max(width, 1.0) / max(height, 1.0)) - math.log(max(target, 0.05)))


def squarify(out, order, items, W, target=1.0):
    """Split tall columns into 2, 3 … sub-columns so the whole drawing's
    width:height comes as close as possible to `target` (the window's shape).  Boxes keep their crossing-minimised order:
    each sub-column takes the next run of boxes, top to bottom.  Returns the
    layered positions unchanged if splitting doesn't make it squarer."""
    cols = []                      # per layer: list of (node_id, height) in order
    for L in sorted(order):
        col = [(k[1], items[k[1]].height) for k in order[L] if k[0] == "n" and k[1] in out]
        if col:
            cols.append(col)
    if not cols:
        return out

    def col_height(col):
        return sum(h for _, h in col) + GAP_Y * (len(col) - 1)

    def split(col, limit):
        """Greedy: fill a sub-column until adding the next box would pass limit."""
        subs, cur, hcur = [], [], 0.0
        for nid, h in col:
            add = h if not cur else h + GAP_Y
            if cur and hcur + add > limit:
                subs.append(cur)
                cur, hcur = [], 0.0
                add = h
            cur.append((nid, h))
            hcur += add
        if cur:
            subs.append(cur)
        return subs

    def measure(limit):
        layout = [split(c, limit) for c in cols]
        n_sub = sum(len(s) for s in layout)
        width = n_sub * W + (n_sub - len(layout)) * SUB_GAP + (len(layout) - 1) * GAP_X
        height = max(col_height(sub) for subs in layout for sub in subs)
        return layout, width, height

    # current (unsplit) drawing
    xs = [x for x, _ in out.values()]
    ys = [y for _, y in out.values()]
    ye = [out[v][1] + items[v].height for v in out]
    best_cost = _aspect_cost(max(xs) - min(xs) + W, max(ye) - min(ys), target)
    tallest = max(col_height(c) for c in cols)
    tallest_box = max(h for c in cols for _, h in c)
    best_layout = None
    # try every useful height limit, from the tallest column down to one box
    limit = tallest
    while limit >= tallest_box:
        layout, width, height = measure(limit)
        cost = _aspect_cost(width, height, target)
        if cost < best_cost - 1e-6:
            best_cost, best_layout = cost, layout
        limit = min(limit * 0.92, height - 1)
    if best_layout is None:
        return out

    # place: sub-columns side by side, each centred vertically
    res = {}
    x = 0.0
    tallest_sub = max(col_height(sub) for subs in best_layout for sub in subs)
    for subs in best_layout:
        for j, sub in enumerate(subs):
            y = (tallest_sub - col_height(sub)) / 2
            for nid, h in sub:
                res[nid] = (x, y)
                y += h + GAP_Y
            x += W + (SUB_GAP if j < len(subs) - 1 else 0)
        x += GAP_X
    return res


LAST = {"covered_before": 0, "covered_after": 0}
SAMPLES = 24


def _cable_points(pos, items, e, W=230):
    """Points along a cable, drawn the way the graph draws it (cubic, horizontal tangents)."""
    u, v, op, ip = e
    x1, y1 = pos[u][0] + W, pos[u][1] + _port_offset(items[u], op)
    x2, y2 = pos[v][0], pos[v][1] + _port_offset(items[v], ip)
    dx = max(60.0, abs(x2 - x1) * 0.5)
    c1x, c2x = x1 + dx, x2 - dx
    pts = []
    for i in range(1, SAMPLES):
        t = i / SAMPLES
        m = 1 - t
        x = m * m * m * x1 + 3 * m * m * t * c1x + 3 * m * t * t * c2x + t * t * t * x2
        y = m * m * m * y1 + 3 * m * m * t * y1 + 3 * m * t * t * y2 + t * t * t * y2
        pts.append((x, y))
    return pts


def _box_hits(pts, x, y, w, h, pad=4):
    x0, y0, x1, y1 = x - pad, y - pad, x + w + pad, y + h + pad
    return any(x0 < px < x1 and y0 < py < y1 for px, py in pts)


def covered_cables(pos, items, pedges, W=230):
    """How many (cable, box) pairs have the cable running underneath the box."""
    n = 0
    for e in pedges:
        if e[0] not in pos or e[1] not in pos:
            continue
        pts = _cable_points(pos, items, e, W)
        for b, (x, y) in pos.items():
            if b != e[0] and b != e[1] and _box_hits(pts, x, y, W, items[b].height):
                n += 1
    return n


def _orient(a, b, c):
    """On which side of the line a-b the point c lies: 1, -1, or 0 when it is on the line."""
    v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return (v > 1e-9) - (v < -1e-9)


def _cross(s, t):
    """Whether two straight cables, each ((x1, y1), (x2, y2)), cross. Cables that share a port never do."""
    p1, p2 = s
    q1, q2 = t
    if p1 == q1 or p2 == q2 or p1 == q2 or p2 == q1:
        return False
    return _orient(p1, p2, q1) * _orient(p1, p2, q2) < 0 and _orient(q1, q2, p1) * _orient(q1, q2, p2) < 0


def declutter(pos, items, pedges, allowed, W=230, passes=4, seconds=None):
    """Greedy: move each box that covers a cable (or whose cables are covered) to the
    nearest spot in one of its allowed columns where fewer cables are hidden.
    Never creates overlaps; ties are broken by fewer crossings, then by distance.

    This part was rewritten for virtual-virtman. It gives the same places as Patchwire 2.2.0's, which worked out every cable again for each
    place it tried: with 40 boxes that held the window still for 9 seconds, and a desktop such as GNOME fades a window that doesn't answer.
    Now a cable is worked out once for each place of its two boxes, and a cable whose frame doesn't touch a box isn't looked at point by point.

    seconds: stop after this long and keep what is better so far. Every step is an improvement by itself, so stopping early is safe."""
    pos = dict(pos)
    edges = [e for e in pedges if e[0] in pos and e[1] in pos]
    if not edges:
        return pos
    until = None if seconds is None else time.monotonic() + seconds
    height = {b: items[b].height for b in pos}
    own = defaultdict(list)         # box: the numbers of its cables
    for i, e in enumerate(edges):
        own[e[0]].append(i)
        own[e[1]].append(i)
    others = {b: [i for i in range(len(edges)) if i not in set(own[b])] for b in pos}
    known = {}                      # (cable, place of its first box, place of its second): see cable()

    def cable(i):
        """(points, left, top, right, bottom) of a cable as the boxes stand in pos now."""
        u, v = edges[i][0], edges[i][1]
        key = (i, pos[u], pos[v])
        got = known.get(key)
        if got is None:
            pts = _cable_points(pos, items, edges[i], W)
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            got = known[key] = (pts, min(xs), min(ys), max(xs), max(ys))
        return got

    def hidden(c, x, y, h, pad=4):
        """Whether the box at x, y hides the cable. The frame around the cable settles most cases without its points."""
        pts, left, top, right, bottom = c
        x0, y0, x1, y1 = x - pad, y - pad, x + W + pad, y + h + pad
        if right <= x0 or left >= x1 or bottom <= y0 or top >= y1:
            return False
        for px, py in pts:
            if x0 < px < x1 and y0 < py < y1:
                return True
        return False

    def involving(b, p, most=None):
        """Covered pairs that involve box b (its own cables, or b on top of others). Stops counting above `most`, where the place is lost."""
        saved = pos[b]
        pos[b] = p
        n = 0
        x, y = p
        h = height[b]
        for i in others[b]:
            if hidden(cable(i), x, y, h):
                n += 1
        for i in own[b]:
            if most is not None and n > most:
                break
            c = cable(i)
            u, v = edges[i][0], edges[i][1]
            for o, (ox, oy) in pos.items():
                if o != u and o != v and hidden(c, ox, oy, height[o]):
                    n += 1
        pos[b] = saved
        return n

    offs = [(_port_offset(items[u], op), _port_offset(items[v], ip)) for u, v, op, ip in edges]

    def line(i):
        """A cable as a straight line from port to port, for counting crossings."""
        u, v = edges[i][0], edges[i][1]
        return (pos[u][0] + W, pos[u][1] + offs[i][0]), (pos[v][0], pos[v][1] + offs[i][1])

    def crosses(b, p):
        """Crossings that involve a cable of box b."""
        saved = pos[b]
        pos[b] = p
        mine = [line(i) for i in own[b]]
        rest = [line(i) for i in others[b]]
        pos[b] = saved
        return sum(_cross(s, t) for k, s in enumerate(mine) for t in mine[k + 1:]) + sum(_cross(s, t) for s in mine for t in rest)

    def free(b, x, y):
        h = height[b]
        g = GAP_Y - 1
        for o, (ox, oy) in pos.items():
            if o != b and x < ox + W + g and ox < x + W + g and y < oy + height[o] + g and \
                    oy < y + h + g:
                return False
        return True

    for _ in range(passes):
        changed = False
        order = sorted(pos, key=lambda b: -involving(b, pos[b]))
        for b in order:
            if until is not None and time.monotonic() > until:
                return pos
            cur = involving(b, pos[b])
            if cur == 0:
                continue
            h = height[b]
            bx, by = pos[b]
            cands = set()
            for x in allowed.get(b, [round(bx)]):
                col = [(oy, height[o]) for o, (ox, oy) in pos.items() if o != b and round(ox) == x]
                ys = {by}
                for oy, oh in col:
                    ys.update((oy - h - GAP_Y, oy + oh + GAP_Y))
                for i in range(len(edges)):   # just above / below each cable end in this column
                    for (cx, cy) in cable(i)[0][::4]:
                        if x - 10 < cx < x + W + 10:
                            ys.update((cy - h - 10, cy + 10))
                for y in ys:
                    cands.add((float(x), float(y)))
            best, best_key = None, (cur, crosses(b, pos[b]), 0.0)
            for (x, y) in sorted(cands, key=lambda c: (c[0] - bx) ** 2 + (c[1] - by) ** 2)[:160]:
                if until is not None and time.monotonic() > until:
                    break               # the best place found so far is still used below
                if (x, y) == (bx, by) or not free(b, x, y):
                    continue
                n = involving(b, (x, y), best_key[0])
                if n > best_key[0]:
                    continue
                key = (n, crosses(b, (x, y)), ((x - bx) ** 2 + (y - by) ** 2) ** 0.5)
                if key < best_key and (n < cur or key[1] < best_key[1]):
                    best, best_key = (x, y), key
            if best is not None:
                pos[b] = best
                changed = True
        if not changed:
            break
    return pos


def geometric_crossings(pos, items, pedges, W=230):
    """Count pairs of cables whose straight port-to-port lines cross."""
    segs = []
    for u, v, op, ip in pedges:
        if u not in pos or v not in pos:
            continue
        x1, y1 = pos[u][0] + W, pos[u][1] + _port_offset(items[u], op)
        x2, y2 = pos[v][0], pos[v][1] + _port_offset(items[v], ip)
        segs.append(((x1, y1), (x2, y2)))

    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return (v > 1e-9) - (v < -1e-9)
    n = 0
    for i in range(len(segs)):
        p1, p2 = segs[i]
        for j in range(i + 1, len(segs)):
            q1, q2 = segs[j]
            if p1 == q1 or p2 == q2 or p1 == q2 or p2 == q1:
                continue          # cables sharing a port never "cross"
            if orient(p1, p2, q1) * orient(p1, p2, q2) < 0 and orient(q1, q2, p1) * orient(q1, q2, p2) < 0:
                n += 1
    return n
