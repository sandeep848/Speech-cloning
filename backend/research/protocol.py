"""The versioned German study design. Study stimuli stay on the research host."""

from dataclasses import asdict, dataclass
from itertools import product

PROTOCOL = "voice-city-de-v1"
MODELS = ("qwen3", "cosyvoice3", "xtts-v2")
SEEDS = (1234, 9012, 5678)
TEXTS = tuple(f"S{i}" for i in range(1, 6))
PITCH = {f"pitch_a{value:03d}": value / 100 for value in range(70, 131, 10)}
LENGTHS = ("ref_5s", "ref_10s", "ref_15s")
# Each column is a controlled change from X0 or Q0 within the model.
GRID = {
    "xtts-v2": [
        (0.35, 0.8, 30, 5.0),
        (0.65, 0.8, 30, 5.0),
        (0.35, 0.95, 30, 5.0),
        (0.35, 0.8, 50, 5.0),
        (0.35, 0.8, 30, 2.0),
        (0.65, 0.95, 30, 5.0),
        (0.65, 0.95, 50, 5.0),
    ],
    "qwen3": [
        (0.9, 1.0, 50, 1.05),
        (0.6, 1.0, 50, 1.05),
        (0.9, 0.8, 50, 1.05),
        (0.9, 1.0, 20, 1.05),
        (0.9, 1.0, 50, 1.0),
        (0.6, 0.8, 50, 1.05),
        (0.6, 0.8, 20, 1.05),
    ],
}
CONDITIONING = {
    "max_ref_length": 30,
    "gpt_cond_len": 30,
    "gpt_cond_chunk_len": 6,
    "sound_norm_refs": False,
}
STAGES = (1, 2, 3, 4)
NOTES = {
    1: "Unedited and PSOLA alpha 1.00 are separate controls. Compare pitch edits with alpha 1.00.",
    2: "Duration and passage can vary together. Do not infer a pure duration effect.",
    3: "Different references and model-specific decoding. Compare only within model against X0 or Q0.",
    4: "Held-out speakers and prompts. Compare development baseline against the frozen selected setting.",
}


@dataclass(frozen=True)
class Case:
    stage: int
    model: str
    text: str
    seed: int
    condition: str
    reference: str
    baseline: str
    speaker: str = "development"

    def record(self):
        return {**asdict(self), "decoding": decoding(self.model, self.condition)}


def decoding(model, condition):
    if model not in MODELS:
        raise ValueError("Unknown model")
    experimental = condition.startswith(("X", "Q"))
    if not experimental and model != "xtts-v2":
        return {}
    if experimental and condition not in choices(model):
        raise ValueError("Unsupported decoding configuration")
    values = GRID[model][int(condition[1:]) if experimental else 0]
    params = dict(zip(("temperature", "top_p", "top_k", "repetition_penalty"), values))
    if model == "xtts-v2":
        params.update(length_penalty=1.0, enable_text_splitting=False)
    else:
        params.update(
            subtalker_dosample=True,
            subtalker_temperature=0.9,
            subtalker_top_p=1.0,
            subtalker_top_k=50,
            max_new_tokens=8192,
        )
    if experimental:
        params["do_sample"] = True
    return params


def choices(model):
    prefix = {"qwen3": "Q", "xtts-v2": "X"}.get(model)
    return [f"{prefix}{i}" for i in range(7)] if prefix else []


def cases(stages=(1, 2, 3), *, speakers=(), held_texts=(), selected=None):
    if len(set(stages)) != len(stages) or not stages or set(stages) - set(STAGES):
        raise ValueError("Choose distinct stages 1 through 4")
    for stage in stages:
        for model in MODELS:
            if stage == 4:
                if not speakers or not held_texts or not selected:
                    raise ValueError(
                        "Stage 4 requires held-out speakers, prompts and a frozen selection"
                    )
                if model in GRID:
                    baseline = choices(model)[0]
                    chosen = selected.get(model)
                    if chosen not in choices(model):
                        raise ValueError(f"Freeze a valid winner for {model}")
                    levels = list(dict.fromkeys([baseline, chosen]))
                else:
                    baseline = "default"
                    levels = [baseline]
                for speaker, text, seed, condition in product(
                    speakers, held_texts, SEEDS, levels
                ):
                    yield Case(
                        4, model, text, seed, condition, speaker, baseline, speaker
                    )
                continue
            if stage == 1:
                levels = ["unedited", *PITCH]
                baseline = "pitch_a100"
            elif stage == 2:
                levels = LENGTHS
                baseline = LENGTHS[0]
            else:
                levels = choices(model)
                if not levels:
                    continue
                baseline = levels[0]
            for text, seed, condition in product(TEXTS, SEEDS, levels):
                reference = condition
                if stage == 3:
                    reference = "ref_5s" if model == "xtts-v2" else "ref_15s"
                yield Case(stage, model, text, seed, condition, reference, baseline)
