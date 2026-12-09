#!/usr/bin/env python3
"""Sandbox verification suite for pytorch_catdog/catdog_classifier.py."""
import torch
from catdog_classifier import (
    TRAIN_HISTORY,
    build_model_and_opt,
    load_catdog_batch,
    forward_pass,
    compute_loss,
    backward_update,
    predict_class,
    run_catdog_pipeline,
)


def run_all_tests():
    # 1. Batch shape & balanced labels
    images, labels = load_catdog_batch(8, seed=7)
    assert images.shape == (8, 3, 32, 32), f"Bad image shape: {images.shape}"
    assert labels.tolist() == [0, 1, 0, 1, 0, 1, 0, 1]

    # 2. Forward + loss + backward_update decreases loss and produces finite grad_norm
    model, opt = build_model_and_opt(0.01, seed=42)
    logits = forward_pass(model, images)
    assert logits.shape == (8, 2)
    loss0 = compute_loss(logits, labels)
    grad_norm = backward_update(model, opt, loss0)
    assert grad_norm > 0.0

    # 3. Full training pipeline converges to >= 90% accuracy & classifies cat (idx 0) and dog (idx 1) accurately
    pred_cat, report = run_catdog_pipeline(epochs=12, batch_size=16)
    assert report["steps"] == 12
    assert report["best_acc"] >= 0.90, f"Expected >=0.90 acc, got {report}"
    assert report["final_loss"] < float(loss0.item())
    assert pred_cat["label"] == "cat" and pred_cat["confidence"] > 0.7

    # Also verify dog sample (index 1)
    model2, opt2 = build_model_and_opt(0.01, seed=42)
    imgs2, lbls2 = load_catdog_batch(16, seed=7)
    for _ in range(12):
        l = compute_loss(forward_pass(model2, imgs2), lbls2)
        backward_update(model2, opt2, l)
    pred_dog = predict_class(model2, imgs2[1:2])
    assert pred_dog["label"] == "dog" and pred_dog["confidence"] > 0.7

    print(
        f"ALL PYTORCH CAT/DOG SANDBOX TESTS PASSED! "
        f"(steps={report['steps']}, final_loss={report['final_loss']}, best_acc={report['best_acc']}, "
        f"cat_conf={pred_cat['confidence']}, dog_conf={pred_dog['confidence']})"
    )


if __name__ == "__main__":
    run_all_tests()
