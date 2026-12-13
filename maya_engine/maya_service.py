"""
Maya 2 Native service (runs in maya_engine/.venv, Python 3.12).

Thin wrapper around Maya's own OpenAI-compatible server
(maya3.server). This file only:
- finds the official weights. Preference order:
  1. C:/programming/github/maya2-native (local release folder),
  2. JARVIS_MAYA_MODEL_DIR environment variable,
  3. maya-research/maya2-native on Hugging Face (one download),
- starts maya3.server on 127.0.0.1:8765 with 1 seat,
- turns off the Triton-only fast paths when Triton is not usable
  (Windows torch has no Triton). The plain torch paths in Maya's
  own code then run. Nothing is faked: slower, but real speech.

/JARVIS client contract (voice/maya_engine.py):
- GET  /health              -> {"ready": true, ...} when loaded
- POST /v1/audio/speech     -> WAV bytes (OpenAI speech endpoint)

Supported languages here: en, hi, mr. The JARVIS side refuses
others before calling; nothing is spoken with a wrong voice.

Run:
    maya_engine/.venv/Scripts/python.exe maya_engine/maya_service.py
"""

import os
import sys
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765
REPO_ID = "maya-research/maya2-native"

_HERE = Path(__file__).resolve().parent
_SRC = _HERE / "src" / "maya2-native"
sys.path.insert(0, str(_SRC))

# Local release folders, in order. The first one that holds the
# release config wins. No download happens when one is found.
_LOCAL_DIRS = (
    Path("C:/programming/github/maya2-native"),
    _HERE.parent / "models" / "Local" / "maya2-native",
)


def _local_model_dir():
    env_dir = os.environ.get("JARVIS_MAYA_MODEL_DIR", "").strip()
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend(_LOCAL_DIRS)
    for candidate in candidates:
        if (candidate / "maya3_config.json").is_file():
            return candidate
    return None


def _triton_usable():
    try:
        import triton  # noqa: F401
        import triton.language as tl  # noqa: F401
        return True
    except Exception:
        return False


