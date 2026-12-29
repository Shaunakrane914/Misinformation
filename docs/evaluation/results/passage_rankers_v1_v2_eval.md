# Passage Retrieval Benchmark Evaluation Report

Offline evaluation comparing BM25 (`lexical`), dense cosine (`all-MiniLM-L6-v2`), and Hybrid RRF (`bm25_dense_rrf`) with 95% deterministic bootstrap confidence intervals (`B=1000`, `seed=42`).

## v1_legacy_holdout (`n=20`, split=`holdout`)

| Mode | nDCG@3 (95% CI) | MRR (95% CI) | Recall@3 (95% CI) | Latency (ms/query) |
| :--- | :---: | :---: | :---: | :---: |
| `lexical` | 0.8190 [0.7121, 0.9184] | 1.0000 [1.0000, 1.0000] | 1.0000 [1.0000, 1.0000] | 0.05 |
| `dense` | 0.8296 [0.7498, 0.9051] | 0.8125 [0.6250, 0.9375] | 1.0000 [1.0000, 1.0000] | 36.19 |
| `hybrid` | 0.8159 [0.7086, 0.9149] | 1.0000 [1.0000, 1.0000] | 1.0000 [1.0000, 1.0000] | 26.18 |

## v2_diverse_54_entity_holdout (`n=27`, split=`holdout`)

| Mode | nDCG@3 (95% CI) | MRR (95% CI) | Recall@3 (95% CI) | Latency (ms/query) |
| :--- | :---: | :---: | :---: | :---: |
| `lexical` | 0.6110 [0.5838, 0.6400] | 0.5000 [0.5000, 0.5000] | 0.8519 [0.7778, 0.9444] | 0.21 |
| `dense` | 0.6919 [0.6454, 0.7412] | 0.5926 [0.5370, 0.6667] | 0.9259 [0.8519, 0.9815] | 154.36 |
| `hybrid` | 0.6297 [0.6047, 0.6525] | 0.5000 [0.5000, 0.5000] | 0.9074 [0.8333, 0.9815] | 156.20 |

## v2_diverse_54_entity_all (`n=54`, split=`all`)

| Mode | nDCG@3 (95% CI) | MRR (95% CI) | Recall@3 (95% CI) | Latency (ms/query) |
| :--- | :---: | :---: | :---: | :---: |
| `lexical` | 0.5441 [0.4936, 0.5884] | 0.4775 [0.4586, 0.4944] | 0.7593 [0.6759, 0.8426] | 0.20 |
| `dense` | 0.6972 [0.6557, 0.7380] | 0.5988 [0.5463, 0.6574] | 0.9444 [0.8981, 0.9815] | 158.50 |
| `hybrid` | 0.5939 [0.5517, 0.6291] | 0.4985 [0.4799, 0.5231] | 0.8426 [0.7778, 0.8981] | 147.06 |
