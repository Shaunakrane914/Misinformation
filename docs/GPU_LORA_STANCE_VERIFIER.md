# GPU LoRA Claim-Evidence Stance Verifier

Aegis Protocol includes an optional GPU-accelerated PEFT LoRA stance classifier
(`backend/services/claim_intelligence/lora_stance_verifier.py`) trained with
automatic mixed precision (AMP FP16) on a local **NVIDIA GeForce RTX 3050 6 GB
Laptop GPU**, alongside a deterministic CPU fallback to Aegis's lexical
`StanceAnalyzer` when CUDA, PyTorch/PEFT, or local adapter weights are absent.

All numbers below come directly from the verified benchmark artifact
[gpu_lora_stance_benchmark.json](evaluation/results/gpu_lora_stance_benchmark.json).

## Hardware & Isolated Environment

| Property | Measured Value |
| --- | --- |
| GPU | `NVIDIA GeForce RTX 3050 6GB Laptop GPU` (`6,143.5 MB` VRAM, SM `8.6`) |
| Runtime | Isolated `.venv_cuda` (CPython 3.12.13), `torch 2.6.0+cu124`, CUDA `12.4`, cuDNN `90100` |
| Libraries | `transformers 5.27.1`, `peft 0.22.0`, `datasets 5.2.0`, `scikit-learn 1.10.0` |
| Backbone & Adapter | `distilroberta-base` + PEFT LoRA (`r=8`, `alpha=16`, `dropout=0.1`, `target_modules=["query", "key", "value"]`) |
| Parameter Efficiency | `814,083` trainable / `82,934,790` total parameters (**`0.9816%`** trainable; `6.51 MB` saved adapter + tokenizer + metadata) |

## Dataset & Zero-Overlap Split Discipline

