# Evaluation and limitations

Aegis has several distinct evaluation tasks. Their metrics are not interchangeable.

| Task | Retained record | Scope |
| --- | --- | --- |
| Headline/article classification + calibration | [WELFake calibrated run](evaluation/results/welfake_classical_ml_aec435d.json) ([historical baseline](evaluation/results/welfake_classical_ml_4ad02c2.json)) | TF-IDF + L2 Logistic Regression on content-deduplicated WELFake (`n=2,948` held-out test): accuracy `0.8850`, macro-F1 `0.8850`. Post-hoc calibration fitted strictly on validation (`n=2,947`) reduces test ECE from `0.0887` to `0.0116` (isotonic) / `0.0181` (temperature) / `0.0184` (Platt) and Brier score from `0.0945` to `0.0841`. Not live web claim verification. |
| Candidate reranking | [Reranker baseline](evaluation/results/reranker_benchmark_4ad02c2.json) | Seven held-out queries with controlled candidate pools. MRR 0.20 to 1.00 in that small experiment; not a universal retrieval result. |
| Passage retrieval (v1 legacy & v2 54-entity) | [Passage ranker evaluation JSON](evaluation/results/passage_rankers_v1_v2_eval.json) · [Markdown](evaluation/results/passage_rankers_v1_v2_eval.md) | Offline BM25 vs Dense (`all-MiniLM-L6-v2`) vs Hybrid RRF with 95% bootstrap CIs (`B=1000`, `seed=42`) on both the frozen v1 holdout (`n=20`) and the frozen v2 54-entity zero-overlap multi-chunk benchmark (`n=27` holdout, `n=54` all). |
| End-to-end grounded RAG & ablation | [100-claim E2E RAG eval](evaluation/results/aegis_e2e_rag_eval.json) | Reproducible 100-claim stratified offline benchmark (20 each: supported, refuted, conflicting, missing-source, misleading/partial) comparing Ungrounded Baseline vs BM25 RAG vs Hybrid RAG + Conflict Abstention. |
| Concurrent async HTTP load | [HTTP load benchmark](evaluation/results/http_load_benchmark.json) | `httpx.AsyncClient` ASGI concurrency benchmark at 25 and 50 concurrent workers across `/api/healthz`, `/api/claims/submit`, `/metrics`, plus rate-limit `429` burst enforcement. |
| GPU LoRA claim-evidence stance verifier | [GPU LoRA Stance Verifier](GPU_LORA_STANCE_VERIFIER.md) · [JSON](evaluation/results/gpu_lora_stance_benchmark.json) | `distilroberta-base` + PEFT LoRA (`r=8`, `0.98%` trainable params) on zero-overlap FEVER (`4,500` train / `900` val / `1,200` held-out test) on RTX 3050 6 GB: Macro-F1 `0.1667` → `0.6666`, val-calibrated test ECE `0.0692` → `0.0506`, AMP FP16 `2.433×` faster and `26.3%` lower peak VRAM vs FP32. |
| Frozen retrieval regression | [Benchmark records](../artifacts/retrieval_benchmark/) | Reproducible fixture checks and historical comparisons; not independent live-source adjudication. |
| Application correctness | `tests/`, GitHub Actions | Offline extraction, routing, attribution, API, K8s/pgvector, crash-recovery, and security behavior. Passing tests do not establish live source availability. |

Historical records retain their original revision and timestamp; the frozen v1
retrieval fixtures (`tests/retrieval_benchmark/`) and frozen v2 54-entity
fixtures (`tests/retrieval_benchmark_v2/`) remain SHA-256 verified for
reproducibility. See [testing commands](TESTING.md).

## Passage Retrieval Benchmarks (BM25 vs Dense vs Hybrid RRF)

Reproduce with:

```bash
python scripts/evaluation/evaluate_passage_rankers.py --benchmark both --modes lexical,dense,hybrid \
  --output-json docs/evaluation/results/passage_rankers_v1_v2_eval.json \
  --output-md docs/evaluation/results/passage_rankers_v1_v2_eval.md
```

### Legacy v1 Holdout (`n=20`, 2 CPU threads, 95% bootstrap CI)

| Ranking mode | nDCG@3 (95% CI) | MRR on answerable (95% CI) | Recall@3 on answerable (95% CI) | Latency (ms/query) |
| --- | :---: | :---: | :---: | ---: |
| BM25 (`lexical`) | `0.8190` [`0.7121`, `0.9184`] | `1.0000` [`1.0000`, `1.0000`] | `1.0000` [`1.0000`, `1.0000`] | `0.05` |
| Dense (`all-MiniLM-L6-v2`) | `0.8296` [`0.7498`, `0.9051`] | `0.8125` [`0.6250`, `0.9375`] | `1.0000` [`1.0000`, `1.0000`] | `36.19` |
| Hybrid RRF (`bm25_dense_rrf`) | `0.8159` [`0.7086`, `0.9149`] | `1.0000` [`1.0000`, `1.0000`] | `1.0000` [`1.0000`, `1.0000`] | `26.18` |

### Frozen v2 Diverse 54-Entity Zero-Overlap Multi-Chunk Benchmark

Covers 54 distinct canonical entities (27 `dev`, 27 `holdout`, **0 dev/holdout entity overlap**), multi-window long source documents (1,926–2,058 chars/doc), hard peer-entity near-misses, and homograph distractors:

