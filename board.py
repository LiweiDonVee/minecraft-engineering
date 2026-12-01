"""Physical fixture for Java 1.20.1. Coordinates and propagation directions are local."""

from dataclasses import dataclass, field


FACING = {(1, 0): "west", (-1, 0): "east", (0, 1): "north", (0, -1): "south"}
PORTS = ("a", "b", "sample", "reset")
MANUAL_PORTS = {"a": (2, 20), "b": (2, 40), "sample": (2, 5), "reset": (52, 9)}
JACKS = {"a": (5, 20), "b": (5, 40), "sample": (5, 5), "reset": (51, 9)}


def walk(*corners):
    """Expand the ordered corners of a rectilinear path."""
    points = [corners[0]]
    for x, z in corners[1:]:
        sx, sz = points[-1]
        if x != sx and z != sz:
            raise ValueError(f"Non-rectilinear path {points[-1]} to {(x, z)}")
        dx = (x > sx) - (x < sx)
        dz = (z > sz) - (z < sz)
        points.extend((sx + dx * index, sz + dz * index)
                      for index in range(1, abs(x - sx) + abs(z - sz) + 1))
    return points


def xyz(point, level=1):
    return point[0], level, point[1]


@dataclass
class Board:
    blocks: dict = field(default_factory=dict)
    probes: dict = field(default_factory=dict)
    containers: dict = field(default_factory=dict)

    def put(self, position, block, **states):
        spec = {"pos": position, "block": f"minecraft:{block}", "states": states}
        previous = self.blocks.get(position)
        if previous and previous != spec:
            raise ValueError(f"Collision at {position}: {previous['block']} and {spec['block']}")
        self.blocks[position] = spec

    def supported(self, point, block, level=1, **states):
        self.put(xyz(point, level - 1), "stone")
        self.put(xyz(point, level), block, **states)

    def diode(self, point, direction, block="repeater"):
        self.supported(point, block, facing=FACING[direction])

    def trace(self, points, repeaters=(), heights=None):
        heights = heights or {}
        for index, point in enumerate(points):
            if point in repeaters:
                before = points[index - 1]
                after = points[index + 1]
                dx, dz = point[0] - before[0], point[1] - before[1]
                if after != (point[0] + dx, point[1] + dz):
                    raise ValueError(f"Repeater must sit on a straight section: {point}")
                self.diode(point, (dx, dz))
            else:
                self.supported(point, "redstone_wire", level=heights.get(point, 1))

    def inverter(self, x, z):
        self.diode((x + 1, z), (1, 0))
        self.put((x + 2, 1, z), "stone")
        self.put((x + 3, 1, z), "redstone_wall_torch", facing="east")
        self.probe(f"not_{z}", (x + 3, z), "lit")

    def or_gate(self, x, z, taps):
        for index, direction in enumerate(taps):
            self.diode((x + index * 3, z - direction), (0, direction))
        end = x + (len(taps) - 1) * 3 + 1
        self.trace(walk((x, z), (end, z)))
        self.diode((end + 1, z), (1, 0))

    def probe(self, name, point, prop, level=1):
        self.probes[name] = {"pos": xyz(point, level), "property": prop}

    def container(self, name, point, block, level=1, **states):
        position = xyz(point, level)
        self.containers[name] = position
        self.put(position, block, **states)

    def fixture(self, name, ports, scenario):
        # All supports are installed before the redstone bodies.
        blocks = sorted(self.blocks.values(), key=lambda item: (
            item["block"] != "minecraft:stone", item["pos"][1], item["pos"][2], item["pos"][0]))
        return {"name": name, **scenario, "blocks": blocks,
                "inputs": {name: xyz(point) for name, point in ports.items()},
                "probes": self.probes, "containers": self.containers}


def flyover(x, z):
    """A dust staircase passing over a perpendicular level-one circuit."""
    return {(x - 5 + index, z): y
            for index, y in enumerate((1, 2, 3, 4, 4, 4, 4, 4, 3, 2, 1))}


