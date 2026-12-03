"""Rebuild labels.npz offline from the matching Xenova CLIP tokenizer and text encoder.

Run with the path to a directory containing tokenizer.json and text_model_quantized.onnx.
Only rebuilding embeddings needs tokenizers==0.21.4. Production loads the saved vectors.
"""

import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


LABELS = {
    "pothole": ["a pothole in an asphalt road", "broken pavement with deep holes and cracks in the street"],
    "garbage": ["a pile of garbage and litter dumped beside a road", "an overflowing public trash bin surrounded by waste"],
    "streetlight": ["a street light fixture on a pole beside a road", "a broken street lamp or damaged lamp post"],
    "water_leak": ["water leaking from a burst pipe onto a street", "water gushing from a broken water main", "an overflowing sewer flooding a road"],
    "other": ["an open manhole or damaged storm drain cover", "a damaged public sign", "a fallen tree blocking a public path"],
    "unrelated": ["a selfie or portrait of a person indoors", "a pet cat or dog", "a computer screen, keyboard or phone",
                  "food on a plate", "furniture, clothes or bedding inside a room", "a drawing, screenshot or document",
                  "a clean undamaged street or park with no apparent problem"],
}

# These separate comparisons estimate initial priority only within the selected category.
SEVERITY_PROMPTS = {
    "pothole": ["small shallow cracks at the edge of the pavement", "a pothole in one traffic lane", "a large deep crater obstructing the road"],
    "garbage": ["a few pieces of litter on the pavement", "an overflowing garbage bin beside a street", "a large garbage dump blocking a public road"],
    "streetlight": ["minor cosmetic damage on a standing lamp post", "a damaged street lamp on an upright pole", "a fallen streetlight with exposed cables across the street"],
    "water_leak": ["a small drip from a pipe", "water pooling around a leaking street pipe", "water gushing from a burst main and flooding the road"],
    "other": ["minor cosmetic wear on public infrastructure", "damaged infrastructure partially obstructing a public path", "an open manhole or heavy debris blocking traffic"],
}


def encode(directory):
    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(str(directory / "text_model_quantized.onnx"), options, providers=["CPUExecutionProvider"])
    groups = {**LABELS, **{f"severity_{name}": prompts for name, prompts in SEVERITY_PROMPTS.items()}}
    vectors = {}
    for name, prompts in groups.items():
        rows = []
        for prompt in prompts:
            ids = np.asarray([tokenizer.encode("a photo of " + prompt).ids], dtype=np.int64)
            vector = session.run(["text_embeds"], {"input_ids": ids})[0][0]
            rows.append(vector / np.linalg.norm(vector))
        vectors[name] = np.stack(rows)
    np.savez_compressed(Path(__file__).with_name("labels.npz"), **vectors)


if __name__ == "__main__":
    encode(Path(sys.argv[1]))
