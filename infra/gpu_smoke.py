"""GPU runtime smoke test on Modal (M1-INT-07, MASTER_SPEC §12.4).

Run from the repo root (ephemeral app; never `modal deploy` this):

    python -m modal run -m infra.gpu_smoke

Steps: (1) download pinned weights into the Volume on a CPU container; (2) on one
L4, load Qwen3-VL-4B-Instruct in vLLM and answer one image+text prompt with
schema-forced JSON plus one text-only parser-style prompt; (3) on one L4, load
DINOv2 ViT-S/14 and embed the same image. Each GPU step reports versions, GPU
memory, cold load time and warm latency per call. The test image is drawn with
PIL at run time; no media is committed.
"""

from __future__ import annotations

import json
import time

import modal

from infra.images import (
    DINOV2_MODEL,
    DINOV2_REVISION,
    MODELS_DIR,
    QWEN_VL_MODEL,
    QWEN_VL_REVISION,
    gpu_image,
    model_volume,
)

app = modal.App("secondlook-gpu-smoke")
image = gpu_image.add_local_python_source("infra")
volumes = {MODELS_DIR: model_volume}

WARM_CALLS = 3

# Shape of the per-item answer the vision worker will force (MASTER_SPEC §6.1 step 3).
ITEMS_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string"},
                    "detail": {"type": "string"},
                    "location": {"type": "string"},
                },
                "required": ["type", "detail", "location"],
            },
        }
    },
    "required": ["items"],
}

PARSE_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["find_item", "other"]},
        "item": {"type": ["string", "null"]},
    },
    "required": ["intent", "item"],
}


def synthetic_scene_jpeg() -> bytes:
    """A 640x480 drawn scene: wall, floor, a table with a red mug and a set of keys."""
    import io

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (640, 480), (225, 220, 205))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 300, 640, 480], fill=(150, 110, 70))  # wooden floor
    d.rectangle([160, 230, 500, 255], fill=(90, 60, 35))  # table top
    d.rectangle([180, 255, 200, 400], fill=(80, 50, 30))  # legs
    d.rectangle([460, 255, 480, 400], fill=(80, 50, 30))
    d.rectangle([230, 170, 280, 230], fill=(200, 30, 30))  # red mug body
    d.arc([270, 180, 300, 215], start=270, end=90, fill=(200, 30, 30), width=6)  # handle
    d.ellipse([360, 212, 384, 228], outline=(180, 180, 190), width=4)  # key ring
    d.rectangle([380, 217, 430, 223], fill=(190, 190, 200))  # key blade
    d.rectangle([40, 60, 140, 200], fill=(120, 170, 220))  # window
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _gpu_memory() -> dict:
    import subprocess

    out = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=name,driver_version,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    name, driver, used, total = [s.strip() for s in out.split(",")]
    return {"gpu": name, "driver": driver, "used_mib": int(used), "total_mib": int(total)}


@app.function(image=image, volumes=volumes, cpu=4, memory=8192, timeout=1800)
def download_weights() -> dict:
    """CPU container: fetch pinned weights into the Volume so GPU time is not spent on it."""
    from huggingface_hub import snapshot_download

    t0 = time.perf_counter()
    for repo, rev in ((QWEN_VL_MODEL, QWEN_VL_REVISION), (DINOV2_MODEL, DINOV2_REVISION)):
        snapshot_download(repo, revision=rev, allow_patterns=["*.json", "*.safetensors", "*.txt"])
    model_volume.commit()
    return {"download_s": round(time.perf_counter() - t0, 1)}


