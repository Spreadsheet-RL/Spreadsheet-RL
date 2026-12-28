# Spreadsheet-RL

<p align="center">
  <img src="assets/spreadsheet-rl.png" alt="Spreadsheet-RL logo" width="700">
</p>

<p>
<a href="https://openreview.net/forum?id=XXce8BsDpV"><img src="https://img.shields.io/badge/ICLR%202027-Poster-117a52.svg?style=for-the-badge" alt="ICLR 2027 Poster (OpenReview)"></a>
<a href="https://arxiv.org/abs/2605.22642"><img src="https://img.shields.io/badge/arXiv-2605.22642-b31b1b.svg?style=for-the-badge" alt="arXiv"></a>
<a href="https://spreadsheet-rl.github.io/"><img src="https://img.shields.io/badge/Project%20Page-Spreadsheet--RL-2088FF.svg?style=for-the-badge" alt="Project Page"></a>
<a href="https://huggingface.co/datasets/Spreadsheet-RL/Spreadsheet-RL-Verified"><img src="https://img.shields.io/badge/Dataset-Spreadsheet--RL--Verified-FFD21E.svg?style=for-the-badge" alt="Hugging Face Verified Dataset"></a>
<a href="https://huggingface.co/datasets/Spreadsheet-RL/Spreadsheet-RL"><img src="https://img.shields.io/badge/Dataset-Spreadsheet--RL-FFD21E.svg?style=for-the-badge" alt="Hugging Face Dataset"></a>
<a href="https://huggingface.co/Spreadsheet-RL/Spreadsheet-RL-4B"><img src="https://img.shields.io/badge/Model-Spreadsheet--RL--4B-FFD21E.svg?style=for-the-badge" alt="Hugging Face 4B Model"></a>
<a href="https://huggingface.co/Spreadsheet-RL/Spreadsheet-RL-8B"><img src="https://img.shields.io/badge/Model-Spreadsheet--RL--8B-FFD21E.svg?style=for-the-badge" alt="Hugging Face 8B Model"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/License-CC%20BY--SA%204.0-lightgrey.svg?style=for-the-badge" alt="License: CC BY-SA 4.0"></a>
</p>

![overview](assets/overview.png "Overview of Spreadsheet-RL")

Spreadsheet-RL is a reinforcement learning framework for training LLM agents on realistic spreadsheet tasks in a Microsoft Excel environment. It combines multi-turn spreadsheet interaction, spreadsheet-native tools, sandboxed code execution, and outcome-based rewards computed by recalculating and comparing final workbooks.

## News