| Split & Mode | nDCG@3 (95% CI) | MRR on answerable (95% CI) | Recall@3 on answerable (95% CI) | Latency (ms/query) |
| --- | :---: | :---: | :---: | ---: |
| Holdout (`n=27`) — BM25 (`lexical`) | `0.6110` [`0.5838`, `0.6400`] | `0.5000` [`0.5000`, `0.5000`] | `0.8519` [`0.7778`, `0.9444`] | `0.21` |
| Holdout (`n=27`) — Dense (`all-MiniLM-L6-v2`) | `0.6919` [`0.6454`, `0.7412`] | `0.5926` [`0.5370`, `0.6667`] | `0.9259` [`0.8519`, `0.9815`] | `154.36` |
| Holdout (`n=27`) — Hybrid RRF (`bm25_dense_rrf`) | `0.6297` [`0.6047`, `0.6525`] | `0.5000` [`0.5000`, `0.5000`] | `0.9074` [`0.8333`, `0.9815`] | `156.20` |
| All (`n=54`) — BM25 (`lexical`) | `0.5441` [`0.4936`, `0.5884`] | `0.4775` [`0.4586`, `0.4944`] | `0.7593` [`0.6759`, `0.8426`] | `0.20` |
| All (`n=54`) — Dense (`all-MiniLM-L6-v2`) | `0.6972` [`0.6557`, `0.7380`] | `0.5988` [`0.5463`, `0.6574`] | `0.9444` [`0.8981`, `0.9815`] | `158.50` |
| All (`n=54`) — Hybrid RRF (`bm25_dense_rrf`) | `0.5939` [`0.5517`, `0.6291`] | `0.4985` [`0.4799`, `0.5231`] | `0.8426` [`0.7778`, `0.8981`] | `147.06` |

## End-to-End Offline Grounded RAG & Ablation (`n=100` Stratified Claims)

Reproduce with `python scripts/evaluation/evaluate_dataset.py --mode aegis`:

| System | Verdict Macro-F1 | Abstention F1 (P / R) | Exact Substring Citation Validity | Grounded Faithfulness |
| --- | :---: | :---: | :---: | :---: |
| Ungrounded Baseline | `0.2630` | `0.0000` (`0.0000` / `0.0000`) | `0.0%` | `0.0%` |
| BM25 RAG (no conflict abstention) | `0.3739` | `0.0000` (`0.0000` / `0.0000`) | `100.0%` | `44.0%` |
| Hybrid RAG + Conflict Abstention | `0.8887` | `0.8602` (`0.7547` / `1.0000`) | `100.0%` | `100.0%` |

## WELFake Post-Hoc Probability Calibration (`n=2,948` Held-Out Test)

Reproduce with `python scripts/evaluation/evaluate_dataset.py --mode classical_ml` (calibrators fitted strictly on validation split `n=2,947`, zero test leakage):

| Calibration Method | Held-Out Test ECE | ECE Delta | Held-Out Test Brier | Brier Delta |
| --- | :---: | :---: | :---: | :---: |
| Uncalibrated (raw LogisticRegression) | `0.0887` | — | `0.0945` | — |
| Temperature Scaling | `0.0181` | `-0.0706` | `0.0844` | `-0.0101` |
| Platt Scaling | `0.0184` | `-0.0703` | `0.0841` | `-0.0104` |
| Isotonic Regression | `0.0116` | `-0.0771` | `0.0841` | `-0.0104` |

## Concurrent Async HTTP Load Benchmark (`httpx.AsyncClient` ASGI)

Reproduce with `python scripts/benchmarks/run_http_load_benchmark.py`:

| Concurrency | Endpoint | Requests | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Error Rate |
| :---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 25 | `GET /api/healthz` | 150 | `2673.9` | `9.14` | `9.80` | `10.16` | `0.0%` |
| 25 | `POST /api/claims/submit` | 150 | `152.6` | `45.69` | `381.72` | `761.56` | `0.0%` |
| 25 | `GET /metrics` | 150 | `1431.9` | `10.97` | `49.08` | `49.36` | `0.0%` |
| 50 | `GET /api/healthz` | 300 | `2555.3` | `18.09` | `22.43` | `22.51` | `0.0%` |
| 50 | `POST /api/claims/submit` | 300 | `125.9` | `85.29` | `985.69` | `1624.88` | `0.0%` |
| 50 | `GET /metrics` | 300 | `2173.1` | `22.77` | `24.29` | `24.32` | `0.0%` |

Rate-limit burst check (`AEGIS_API_RPM=20`, 35 concurrent burst requests): `20` HTTP `200` + `15` HTTP `429` (`enforced_cleanly: true`).

## Current limitations

- Some live subjects still yield only snippets, indexes, denied requests or stale bodies.
- Source assertions can be wrong; publisher counts do not prove independent support.
- Reported quotations do not authenticate the person or verify synthetic media.
- One temporal snapshot cannot establish trend acceleration or platform-wide reach.
- Offline benchmarks do not guarantee live-web recall under upstream rate limits or paywalls.
- Research-lab simulations and statistical text features are not calibrated proof of
  authorship, factual truth or observed audience behavior.

Do not advertise guaranteed truth or a useful-evidence multiplier from these records.
Report article-body words, selected cited words and frontend words separately. Retain
failures rather than replacing unknowns with zero.