- **Dataset:** [`pietrolesci/nli_fever`](https://huggingface.co/datasets/pietrolesci/nli_fever)
  (FEVER 3-class Claim-Evidence Stance Classification: `SUPPORTED`, `REFUTED`, `NEUTRAL`).
- **Splits (`seed=42`):**
  - **Train:** `4,500` (`1,501` SUPPORTED / `1,497` REFUTED / `1,502` NEUTRAL) drawn exclusively from FEVER `train`.
  - **Validation:** `900` (`300` / `300` / `300`) drawn from FEVER `dev`.
  - **Held-Out Test:** `1,200` (`400` / `400` / `400`) drawn from FEVER `dev`.
- **Leakage Guard:** Verified strictly **0 overlap** across `train ∩ val`, `train ∩ test`, and `val ∩ test` on both `(claim, evidence)` SHA-256 pair hashes and normalized claim text (`group_fn=claim_key`).

## Held-Out Test Comparison (`n=1,200`, 400 per class)

| Model | Accuracy | Macro-F1 | Per-Class F1 (`SUP` / `REF` / `NEU`) | Raw ECE | Calibrated ECE (`T` on Val) | Calibrated Brier | Calibrated NLL |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Aegis CPU Lexical Heuristic (`StanceAnalyzer`) | `0.3333` | `0.1667` | `0.0000` / `0.0000` / `0.5000` | `0.0119` | — | `0.6702` *(raw)* | — |
| Untuned Pretrained Head (`distilroberta-base`) | `0.3333` | `0.1667` | `0.5000` / `0.0000` / `0.0000` | `0.0399` | `0.0041` (`T=10.00`) | `0.6667` | `1.0987` |
| **LoRA (`r=8`) AMP FP16 Fine-Tuned** | **`0.6683`** | **`0.6666`** | **`0.7441` / `0.6365` / `0.6191`** | `0.0692` | **`0.0506`** (`T=1.5748`) | **`0.4550`** | **`0.7686`** |

- **Gain vs. Untuned & CPU Heuristic:** **`+0.3350`** accuracy and **`+0.4999`** Macro-F1 (**`4.0×`** Macro-F1) on the identical held-out test split.
- **Post-Hoc Temperature Scaling (fitted strictly on Validation `n=900`, zero test leakage):**
  - Learned scalar `T = 1.5748` reduced validation ECE from `0.0851` → `0.0314` (`-0.0537`, `-63.1%`) and validation NLL from `0.8199` → `0.7731`.
  - Applied unchanged to held-out test (`n=1,200`), reducing test ECE from `0.0692` → `0.0506` (`-0.0186`, `-26.9%`), test Brier from `0.4640` → `0.4550`, and test NLL from `0.8052` → `0.7686`, while keeping accuracy and Macro-F1 strictly invariant.
  - Note: the untuned baseline's low calibrated ECE (`0.0041`) is a degenerate uniform collapse (`T=10.0`, NLL `1.0987 ≈ ln 3`, Macro-F1 `0.1667`), illustrating why calibration must always be read alongside Macro-F1 and NLL/Brier.
- **Training Footprint (`batch_size=16`, `grad_accum=2`, `max_length=256`, 4 epochs, `lr=3e-4`):**
  - Total wall time: **`193.99 s`** (~`32.2 s/epoch`, ~`139.5 samples/sec`), best checkpoint at Epoch 3 (`val_macro_f1=0.6556`).
  - Peak allocated VRAM during training: **`1,151.9 MB`** (reserved `1,210.0 MB`), well within the `6,143.5 MB` laptop GPU budget.
  - GPU held-out inference throughput (`batch_size=32`, AMP FP16): **`377.2 samples/sec`** (`2.651 ms/sample`).

## Controlled CUDA FP32 vs. CUDA AMP FP16 Profiling

Measured on identical fixed batches (`batch_size=32`, `max_length=256`, 5 warmup + 30 synchronized forward+backward+optimizer steps) on RTX 3050 6 GB:

| Precision Mode | Mean Step Latency | p50 / p95 Step Latency | Throughput | Peak VRAM Allocated | Peak VRAM Reserved |
| --- | ---: | ---: | ---: | ---: | ---: |
| CUDA FP32 | `533.27 ms` | `533.18` / `538.41 ms` | `60.0 samples/sec` | `2,970.8 MB` | `3,132.0 MB` |
| **CUDA AMP FP16 (`GradScaler`)** | **`219.16 ms`** | **`219.17` / `219.83 ms`** | **`146.0 samples/sec`** | **`2,189.4 MB`** | **`2,284.0 MB`** |
| **AMP Delta** | **`-58.90%`** | — | **`2.433×` speedup** | **`-781.4 MB` (`-26.30%`)** | **`-848.0 MB`** |

## `torch.profiler` CUDA + CPU Kernel & Memory Summary

Captured over 5 active AMP FP16 training steps (`batch_size=16`, `max_length=256`) using `torch.profiler` (`ProfilerActivity.CPU`, `ProfilerActivity.CUDA`, `profile_memory=True`):

| Rank | Operator | Calls | CUDA Total (ms) | Self CUDA (ms) | CPU Total (ms) |
| :---: | --- | ---: | ---: | ---: | ---: |
| 1 | `aten::linear` | 740 | `321.977` | `9.156` | `234.873` |
| 2 | `aten::mm` | 710 | `129.731` | `129.731` | `24.274` |
| 3 | `autograd::engine::evaluate_function: AddmmBackward0` | 175 | `127.921` | `3.782` | `53.031` |
| 4 | `aten::to` / `aten::_to_copy` (AMP casting) | 1,450 / 1,290 | `112.013` / `97.997` | `14.016` / `18.881` | `112.465` / `58.107` |
| 5 | `aten::addmm` | 190 | `97.135` | `96.631` | `10.295` |
| 6 | `ScaledDotProductEfficientAttentionBackward0` | 30 | `68.430` | `0.192` | `66.644` |

Largest cumulative CUDA memory allocations across the 5-step window were `aten::empty_strided` (`6,278.36 MB`), `aten::empty` (`4,164.57 MB`), `aten::mm` (`2,541.12 MB`), `aten::addmm` (`1,430.12 MB`), and `aten::gelu` / `aten::gelu_backward` (`720.0 MB` each).

## Reproducing & CPU-Safe Testing

```powershell
# 1. Create isolated CUDA environment (leaves system CPU Python untouched)
uv venv .venv_cuda --python 3.12
uv pip install --python .venv_cuda\Scripts\python.exe torch --index-url https://download.pytorch.org/whl/cu124
uv pip install --python .venv_cuda\Scripts\python.exe transformers peft datasets scikit-learn accelerate safetensors pydantic

# 2. Run full GPU LoRA training, calibration, FP32-vs-AMP benchmark, and torch.profiler
.venv_cuda\Scripts\python.exe scripts/training/finetune_stance_lora_gpu.py

# 3. Run CPU-safe unit tests on system Python (no CUDA or network required)
python -m pytest tests/unit/test_lora_stance_verifier.py -v
```

## Limitations

- Trained on a `4,500`-example FEVER subset with a 6-layer `distilroberta-base` backbone (`0.98%` trainable LoRA params); subtle entity-attribute contradictions without explicit negation cues (e.g., `"English-language"` vs `"Spanish-language"`) can still be predicted as `NEUTRAL` and would benefit from larger training volume or NLI-pretrained backbones.
- The saved LoRA adapter directory (`artifacts/lora_stance_adapter/`) is intentionally excluded from Git; production CPU deployments without local weights gracefully fall back to `StanceAnalyzer`.