def _no_triton_engine():
    """Patch EngineConfig defaults so only plain torch paths run.

    Maya's engine hardcodes attention="triton" and fuse_rope=True
    (both need Triton). We replace _build_fast with the same steps
    but attention="gather", fuse_rope=False, fused_depth=False.
    All weights, sampling and audio still come from Maya's code.
    """
    from maya3 import engine as maya_engine_mod

    cfg = maya_engine_mod.EngineConfig
    print(
        "Triton not usable on this PC. Using Maya plain torch path "
        "(gather attention, no fused depth). Slower, still real.",
        flush=True,
    )

    def _build_fast(self):
        from serve.fast_backbone import StaticBackbone
        from serve.fast_depth import FastDepth
        from serve.fast_codec import StaticMimi

        import torch

        cfg_local, dev = self.cfg, self.device
        n = cfg_local.max_seats
        buckets = tuple(
            b for b in maya_engine_mod.BUCKETS if b < n
        ) + (next(b for b in maya_engine_mod.BUCKETS if b >= n),)
        rows = tuple(
            b for b in maya_engine_mod.ROW_BUCKETS if b <= buckets[-1] + cfg_local.max_inline_rows
        )
        rows = rows + tuple(b for b in maya_engine_mod.ROW_BUCKETS if b > rows[-1])[:1]
        self.buckets, self.row_buckets, self.max_rows = buckets, rows, rows[-1]
        ctx = tuple(
            c for c in (256, 512, 768, 1024, 1536, 2048, 3072) if c < cfg_local.capacity
        ) + (cfg_local.capacity,)
        dt = {"bf16": torch.bfloat16, "fp16": torch.float16, "fp32": torch.float32}[
            cfg_local.depth_dtype
        ]
        self.backbone = StaticBackbone(
            self.model.backbone,
            n,
            capacity=cfg_local.capacity,
            batch_buckets=rows,
            ctx_buckets=ctx,
            attention="gather",
            use_graphs=cfg_local.use_graphs,
            fuse_proj=False,
            fused_norm=cfg_local.fused_norm,
            fuse_rope=False,
        )
        self.depth = FastDepth(
            self.model,
            n,
            dtype=dt,
            batch_buckets=buckets,
            seed=cfg_local.seed + 1,
            temp=cfg_local.temp,
            top_k=cfg_local.top_k,
            compile=False,
            fused=False,
        )
        self.codec = StaticMimi(self.mimi, n, batch_buckets=buckets)
        if cfg_local.free_reference_depth and getattr(self.model.depth, "groups", None) is not None:
            for name in ("groups", "cross", "heads", "code_lo", "code_up", "in_proj", "level_emb", "norm"):
                if hasattr(self.model.depth, name):
                    setattr(self.model.depth, name, None)
            torch.cuda.empty_cache()
        m = n + 1
        D = self.model.backbone.d_model
        self.h = torch.zeros(m, D, device=dev, dtype=torch.bfloat16)
        self.feedback = torch.zeros_like(self.h)
        self.frames_t = torch.zeros(m, device=dev, dtype=torch.long)
        self.min_t = torch.zeros(m, device=dev, dtype=torch.long)
        self.hazard_t = torch.zeros(m, device=dev, dtype=torch.float32)
        self.aeos_bias = torch.zeros(m, device=dev, dtype=torch.float32)
        self.temp_t = torch.full((m,), cfg_local.cb0_temp, device=dev, dtype=torch.float32)
        self.topk_t = torch.full((m,), cfg_local.cb0_top_k, device=dev, dtype=torch.long)
        self.topp_t = torch.full((m,), cfg_local.cb0_top_p, device=dev, dtype=torch.float32)
        self.rep_t = torch.full((m,), cfg_local.cb0_rep, device=dev, dtype=torch.float32)
        self.seed_t = torch.zeros(m, device=dev, dtype=torch.int32)
        self.ctr_t = torch.zeros(m, device=dev, dtype=torch.int32)
        self.hist_t = torch.full(
            (m, max(1, cfg_local.cb0_rep_win)), -1, device=dev, dtype=torch.long
        )
        import random as _random

        self._seed_rng = _random.Random(cfg_local.seed)
        self.generator = torch.Generator(device=dev).manual_seed(cfg_local.seed)
        self.free = list(range(n))[::-1]
        self.active = []
        self._any_rep = False
        self._any_top_p = cfg_local.cb0_top_p < 1.0
        self._host = torch.empty(n, 2 + 1920 // 4, dtype=torch.int64).pin_memory()
        self._evt = torch.cuda.Event()
        self.warm = False

    maya_engine_mod.Engine._build_fast = _build_fast

    # _cb0 imports row_exponential from fast_depth_kernels, which
    # needs Triton at import time. Give it a plain torch version:
    # same result in law (Exp(1) per row), own generator per row.
    # A fake triton package on disk lets that module import.
    # Its kernels are never called: fused=False everywhere.
    _FAKE = _HERE / "fake_triton"
    if _FAKE.is_dir() and str(_FAKE) not in sys.path:
        sys.path.insert(0, str(_FAKE))

    import torch

    def _row_exponential_torch(B, V, seeds, ctrs, level=0):
        out = torch.empty(B, V, device=seeds.device, dtype=torch.float32)
        for i in range(B):
            gen = torch.Generator(device=seeds.device)
            gen.manual_seed(int(seeds[i].item()) + int(level) * 1000003)
            out[i] = torch.empty(V, device=seeds.device).exponential_(generator=gen)
        return out

    kernels = __import__("serve.fast_depth_kernels", fromlist=["row_exponential"])
    kernels.row_exponential = _row_exponential_torch
    # engine._cb0 does `from serve.fast_depth_kernels import row_exponential` at call time,
    # so the patched module attribute is what it will get.
    return maya_engine_mod


def main():
    local = _local_model_dir()
    target = str(local) if local is not None else REPO_ID
    print(f"Maya weights from {target}", flush=True)

    if not _triton_usable():
        _no_triton_engine()

    from maya3.server import main as server_main

    # Pass the release folder only. Maya3TTS.from_pretrained then
    # resolves backbone, Mimi, ECAPA and voices/voices.json itself,
    # and registers the 20 named voices. Passing --backbone-dir by
    # hand made from_pretrained skip the voices file, so only
    # "plain" existed and every named-voice request was refused.
    argv = [
        "maya3-server",
        "--ckpt", target,
        "--host", HOST,
        "--port", str(PORT),
        "--device", "cuda",
        "--max-seats", "1",
    ]

    print("Named voices load from the release (voices/voices.json).", flush=True)
    print(f"Maya service on http://{HOST}:{PORT} (official maya3.server)", flush=True)
    server_main(argv[1:])


if __name__ == "__main__":
    main()