- 🎉 2026-12-28: **ICLR 2027 Camera-Ready release**: added the three-check workbook evaluator (`values`, `formula presence`, and `RGB fill/font colors`), updated the `Qwen3-4B` and `Qwen3-8B` training and tool configurations (`SEED` multi-seed support, `spreadsheet_tools.yaml` and `spreadsheet_tools_full.yaml`), and released the PII-screened, benchmark-decontaminated, deduplicated, and oracle-verified [`Spreadsheet-RL-Verified`](https://huggingface.co/datasets/Spreadsheet-RL/Spreadsheet-RL-Verified) dataset (`4,883` verified training tasks + `5,080` evaluation benchmark tasks).
- 🎉 2026-12-17: Spreadsheet-RL has been accepted to [**ICLR 2027** (Poster)](https://openreview.net/forum?id=XXce8BsDpV)!
- 🚀 2026-08-01: Released the [Spreadsheet-RL-8B checkpoint](https://huggingface.co/Spreadsheet-RL/Spreadsheet-RL-8B), scaling SpreadsheetBench Pass@1 from 15.9% for the base model to 16.8% with the agent harness and full tool set, and to 22.3% after 35 RL steps.
- 🔍 2026-07-30: Released the [Spreadsheet-RL data audit platform](audit/) for reviewing dataset tasks and workbooks.
- ⚡ 2026-07-23: Updated and optimized the asynchronous reward and workbook recalculation endpoint implementation, improving concurrency, job persistence, cleanup, and failure recovery.
- 🧰 2026-07-14: Improved spreadsheet-native tool scaffolding with sheet discovery, resilient cell search, and more accurate formula filling.
- 📊 2026-06-30: Integrated [SpreadsheetBench-2](https://huggingface.co/datasets/KAKA22/SpreadsheetBench-v2) non-visual tasks into the Spreadsheet-RL dataset, adding 297 recalculated Debugging, Financial_Model, and Template tasks plus parquet splits.
- 🧪 2026-06-09: Added [SpreadsheetBench-Verified](https://huggingface.co/datasets/KAKA22/SpreadsheetBench/blob/main/spreadsheetbench_verified_400.tar.gz) to the Spreadsheet-RL dataset, including verified spreadsheet artifacts and parser-specific parquet splits.
- 🔄 2026-06-03: Refreshed spreadsheet artifacts, removing samples with abnormal recalculation behavior, including excessive latency and memory usage; corresponding parquet splits are also updated.
- 🚀 2026-05-23: Released the Spreadsheet-RL-4B model checkpoint on Hugging Face at [Spreadsheet-RL/Spreadsheet-RL-4B](https://huggingface.co/Spreadsheet-RL/Spreadsheet-RL-4B), the RL-trained `Qwen/Qwen3-4B-Thinking-2507` spreadsheet agent used in the paper.
- 🌐 2026-05-22: The Spreadsheet-RL project page is now live at [https://spreadsheet-rl.github.io/](https://spreadsheet-rl.github.io/), with the paper overview, framework, results, resources, and citation.
- 📄 2026-05-21: The Spreadsheet-RL arXiv preprint is available at [arXiv:2605.22642](https://arxiv.org/abs/2605.22642), and the paper is featured on [Hugging Face Daily Papers](https://huggingface.co/papers/2605.22642).
- 📦 2026-05-17: Code and dataset release for Spreadsheet-RL. The code is available on GitHub at [Spreadsheet-RL/Spreadsheet-RL](https://github.com/Spreadsheet-RL/Spreadsheet-RL), with training configs, Slurm scripts, the Excel reward service, SandboxFusion setup, and the `verl` integration. The dataset is available on Hugging Face at [Spreadsheet-RL/Spreadsheet-RL](https://huggingface.co/datasets/Spreadsheet-RL/Spreadsheet-RL), with parquet splits and workbook files.

This code release contains the training and evaluation stack used by the Spreadsheet-RL paper:

- `audit/`: Cloudflare-based human-audit platform for reviewing dataset tasks and workbooks.
- `configs/`: root-level training configs (`qwen3-4b.sh`, `qwen3-8b.sh`) and tool configs (`spreadsheet_tools.yaml`, `spreadsheet_tools_full.yaml`, `minimal_tools.yaml`).
- `scripts/`: Slurm launcher for multi-node FSDP training (`multinode_train_fsdp.slurm`).
- `reward/`: async FastAPI reward service backed by Microsoft Excel recalculation and three-check workbook evaluation.
- `sandbox/`: vendored SandboxFusion server plus the Apptainer definition used by rollouts.
- `verl/`: forked `verl` trainer code with Spreadsheet-RL tool and reward integration.

## Paper Highlights

Spreadsheet-RL combines three pieces:

- `Spreadsheet Data Agent`: an automated data-construction pipeline that turns public spreadsheet forum problems into paired initial and oracle final workbooks. The recommended PII-screened camera-ready release (`Spreadsheet-RL-Verified`) provides 4,883 verified ExcelForum training tasks, alongside the original 5,925-task filtered release (`Spreadsheet-RL`) from public threads collected after January 1, 2024.
- `Spreadsheet Gym`: a multi-turn Microsoft Excel environment with per-rollout isolated workspaces, SandboxFusion-backed code execution, spreadsheet-native tools, and an async Excel reward service.
- `Spreadsheet-RL training`: GRPO post-training for spreadsheet agents using outcome rewards computed from final workbook correctness.

The paper reports the following main Pass@1 results for `Qwen/Qwen3-4B-Thinking-2507`:

| Evaluation | Base | + Native Harness | + Full Tools | + RL Training |
| --- | ---: | ---: | ---: | ---: |
| SpreadsheetBench | 12.0 | 15.6 | 19.3 | 23.4 |

On Domain-Spreadsheet, Spreadsheet-RL improves overall Pass@1 from 8.4 to 17.2 on 1,660 evaluation rollouts.

## Setup

### Training Environment

Install a `verl`-compatible Python environment on the training machine. The exact CUDA, PyTorch, vLLM, FlashAttention, and cluster module versions are environment-specific; follow the official `verl` installation guide for your hardware, then install this fork in that environment:

```bash
cd verl
pip install -e .
```

The Slurm launcher also requires `uvx` on each compute node because it uses `uvx hf download` to fetch the dataset, and optionally a model, from Hugging Face. If the training environment is not activated before launching Slurm, set `VENV_DIR` to the virtual environment path.

### SandboxFusion

Spreadsheet-RL uses SandboxFusion for the `code_interpreter` tool during rollouts. The provided Apptainer definition targets the aarch64 HPC environment used for this release:

```bash
cd sandbox
apptainer build --fakeroot ../sandboxfusion_workspace.sif SandboxFusion.aarch64.def
```

For local or non-Slurm runs, point the tool config at a running SandboxFusion service:

```bash
export SANDBOX_FUSION_URL="http://127.0.0.1:8080/run_code"
```

The Slurm launcher starts SandboxFusion on each allocated node when `SANDBOX_FUSION_SIF` points to the built image or when `sandboxfusion_workspace.sif` is found near the repo.

### Reward Service

Rewards are computed by uploading the agent-edited workbook to the async reward API, recalculating it in Excel, and comparing answer ranges against the oracle workbook. Run the service on a Windows machine with Excel installed:

```powershell
cd reward
uv sync --locked
$env:REWARD_API_OUTPUT_ROOT = 'D:\path\to\spreadsheet-rl\data'
$env:REWARD_API_RECALC_JOB_ROOT = 'D:\path\to\spreadsheet-rl\recalc-jobs'
$env:REWARD_API_MAX_UPLOAD_BYTES = '104857600'
uv run async-reward-api --platform windows --host 127.0.0.1 --port 5000 --workers 2 --instance-per-worker 2
```

`REWARD_API_OUTPUT_ROOT` must be the extracted dataset root containing each
`<thread_dir>/instruction.json` and oracle `target.xlsx`. The loopback bind
above assumes a local proxy or tunnel; for direct LAN access, bind to
`0.0.0.0` and restrict the Windows firewall.

By default (`REWARD_API_EVAL_MODE=three_check`), the reward service evaluates answer ranges using the three-check criterion: (1) cell values with type-aware numeric tolerance, (2) formula presence wherever the oracle cell contains a formula, and (3) explicit RGB fill and font color formatting. Set `REWARD_API_EVAL_MODE=values_only` to run official values-only `SpreadsheetBench` evaluation.

See [reward/README.md](reward/README.md) for deployment, evaluation modes, concurrency, and diagnostics.

Set the training-side endpoints:

```bash
export SPREADSHEET_RL_REWARD_URL="http://<reward-host>:5000/reward/submit"
export SPREADSHEET_RL_RECALC_URL="http://<reward-host>:5000/recalculate"
```

### Dataset

Two Hugging Face dataset repositories are provided:

- [`Spreadsheet-RL/Spreadsheet-RL-Verified`](https://huggingface.co/datasets/Spreadsheet-RL/Spreadsheet-RL-Verified) (**recommended**): workbook-level PII-screened, benchmark-decontaminated, deduplicated, and oracle-cache-verified release (`4,883` verified ExcelForum training tasks + `5,080` evaluation benchmark tasks = `9,963` tasks in `spreadsheets.zip`, plus `train_<parser>_difficulty.parquet` splits).
- [`Spreadsheet-RL/Spreadsheet-RL`](https://huggingface.co/datasets/Spreadsheet-RL/Spreadsheet-RL): original training and evaluation release preserved for bit-level historical continuity (`5,925` training tasks + `5,080` evaluation benchmark tasks = `11,005` tasks).

Both repositories share the same schema and split layout (`Spreadsheet-RL-Verified` row counts shown first):

| File | Rows (`Verified` / `Original`) | Meaning |
| --- | ---: | --- |
| `train_hermes.parquet` | 4,883 / 5,925 | training split with Hermes tool-call formatting |
| `train_qwen3_coder.parquet` | 4,883 / 5,925 | training split with Qwen3-Coder tool-call formatting |
| `train_hermes_difficulty.parquet` | 4,883 / 5,925 | training split with Hermes formatting and single-rollout difficulty metadata |
| `train_qwen3_coder_difficulty.parquet` | 4,883 / 5,925 | training split with Qwen3-Coder formatting and single-rollout difficulty metadata |
| `test_hermes.parquet` | 2,722 | SpreadsheetBench evaluation split with Hermes formatting |
| `test_qwen3_coder.parquet` | 2,722 | SpreadsheetBench evaluation split with Qwen3-Coder formatting |
| `test_2_hermes.parquet` | 297 | SpreadsheetBench-2 non-visual evaluation split with Hermes formatting |
| `test_2_qwen3_coder.parquet` | 297 | SpreadsheetBench-2 non-visual evaluation split with Qwen3-Coder formatting |
| `test_verified_hermes.parquet` | 399 | SpreadsheetBench-Verified evaluation split with Hermes formatting |
| `test_verified_qwen3_coder.parquet` | 399 | SpreadsheetBench-Verified evaluation split with Qwen3-Coder formatting |
| `test_domain_hermes.parquet` | 1,662 | Domain-Spreadsheet evaluation split with Hermes formatting |
| `test_domain_qwen3_coder.parquet` | 1,662 | Domain-Spreadsheet evaluation split with Qwen3-Coder formatting |
| `spreadsheets.zip` | 9,963 / 11,005 tasks | workbook files and task metadata |

Parquet filenames follow `train_<parser_type>.parquet`, `test_<parser_type>.parquet`, `test_2_<parser_type>.parquet`, `test_verified_<parser_type>.parquet`, and `test_domain_<parser_type>.parquet`. In the paper, `train` is the training split, `test` is SpreadsheetBench (`2,722` valid tasks), `test_2` is the non-visual subset of SpreadsheetBench-2 (`297` tasks), `test_verified` is SpreadsheetBench-Verified (`399` tasks), and `test_domain` is Domain-Spreadsheet (`1,662` tasks total; `1,660` within the `4,096`-token prompt budget during evaluation). The parquet schema is `data_source`, `agent_name`, `prompt`, `ability`, `reward_model`, and `extra_info`.

`spreadsheets.zip` expands to `excelforum/`, `spreadsheetbench/`, `spreadsheetbench_2/`, `spreadsheetbench_verified/`, and `domain/`. Each task directory contains `instruction.json`, `input.xlsx`, `output.xlsx`, and `target.xlsx`. In `Spreadsheet-RL-Verified`, the archive contains 4,883 verified ExcelForum training tasks (retained from the 5,925 tasks — 4,811 zero-mutation native tasks and 72 Excel-recalculated homomorphically verified structured-identifier tasks — after removing 16 malformed records, 18 benchmark overlaps, 35 near-duplicate workbooks, and 973 tasks containing personal names, street addresses, regulated/confidential identifiers, or non-recalculable static ground truths), 2,722 SpreadsheetBench tasks, 297 SpreadsheetBench-2 non-visual tasks, 399 SpreadsheetBench-Verified tasks, and 1,662 Domain-Spreadsheet tasks. The SpreadsheetBench-2 subset contains 100 Debugging, 100 Financial_Model, and 97 Template tasks; Visualization tasks are excluded because they require VLM evaluation.

The default Qwen3 4B launcher trains on `train_hermes.parquet` and validates on `test_hermes.parquet` from `SPREADSHEET_RL_DATA_ROOT`. For SpreadsheetBench-2 validation, set `TEST_FILE=test_2_hermes.parquet`; for SpreadsheetBench-Verified validation, set `TEST_FILE=test_verified_hermes.parquet`; for Domain-Spreadsheet validation, set `TEST_FILE=test_domain_hermes.parquet`. For Qwen3-Coder parser data, use the corresponding `*_qwen3_coder.parquet` files and set `actor_rollout_ref.rollout.multi_turn.format=qwen3_coder`.

For Slurm, the launcher downloads and wires the Hugging Face dataset (`Spreadsheet-RL/Spreadsheet-RL-Verified` by default) on every node. To use the original unscreened release (or a custom mirror), set:

```bash
export SPREADSHEET_RL_HF_REPO_ID="Spreadsheet-RL/Spreadsheet-RL"
```

For manual runs, download the dataset under `data/`, unzip the workbook archive, and set `SPREADSHEET_RL_DATA_ROOT` if needed:

```bash
hf download Spreadsheet-RL/Spreadsheet-RL-Verified --repo-type dataset --local-dir data
unzip data/spreadsheets.zip -d data
export SPREADSHEET_RL_DATA_ROOT="$PWD/data"
```

### Data Provenance, Privacy Screening & Redistribution Terms

1. **Training Split (`excelforum/`)**:
   - **Provenance**: Constructed from public `[SOLVED]` spreadsheet Q&A threads posted on ExcelForum after January 1, 2024, respecting ExcelForum's `robots.txt`. **Raw crawled forum threads, post text, usernames, and raw user attachments are NOT redistributed**; each released sample consists of a rewritten task specification (`instruction.json`) and agent-reconstructed/verified `input.xlsx` and `target.xlsx` workbooks.
   - **Benchmark Decontamination, Deduplication & PII Screening (`Spreadsheet-RL-Verified`)**: Screened against `SpreadsheetBench`, `SpreadsheetBench-Verified`, and `SpreadsheetBench-2` across exact workbook SHA-256 digests, distinctive cell-string/sheet-name overlap, and instruction word-3-gram Jaccard similarity, and deduplicated across near-duplicate forum uploads. Every workbook has non-task OOXML and binary metadata envelopes physically stripped or cleared (`xl/printerSettings/*.bin`, `xl/customProperty*.bin`, `docProps/custom.xml`, `docMetadata/*`, `customXml/*`, `docProps/core*.xml`, `docProps/app.xml`, `workbook.xml` `absPath`, comment/person author handles, print headers/footers, and `externalLinks` local/cloud relationship paths). Every task is then scanned across `instruction.json`, structural names (`sheet`, `table`, `tableColumn`, `definedName`), shared/inline cell strings, formula expressions, cached string values, comment bodies, hyperlinks, filters, data validations, pivot caches, external link caches, charts, drawings, and auxiliary XML/VML using **Microsoft Presidio** and **spaCy (`en_core_web_lg`)** named-entity recognition plus pattern recognizers for emails, external URLs, user/network/local filesystem paths, confidentiality banners, phones, street addresses, and SSN/UK-NHS/UK-NI/payment-card/IBAN numbers. Tasks with zero content PII (`4,811` tasks) are preserved with 100% unmutated cell values, formulas, and cached oracle outputs; formula-driven tasks containing only structured identifiers (`72` tasks: emails, URLs/hyperlinks, corporate hostnames, filesystem paths, and phone numbers) undergo order- and case-preserving bijective pseudonymization followed by authentic Windows Desktop Microsoft Excel recalculation, post-recalculation envelope re-stripping, five-gate homomorphic oracle verification, and full Presidio + spaCy zero-residual-PII re-audit; all remaining tasks (`973` tasks) are excluded outright.
2. **Domain-Spreadsheet Benchmark (`domain/`)**:
   - Author-constructed from certification-aligned professional concepts (CPA, CFA, FRM, CPIM, SHRM/CCP, CCIM) and synthetic workflow templates. It uses **zero forum attachments** and contains no personal or confidential data.
3. **Upstream Evaluation Benchmarks (`spreadsheetbench/`, `spreadsheetbench_2/`, `spreadsheetbench_verified/`)**:
   - Repackaged with Excel-recalculated cached values and parser-specific Parquet prompts from [SpreadsheetBench](https://github.com/RUCKBReasoning/SpreadsheetBench) and [SpreadsheetBench-v2](https://huggingface.co/datasets/KAKA22/SpreadsheetBench-v2) (`CC BY-SA 4.0`). Please cite the original SpreadsheetBench authors alongside Spreadsheet-RL when reporting results on these splits.
4. **Stewardship, Research Scope & Takedown Contact**:
   - Released under **CC BY-SA 4.0** for academic and open research on spreadsheet agents, maintained by the UIUC research team independently of corporate co-author employers. For takedown or correction requests regarding any item, please open an issue on [GitHub](https://github.com/Spreadsheet-RL/Spreadsheet-RL/issues) or email `banghao2@illinois.edu`.

## Training

Before submitting the Slurm job, edit [scripts/multinode_train_fsdp.slurm](scripts/multinode_train_fsdp.slurm) for your cluster:

- Replace Slurm placeholders such as `--account` and `--partition`.
- Set module names and system library paths if your cluster differs.
- Set `SANDBOX_FUSION_SIF` if the image is not in the default search path.
- Export `SPREADSHEET_RL_REWARD_URL` and `SPREADSHEET_RL_RECALC_URL`.
- Optionally set `SPREADSHEET_RL_HF_REPO_ID` (defaults to `Spreadsheet-RL/Spreadsheet-RL-Verified`; set `Spreadsheet-RL/Spreadsheet-RL` for the original 5,925-task release).

Provided training configurations:

- **Qwen3-4B training (default 8-tool set `configs/tool/spreadsheet_tools.yaml`)**:
  ```bash
  sbatch scripts/multinode_train_fsdp.slurm configs/qwen3-4b.sh
  ```
- **Qwen3-8B training (`Qwen/Qwen3-8B`, default 8-tool set `configs/tool/spreadsheet_tools.yaml`)**:
  ```bash
  sbatch scripts/multinode_train_fsdp.slurm configs/qwen3-8b.sh
  ```
- **Full 12-tool scaffolding (`configs/tool/spreadsheet_tools_full.yaml`)**:
  ```bash
  TOOL_CONFIG_PATH=configs/tool/spreadsheet_tools_full.yaml sbatch scripts/multinode_train_fsdp.slurm configs/qwen3-4b.sh
  ```
- **Minimal 2-tool ablation (`code_interpreter` + `recalculate_and_read`)**:
  ```bash
  TOOL_CONFIG_PATH=configs/tool/minimal_tools.yaml sbatch scripts/multinode_train_fsdp.slurm configs/qwen3-4b.sh
  ```
- **Multi-seed deterministic runs**: pass `SEED=<int>` (e.g., `SEED=42 sbatch ...`) to set deterministic data, data-loader, FSDP, and rollout sampling seeds.

The launcher creates a per-job run directory, downloads the dataset, starts Ray and SandboxFusion on all nodes, sets `SPREADSHEET_RL_DATA_ROOT`, and launches training on the head node. By default the Qwen3 4B config uses `MODEL_REPO_ID` or `Qwen/Qwen3-4B-Thinking-2507` as the model path; set `MODEL_PATH` to a shared local model directory when running on clusters without model-download access from every node.

Useful overrides:

```bash
export MODEL_PATH="/path/to/local/model"
export SPREADSHEET_RL_MODEL_REPO_ID="Qwen/Qwen3-4B-Thinking-2507"
export SPREADSHEET_RL_WORKSPACES_DIR='/shared/spreadsheet_rl_workspaces/${SLURM_JOB_ID}'
```

`SPREADSHEET_RL_PREFETCH_MODEL=1` with `SPREADSHEET_RL_USE_PREFETCHED_MODEL=1` is intended for single-node jobs using a node-local model download. For multi-node jobs, use a shared `MODEL_PATH` or an HF model id that all nodes can access.

## Environment Variables

- `SANDBOX_FUSION_URL`: SandboxFusion `/run_code` endpoint.
- `SPREADSHEET_RL_DATA_ROOT`: dataset root used by tools and rewards.
- `SPREADSHEET_RL_REWARD_URL`: reward submit endpoint.
- `SPREADSHEET_RL_REWARD_TIMEOUT_S`: total reward request timeout.
- `SPREADSHEET_RL_REWARD_MAX_CONCURRENT`: cap on concurrent reward requests.
- `SPREADSHEET_RL_RECALC_URL`: recalculation endpoint used by spreadsheet tools.
- `REWARD_API_EVAL_MODE`: reward service evaluation criterion (`three_check` by default for values + formula presence + RGB fill/font colors; `values_only` for values-only SpreadsheetBench evaluation).
- `REWARD_API_RECALC_VOLATILE_GT`: recalculate an isolated temporary copy of reference `target.xlsx` workbooks containing `TODAY()`/`NOW()` formulas in Excel before grading (`1` by default, cached per local calendar date for `TODAY()` without modifying `target.xlsx` on disk; set `0` for static cached values).
- `TOOL_CONFIG_PATH`: tool configuration YAML override (`configs/tool/spreadsheet_tools.yaml`, `configs/tool/spreadsheet_tools_full.yaml`, or `configs/tool/minimal_tools.yaml`).
- `SEED`: optional integer seed override applied to `data.seed`, `actor_rollout_ref.actor.data_loader_seed`, `actor_rollout_ref.{actor,ref}.fsdp_config.{seed,full_determinism}`, and `actor_rollout_ref.rollout.seed` in the training launcher scripts.
- `SPREADSHEET_RL_HF_REPO_ID`: Hugging Face dataset repo id for the Slurm launcher (defaults to `Spreadsheet-RL/Spreadsheet-RL-Verified`; set `Spreadsheet-RL/Spreadsheet-RL` for the original release).
- `SPREADSHEET_RL_CONFIG`: default config script used by the Slurm launcher when no positional config is passed.
- `SPREADSHEET_RL_PREFETCH_MODEL`, `SPREADSHEET_RL_MODEL_REPO_ID`, `SPREADSHEET_RL_USE_PREFETCHED_MODEL`: optional model prefetch controls for the Slurm launcher.
- `SPREADSHEET_RL_WORKSPACES_DIR`, `SPREADSHEET_RL_RUN_DIR`, `SPREADSHEET_RL_HF_LOCAL_DIR_BASE`, `SPREADSHEET_RL_MODEL_LOCAL_DIR_BASE`: optional Slurm runtime path overrides.

## Citation

If you use Spreadsheet-RL, including its data, environment, model, or training code, please consider citing our paper:

```bibtex
@inproceedings{chi2027spreadsheetrl,
  title         = {Spreadsheet-RL: Advancing Large Language Model Agents on Realistic Spreadsheet Tasks via Reinforcement Learning},
  author        = {Banghao Chi and Yining Xie and Mingyuan Wu and Jingcheng Yang and Jize Jiang and Zhaoheng Li and Shengyi Qian and Minjia Zhang and Klara Nahrstedt and Rui Hou and Xiangjun Fan and Hanchao Yu},
  booktitle     = {The Fifteenth International Conference on Learning Representations},
  year          = {2027},
  eprint        = {2605.22642},
  archivePrefix = {arXiv},
  primaryClass  = {cs.AI},
  doi           = {10.48550/arXiv.2605.22642},
  url           = {https://openreview.net/forum?id=XXce8BsDpV}
}
```

## Acknowledgements

Spreadsheet-RL builds on:

- [verl](https://github.com/verl-project/verl)
- [SandboxFusion](https://github.com/bytedance/SandboxFusion)

## License

Top-level Spreadsheet-RL release material is distributed under the [Creative Commons Attribution-ShareAlike 4.0 International License](LICENSE). Vendored components retain their upstream licenses; see [verl/LICENSE](verl/LICENSE) and [sandbox/LICENSE](sandbox/LICENSE).

---

<p>
<a href="https://openreview.net/forum?id=XXce8BsDpV"><img src="https://img.shields.io/badge/ICLR%202027-Poster-117a52.svg?style=for-the-badge" alt="ICLR 2027 Poster (OpenReview)"></a>
<a href="https://arxiv.org/abs/2605.22642"><img src="https://img.shields.io/badge/arXiv-2605.22642-b31b1b.svg?style=for-the-badge" alt="arXiv"></a>
<a href="https://spreadsheet-rl.github.io/"><img src="https://img.shields.io/badge/Project%20Page-Spreadsheet--RL-2088FF.svg?style=for-the-badge" alt="Project Page"></a>
<a href="https://huggingface.co/datasets/Spreadsheet-RL/Spreadsheet-RL-Verified"><img src="https://img.shields.io/badge/Dataset-Spreadsheet--RL--Verified-FFD21E.svg?style=for-the-badge" alt="Hugging Face Verified Dataset"></a>
<a href="https://huggingface.co/datasets/Spreadsheet-RL/Spreadsheet-RL"><img src="https://img.shields.io/badge/Dataset-Spreadsheet--RL-FFD21E.svg?style=for-the-badge" alt="Hugging Face Dataset"></a>
<a href="https://huggingface.co/Spreadsheet-RL/Spreadsheet-RL-4B"><img src="https://img.shields.io/badge/Model-Spreadsheet--RL--4B-FFD21E.svg?style=for-the-badge" alt="Hugging Face 4B Model"></a>
<a href="https://huggingface.co/Spreadsheet-RL/Spreadsheet-RL-8B"><img src="https://img.shields.io/badge/Model-Spreadsheet--RL--8B-FFD21E.svg?style=for-the-badge" alt="Hugging Face 8B Model"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/License-CC%20BY--SA%204.0-lightgrey.svg?style=for-the-badge" alt="License: CC BY-SA 4.0"></a>
</p>
