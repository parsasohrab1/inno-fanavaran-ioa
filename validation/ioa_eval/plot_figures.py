"""Figures from results.json for the IOA manuscript."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results" / "results.json"
FIGURES = ROOT / "figures"


def _ci_bars(ax, labels, means, los, his, title, ylabel):
    x = np.arange(len(labels))
    yerr = np.vstack([np.array(means) - np.array(los), np.array(his) - np.array(means)])
    ax.bar(x, means, yerr=yerr, capsize=4, color=["#6b7280", "#2563eb", "#0f766e"])
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel(ylabel)
    ax.set_title(title)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def plot_all() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    data = json.loads(RESULTS.read_text())
    methods = ["random", "tfidf", "bm25"]

    # Fig 1: identity MRR
    means, los, his = [], [], []
    for m in methods:
        cell = data["methods"][m]["identity_retrieval"]["mrr"]
        means.append(cell["mean"])
        los.append(cell["ci95"][0])
        his.append(cell["ci95"][1])
    fig, ax = plt.subplots(figsize=(6.2, 4.2))
    _ci_bars(
        ax,
        methods,
        means,
        los,
        his,
        "Identity retrieval MRR on CSB narratives",
        "MRR",
    )
    fig.tight_layout()
    fig.savefig(FIGURES / "fig1_identity_mrr.png", dpi=200)
    plt.close(fig)

    # Fig 2: type LOO recall@5
    means, los, his = [], [], []
    for m in methods:
        cell = data["methods"][m]["type_loo_retrieval"]["recall@5"]
        means.append(cell["mean"])
        los.append(cell["ci95"][0])
        his.append(cell["ci95"][1])
    fig, ax = plt.subplots(figsize=(6.2, 4.2))
    _ci_bars(
        ax,
        methods,
        means,
        los,
        his,
        "Leave-one-out same-type Recall@5",
        "Recall@5",
    )
    fig.tight_layout()
    fig.savefig(FIGURES / "fig2_type_loo_recall5.png", dpi=200)
    plt.close(fig)

    # Fig 3: claim support + rouge
    fig, ax = plt.subplots(figsize=(6.8, 4.2))
    width = 0.35
    x = np.arange(len(methods))
    claim = [data["methods"][m]["briefing"]["claim_supported_rate"]["mean"] for m in methods]
    goldg = [data["methods"][m]["briefing"]["gold_groundedness"]["mean"] for m in methods]
    ax.bar(x - width / 2, claim, width, label="Claim support (retrieved)", color="#0f766e")
    ax.bar(x + width / 2, goldg, width, label="Gold groundedness", color="#2563eb")
    ax.set_xticks(x)
    ax.set_xticklabels(methods)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Score")
    ax.set_title("Extractive briefing faithfulness")
    ax.legend(frameon=False)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.tight_layout()
    fig.savefig(FIGURES / "fig3_briefing_faithfulness.png", dpi=200)
    plt.close(fig)

    # Fig 4: accident type histogram
    counts = data["dataset"]["accident_type_counts"]
    labels = list(counts.keys())
    vals = list(counts.values())
    fig, ax = plt.subplots(figsize=(8.5, 4.8))
    ax.barh(labels[::-1], vals[::-1], color="#334155")
    ax.set_xlabel("Investigations")
    ax.set_title("CSB corpus accident-type distribution")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.tight_layout()
    fig.savefig(FIGURES / "fig4_accident_type_hist.png", dpi=200)
    plt.close(fig)

    # Fig 5: temporal external BM25 recall@1
    pre = data["methods"]["bm25"]["temporal_identity_pre_cutoff"]["recall@1"]
    post = data["methods"]["bm25"]["temporal_identity_post_cutoff"]["recall@1"]
    fig, ax = plt.subplots(figsize=(6.2, 4.2))
    _ci_bars(
        ax,
        ["pre-2015", "2015+"],
        [pre["mean"], post["mean"]],
        [pre["ci95"][0], post["ci95"][0]],
        [pre["ci95"][1], post["ci95"][1]],
        "BM25 identity Recall@1 by temporal split",
        "Recall@1",
    )
    fig.tight_layout()
    fig.savefig(FIGURES / "fig5_temporal_recall1.png", dpi=200)
    plt.close(fig)

    print(f"Wrote figures under {FIGURES}")


if __name__ == "__main__":
    plot_all()
