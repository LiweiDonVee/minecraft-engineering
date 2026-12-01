"""Bounded synthesis of isolated planar signal ingress for the fixed arbiter core."""

from collections import deque

from board import JACKS, PORTS, logic_board, realize, xyz


OFFSETS = ((-1, 0), (0, -1), (0, 1), (1, 0))
COMPONENTS = {"minecraft:redstone_wire", "minecraft:repeater", "minecraft:comparator",
              "minecraft:redstone_wall_torch"}
CORE_NEIGHBORS = {"a": {(5, 21), (6, 20)}, "b": {(6, 40)},
                  "sample": {(6, 5)}, "reset": {(50, 9)}}


def neighbors(point):
    x, z = point
    return ((x + dx, z + dz) for dx, dz in OFFSETS)


def allowed_cells(spec, name, core):
    corridor = spec["corridors"][name]
    x0, x1 = corridor["x"]
    z0, z1 = corridor["z"]
    keepout = set(map(tuple, spec["keepout"]))
    allowed = set()
    jack = JACKS[name]
    for x in range(x0, x1 + 1):
        for z in range(z0, z1 + 1):
            candidate = (x, z)
            block = core.get(xyz(candidate))
            if candidate in keepout or (block and candidate != jack):
                continue
            contacts = CORE_NEIGHBORS[name] if candidate == jack else {jack}
            if any(core.get(xyz(other), {}).get("block") in COMPONENTS
                   and other not in contacts for other in neighbors(candidate)):
                continue
            allowed.add(candidate)
    return allowed


def bounded_paths(cells, start, finish, limit):
    if start not in cells or finish not in cells:
        return [], 0
    waiting = deque([(start,)])
    found = []
    examined = 0
    while waiting:
        path = waiting.popleft()
        examined += 1
        current = path[-1]
        if current == finish:
            found.append(path)
            continue
        if len(path) - 1 == limit:
            continue
        for adjacent in neighbors(current):
            if adjacent not in cells or adjacent in path:
                continue
            if any(other in path[:-1] for other in neighbors(adjacent)):
                continue
            minimum_remaining = abs(adjacent[0] - finish[0]) + abs(adjacent[1] - finish[1])
            if len(path) + minimum_remaining <= limit:
                waiting.append((*path, adjacent))
    return found, examined


def solve(spec):
    if spec["mode"] != "planar-isolated-ingress" or not 1 <= spec["max_steps"] <= 12:
        raise ValueError("Expected planar-isolated-ingress with 1–12 steps per net")
    core = logic_board().blocks
    paths = {}
    counts = {}
    for net in PORTS:
        paths[net], examined = bounded_paths(
            allowed_cells(spec, net, core), tuple(spec["ports"][net]), JACKS[net], spec["max_steps"])
        counts[net] = {"candidates": len(paths[net]), "partial_paths_examined": examined}

    result = {"status": "UNSAT", "scope": spec, "per_net": counts,
              "objective": "minimum total Manhattan signal steps",
              "rules": ["one unbranched planar route per socket with no repeaters",
                        "route cells and adjacent signal cells are exclusive across nets",
                        "core and keep-out footprint fixed"]}
    if not all(paths.values()):
        result["unroutable_ports"] = [net for net in PORTS if not paths[net]]
        return result

    best = None
    best_cost = float("inf")
    visited = 0
    order = sorted(PORTS, key=lambda net: len(paths[net]))
    min_cost = [sum(len(paths[name][0]) - 1 for name in order[index:])
                for index in range(len(order) + 1)]

    def select(index, chosen, forbidden, cost):
        nonlocal best, best_cost, visited
        visited += 1
        if cost + min_cost[index] >= best_cost:
            return
        if index == len(order):
            best, best_cost = dict(chosen), cost
            return
        net = order[index]
        for path in paths[net]:
            next_cost = cost + len(path) - 1
            if next_cost + min_cost[index + 1] >= best_cost:
                break
            if forbidden.isdisjoint(path):
                halo = {other for cell in path for other in neighbors(cell)}
                select(index + 1, {**chosen, net: path}, forbidden | set(path) | halo, next_cost)

    select(0, {}, set(), 0)
    result["assignments_examined"] = visited
    if best is not None:
        result.update(status="SAT", routes={name: best[name] for name in PORTS}, total_steps=best_cost)
    return result


def realize_solution(solution):
    if solution["status"] != "SAT":
        raise ValueError("Cannot realize an infeasible layout")
    routes = {name: [tuple(point) for point in route] for name, route in solution["routes"].items()}
    board = realize(routes)
    for point in solution["scope"]["keepout"]:
        board.put(xyz(point), "glass")
    return board