@app.function(
    image=image,
    volumes=volumes,
    gpu="L4",
    timeout=900,
    max_containers=1,
    env={"HF_HUB_OFFLINE": "1"},
)
def smoke_qwen() -> dict:
    t_start = time.perf_counter()
    import base64

    import torch
    import transformers
    import vllm
    from vllm import LLM, SamplingParams

    t_import = time.perf_counter()
    llm = LLM(
        model=QWEN_VL_MODEL,
        revision=QWEN_VL_REVISION,
        max_model_len=4096,
        gpu_memory_utilization=0.70,  # leave room for DINOv2 if both share one L4
        enforce_eager=True,  # ADR-0001
        limit_mm_per_prompt={"image": 1, "video": 0},
        mm_processor_kwargs={"max_pixels": 640 * 480},
        seed=0,
    )
    t_loaded = time.perf_counter()
    mem_after_load = _gpu_memory()

    def sampling(schema: dict) -> tuple[SamplingParams, str]:
        try:
            from vllm.sampling_params import StructuredOutputsParams

            return (
                SamplingParams(
                    temperature=0,
                    max_tokens=256,
                    structured_outputs=StructuredOutputsParams(json=schema),
                ),
                "structured_outputs",
            )
        except (ImportError, TypeError):
            from vllm.sampling_params import GuidedDecodingParams

            return (
                SamplingParams(
                    temperature=0, max_tokens=256, guided_decoding=GuidedDecodingParams(json=schema)
                ),
                "guided_decoding",
            )

    img_b64 = base64.b64encode(synthetic_scene_jpeg()).decode()
    vision_messages = [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}},
                {
                    "type": "text",
                    "text": (
                        "This is a simple drawing of a room. List every portable item drawn "
                        "in it (for example a mug or keys). For each give its type, a short "
                        "visible detail and the most specific location you can see. "
                        "Answer in JSON."
                    ),
                },
            ],
        }
    ]
    parse_messages = [
        {
            "role": "user",
            "content": (
                'Classify the question and copy the item name. Question: "where did I leave '
                'my keys?" Answer in JSON.'
            ),
        }
    ]
    vision_sp, mode = sampling(ITEMS_SCHEMA)
    parse_sp, _ = sampling(PARSE_SCHEMA)

    def run(messages, sp) -> tuple[float, str, int]:
        t = time.perf_counter()
        out = llm.chat(messages, sp, use_tqdm=False)[0].outputs[0]
        return time.perf_counter() - t, out.text, len(out.token_ids)

    first_s, vision_text, _ = run(vision_messages, vision_sp)
    describe_s, describe_text, describe_tokens = run(
        [
            {
                "role": "user",
                "content": [
                    vision_messages[0]["content"][0],
                    {"type": "text", "text": "Describe this image in one sentence."},
                ],
            }
        ],
        SamplingParams(temperature=0, max_tokens=64),
    )
    vision_warm, parse_warm = [], []
    for _ in range(WARM_CALLS):
        s, vision_text, vision_tokens = run(vision_messages, vision_sp)
        vision_warm.append(round(s, 3))
        s, parse_text, parse_tokens = run(parse_messages, parse_sp)
        parse_warm.append(round(s, 3))

    def valid(text: str) -> bool:
        try:
            json.loads(text)
            return True
        except ValueError:
            return False

    return {
        "model": f"{QWEN_VL_MODEL}@{QWEN_VL_REVISION[:7]}",
        "versions": {
            "vllm": vllm.__version__,
            "torch": torch.__version__,
            "torch_cuda": torch.version.cuda,
            "transformers": transformers.__version__,
        },
        "json_mode": mode,
        "import_s": round(t_import - t_start, 1),
        "engine_load_s": round(t_loaded - t_import, 1),
        "gpu_after_load": mem_after_load,
        "gpu_after_calls": _gpu_memory(),
        "first_vision_call_s": round(first_s, 3),
        "warm_vision_call_s": vision_warm,
        "vision_output_tokens": vision_tokens,
        "vision_output": vision_text,
        "vision_output_valid_json": valid(vision_text),
        "free_text_description": describe_text,
        "free_text_call_s": round(describe_s, 3),
        "free_text_tokens": describe_tokens,
        "warm_parse_call_s": parse_warm,
        "parse_output_tokens": parse_tokens,
        "parse_output": parse_text,
        "parse_output_valid_json": valid(parse_text),
    }


@app.function(
    image=image,
    volumes=volumes,
    gpu="L4",
    timeout=600,
    max_containers=1,
    env={"HF_HUB_OFFLINE": "1"},
)
def smoke_dinov2() -> dict:
    t_start = time.perf_counter()
    import io

    import torch
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModel

    t_import = time.perf_counter()
    processor = AutoImageProcessor.from_pretrained(DINOV2_MODEL, revision=DINOV2_REVISION)
    model = AutoModel.from_pretrained(DINOV2_MODEL, revision=DINOV2_REVISION).to("cuda").eval()
    torch.cuda.synchronize()
    t_loaded = time.perf_counter()

    img = Image.open(io.BytesIO(synthetic_scene_jpeg())).convert("RGB")

    @torch.inference_mode()
    def embed(images: list) -> torch.Tensor:
        inputs = processor(images=images, return_tensors="pt").to("cuda")
        cls = model(**inputs).pooler_output  # CLS token, 384-dim for ViT-S/14
        out = torch.nn.functional.normalize(cls, dim=-1).cpu()
        return out

    def timed(images: list) -> tuple[float, torch.Tensor]:
        t = time.perf_counter()
        v = embed(images)
        return time.perf_counter() - t, v

    first_s, vec = timed([img])
    warm_1 = [round(timed([img])[0], 4) for _ in range(WARM_CALLS)]
    warm_8 = [round(timed([img] * 8)[0], 4) for _ in range(WARM_CALLS)]
    return {
        "model": f"{DINOV2_MODEL}@{DINOV2_REVISION[:7]}",
        "versions": {"torch": torch.__version__, "torch_cuda": torch.version.cuda},
        "import_s": round(t_import - t_start, 1),
        "model_load_s": round(t_loaded - t_import, 1),
        "embedding_dim": int(vec.shape[-1]),
        "embedding_head": [round(x, 4) for x in vec[0, :4].tolist()],
        "torch_max_allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20),
        "gpu": _gpu_memory(),
        "first_call_s": round(first_s, 4),
        "warm_call_1img_s": warm_1,
        "warm_call_8img_s": warm_8,
    }


@app.local_entrypoint()
def main(step: str = "all") -> None:
    """step: all | download | qwen | dinov2"""
    results = {}
    if step in ("all", "download"):
        results["download"] = download_weights.remote()
        print(json.dumps(results["download"]))
    for name, fn in (("dinov2", smoke_dinov2), ("qwen", smoke_qwen)):
        if step in ("all", name):
            t = time.perf_counter()
            results[name] = fn.remote()
            results[name]["wall_incl_container_start_s"] = round(time.perf_counter() - t, 1)
            print(json.dumps(results[name], indent=2))
