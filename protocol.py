"""Stimulus and requirements for the first slice. One unit is one game tick."""

PERIOD = 270
SAMPLE_AT = 24
RESET_AT = 200
DEADLINE = 38
CASES = (("idle", (False, False), (0, 0)),
         ("only_a", (True, False), (1, 0)),
         ("only_b", (False, True), (0, 1)),
         ("tie_a", (True, True), (1, 0)))


def schedule():
    writes = []
    for index, (_, request, winner) in enumerate(CASES):
        base = index * PERIOD
        timeline = {
            0: {"a": request[0], "b": request[1]},
            SAMPLE_AT: {"sample": True},
            64: {"sample": False},
            90: {"a": False, "b": False},
            110: {"a": bool(winner[1]), "b": bool(winner[0])},
            134: {"sample": True},
            174: {"sample": False},
            194: {"a": False, "b": False},
            RESET_AT: {"reset": True},
            240: {"reset": False},
        }
        writes.extend({"tick": base + tick, "values": values} for tick, values in timeline.items())
    return {"ticks": PERIOD * len(CASES), "stimuli": writes}


def output(sample):
    return tuple(int(sample["probes"][f"output_{port}"] == "true") for port in ("a", "b"))


def check_contract(fixture, samples):
    errors = []
    stimulus = {row["tick"]: row["values"] for row in fixture["stimuli"]}
    driven = dict.fromkeys(("a", "b", "sample", "reset"), False)
    got_winner = False
    cleared = False

    def error(tick, reason, **details):
        errors.append({"tick": tick, "requirement": reason, **details})

    if len(samples) != fixture["ticks"] + 1:
        error(None, "sample_count", actual=len(samples), expected=fixture["ticks"] + 1)
    for tick, observed in enumerate(samples):
        if observed["tick"] != tick:
            error(tick, "sample_index", actual=observed["tick"])
        if tick and observed["worldTick"] != samples[tick - 1]["worldTick"] + 1:
            error(tick, "game_tick_contiguity")
        if observed["inputs"] != driven:
            error(tick, "observed_stimulus", actual=observed["inputs"], expected=dict(driven))
        driven.update(stimulus.get(tick, {}))
        scores = observed["tokens"]
        if set(scores) != set(fixture["containers"]) or sum(scores.values()) != 1 or min(scores.values()) < 0:
            error(tick, "token_conservation", tokens=scores)
        if any(observed["probes"].get(f"output_{port}") not in {"false", "true"} for port in "ab"):
            error(tick, "physical_output_present")
        measured = output(observed)
        if sum(measured) > 1:
            error(tick, "mutual_exclusion", observed=measured)

        segment, local = divmod(tick, PERIOD)
        if segment >= len(CASES):
            if measured != (0, 0):
                error(tick, "terminal_idle", observed=measured)
            continue
        winner = CASES[segment][2]
        if local == 0:
            got_winner = cleared = False
        if local <= SAMPLE_AT or winner == (0, 0):
            if measured != (0, 0):
                error(tick, "idle", observed=measured)
        elif local <= RESET_AT:
            accepted = (winner,) if got_winner or local >= SAMPLE_AT + DEADLINE else ((0, 0), winner)
            if measured not in accepted:
                error(tick, "grant_or_hold", observed=measured, allowed=accepted)
            got_winner = got_winner or measured == winner
        else:
            accepted = ((0, 0),) if cleared or local >= RESET_AT + DEADLINE else ((0, 0), winner)
            if measured not in accepted:
                error(tick, "reset", observed=measured, allowed=accepted)
            cleared = cleared or measured == (0, 0)
    return errors