def logic_board():
    board = Board()
    for z in (5, 20, 40):
        board.inverter(5, z)
    board.or_gate(20, 15, (1, -1))
    board.or_gate(20, 34, (1, -1, 1))

    # SAMPLE inverse, split at (14,5).
    board.trace(walk((9, 5), (20, 5), (20, 13)), repeaters=((20, 8),))
    board.trace(walk((14, 5), (14, 30), (20, 30), (20, 32)),
                repeaters=((14, 13), (14, 24), (17, 30)))
    # Inverted A to lock A, direct A to lock B priority veto, inverted B to lock B.
    board.trace(walk((9, 20), (23, 20), (23, 17)),
                repeaters=((20, 20),), heights=flyover(14, 20))
    board.trace(walk((5, 20), (5, 27), (26, 27), (26, 32)),
                repeaters=((5, 24), (8, 27), (20, 27)), heights=flyover(14, 27))
    board.trace(walk((9, 40), (23, 40), (23, 36)), repeaters=((18, 40),))

    # Lock distribution, one inlet repeater and stone driver per collector.
    board.trace(walk((26, 15), (44, 15), (44, 22)), repeaters=((38, 15),))
    board.trace(walk((29, 34), (45, 34), (45, 28)), repeaters=((38, 34),))
    board.diode((44, 23), (0, 1))
    board.put((44, 1, 24), "stone")
    board.diode((45, 27), (0, -1))
    board.put((45, 1, 26), "stone")
    board.probe("lock_a_feed", (44, 22), "power")
    board.probe("lock_b_feed", (45, 28), "power")

    # RESET drives each output dropper through an isolated stone block.
    board.trace(walk((51, 9), (49, 9), (49, 25)), repeaters=((49, 16),))
    board.trace(walk((49, 19), (39, 19), (39, 25), (40, 25)),
                repeaters=((39, 20),), heights=flyover(44, 19))
    board.diode((41, 25), (1, 0))
    board.put((42, 1, 25), "stone")
    board.diode((48, 25), (-1, 0))
    board.put((47, 1, 25), "stone")
    board.probe("reset_a_driver", (41, 25), "powered")
    board.probe("reset_b_driver", (48, 25), "powered")

    # One paper token in the joined chest, collected by the selected side.
    # The adapters insert the token after observing both bottom hoppers locked.
    board.container("bank_left", (44, 25), "chest", level=2, facing="north", type="left")
    board.container("bank_right", (45, 25), "chest", level=2, facing="north", type="right")
    board.container("collect_a", (44, 25), "hopper", facing="west")
    board.container("collect_b", (45, 25), "hopper", facing="east")
    board.container("grant_a", (43, 25), "dropper", facing="up")
    board.container("grant_b", (46, 25), "dropper", facing="up")
    board.container("return_a", (43, 25), "hopper", level=2, facing="east")
    board.container("return_b", (46, 25), "hopper", level=2, facing="west")
    board.probe("unlock_a", (44, 25), "enabled")
    board.probe("unlock_b", (45, 25), "enabled")
    board.probe("x_bank_left", (44, 25), "type", level=2)
    board.probe("x_bank_right", (45, 25), "type", level=2)

    board.diode((43, 26), (0, 1), block="comparator")
    board.diode((43, 27), (0, 1))
    board.supported((43, 28), "redstone_wire")
    board.diode((46, 24), (0, -1), block="comparator")
    board.diode((46, 23), (0, -1))
    board.supported((46, 22), "redstone_wire")
    board.probe("output_a", (43, 27), "powered")
    board.probe("output_b", (46, 23), "powered")
    return board


def manual_routes():
    return {name: walk(MANUAL_PORTS[name], JACKS[name]) for name in PORTS}


def realize(routes):
    board = logic_board()
    for name, points in routes.items():
        board.supported(points[0], "air")
        board.trace(points[1:])
        board.probe(f"jack_{name}", JACKS[name], "power")
    return board
