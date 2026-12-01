"""Discrete game-tick model of the physically realized arbiter."""

import json
from pathlib import Path

from protocol import output


RULE_PATH = Path(__file__).with_name("rules-java-1.20.1.json")
SIDES = ("a", "b")


def simulate(fixture, rules=None):
    if rules is None:
        rules = json.loads(RULE_PATH.read_text(encoding="utf-8"))
    timeline = {step["tick"]: step["values"] for step in fixture["stimuli"]}
    inputs = dict.fromkeys(fixture["inputs"], False)
    history = {name: [] for name in inputs}
    location = "bank"
    push_at = -1
    return_at = -1
    reset_at = {}
    reset_level = dict.fromkeys(SIDES, False)
    results = []
    grant_history = []

    def signal(name, tick):
        return history[name][tick] if tick >= 0 else False

    def locked(side, tick):
        for path in rules["routes"][f"lock_{side}"]:
            delay = path["repeaters"] * rules["repeater_delay"]
            if path["invert"]:
                delay += rules["torch_delay"]
            if signal(path["port"], tick - delay) != path["invert"]:
                return True
        return False

    for tick in range(fixture["ticks"] + 1):
        held_inputs = dict(inputs)
        inputs.update(timeline.get(tick, {}))
        for name, bit in inputs.items():
            history[name].append(bit)

        unlocked = {side: not locked(side, tick) for side in SIDES}
        if location.startswith("return_") and tick >= return_at:
            location = "bank"
        for side in SIDES:
            delay = rules["routes"]["reset"][side] * rules["repeater_delay"]
            level = signal("reset", tick - delay)
            if level and not reset_level[side]:
                reset_at[side] = tick + rules["dropper_delay"]
            reset_level[side] = level
            if reset_at.get(side) == tick and location == f"grant_{side}":
                residence = rules.get("return_hopper_delay", 0)
                location = f"return_{side}" if residence else "bank"
                return_at = tick + residence

        for side in SIDES:
            if not unlocked[side]:
                continue
            if location == "bank":
                location = f"collect_{side}"
                push_at = tick + rules["hopper_cooldown"]
            elif location == f"collect_{side}" and tick >= push_at:
                location = f"grant_{side}"

        grant_history.append(tuple(int(location == f"grant_{side}") for side in SIDES))
        output_tick = tick - rules["readout_delay"]
        results.append({
            "tick": tick, "inputs": held_inputs, "unlocks": unlocked, "token": location,
            "outputs": grant_history[output_tick] if output_tick >= 0 else (0, 0),
        })
    return results


def compare(model, game):
    differences = {"outputs": [], "inputs": [], "unlocks": [], "token": []}
    pairs = zip(model, game)
    for prediction, sample in pairs:
        raw_tokens = sample["tokens"]
        real_token = next((name for name, count in raw_tokens.items() if count > 0), None)
        if real_token in {"bank_left", "bank_right"}:
            real_token = "bank"
        actual = {"outputs": output(sample), "inputs": sample["inputs"],
                  "unlocks": {side: sample["probes"][f"unlock_{side}"] == "true" for side in SIDES},
                  "token": real_token}
        for channel, rows in differences.items():
            if prediction[channel] != actual[channel]:
                rows.append({"tick": sample["tick"], "predicted": prediction[channel],
                             "observed": actual[channel]})
    return {"compared_ticks": min(len(model), len(game)),
            "lengths_match": len(model) == len(game), "differences": differences}


def changes(values):
    previous = (0, 0)
    transitions = []
    for tick, state in values:
        if state != previous:
            transitions.append({"tick": tick, "state": state})
            previous = state
    return transitions
