#!/usr/bin/env python3
"""PyTorch Cat/Dog CNN Classifier — Dataflow-structured with Python Global State."""
import torch
import torch.nn as nn
import torch.nn.functional as F

CLASS_NAMES = ["cat", "dog"]

TRAIN_HISTORY = {
    "steps": 0,
    "losses": [],
    "accuracies": [],
    "best_acc": 0.0,
}


class CatDogCNN(nn.Module):
    """Compact 2-stage ConvNet for 32x32 RGB Cat vs Dog classification."""

    def __init__(self):
        super().__init__()
        self.conv1 = nn.Conv2d(3, 16, kernel_size=3, padding=1)
        self.pool = nn.MaxPool2d(2, 2)
        self.conv2 = nn.Conv2d(16, 32, kernel_size=3, padding=1)
        self.fc1 = nn.Linear(32 * 8 * 8, 64)
        self.fc2 = nn.Linear(64, 2)

    # @desc Runs the 2-stage ConvNet forward pass: Conv1 -> ReLU -> Pool -> Conv2 -> ReLU -> Pool -> Flatten -> FC1 -> ReLU -> FC2.
    # @out logits: Tensor[B, 2] - Unnormalized class scores [cat_score, dog_score]
    # @group CatDogCNN | Forward Layers
    # @color orange
    # @example CatDogCNN().forward(Tensor[8,3,32,32]) => Tensor[8, 2]
    # @note Each self.<layer> and F.relu / torch.flatten call is rendered as a black-box PyTorch library block.
    def forward(self, x):
        h1 = self.conv1(x)
        a1 = F.relu(h1)
        p1 = self.pool(a1)
        h2 = self.conv2(p1)
        a2 = F.relu(h2)
        p2 = self.pool(a2)
        flat = torch.flatten(p2, 1)
        h3 = self.fc1(flat)
        a3 = F.relu(h3)
        logits = self.fc2(a3)
        return logits


# @desc Instantiates the CatDogCNN neural network and its Adam optimizer with the given learning rate.
# @out model: CatDogCNN - 2-stage ConvNet for 32x32 RGB Cat vs Dog classification
# @out optimizer: torch.optim.Adam - Adam optimizer bound to model.parameters()
# @writes model: init CNN weights
# @group Setup | Model Init
# @color purple
# @example build_model_and_opt(0.01, seed=42) => (CatDogCNN, Adam(lr=0.01))
# @note Sets torch.manual_seed for reproducible weight initialization.
def build_model_and_opt(lr=0.01, seed=42):
    torch.manual_seed(seed)
    model = CatDogCNN()
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    return model, optimizer


# @desc Generates a balanced synthetic RGB batch (B, 3, 32, 32) of cat (label=0) and dog (label=1) image tensors with separable spatial/color features.
# @out images: Tensor[B, 3, 32, 32] - Normalized RGB cat/dog image batch
# @out labels: Tensor[B] (int64) - Ground-truth class indices (0=cat, 1=dog)
# @group Data | Input Batch
# @color blue
# @example load_catdog_batch(8, seed=7) => (Tensor[8,3,32,32], Tensor[8])
# @example load_catdog_batch(2, seed=1) => (Tensor[2,3,32,32], tensor([0, 1]))
# @note Cats have warm horizontal ear/whisker bands; dogs have cool vertical snout/blob patterns.
def load_catdog_batch(batch_size=16, seed=7):
    gen = torch.Generator().manual_seed(seed)
    images = torch.randn(batch_size, 3, 32, 32, generator=gen) * 0.25
    labels = torch.tensor([i % 2 for i in range(batch_size)], dtype=torch.long)
    for i in range(batch_size):
        if labels[i] == 0:  # Cat pattern: bright top-corner triangles + warm red channel
            images[i, 0, 4:14, 4:12] += 1.2
            images[i, 0, 4:14, 20:28] += 1.2
            images[i, 1, 16:20, 6:26] += 0.8
        else:  # Dog pattern: wide central snout + cool blue channel
            images[i, 2, 10:26, 8:24] += 1.3
            images[i, 1, 8:24, 12:20] += 0.7
    return images, labels


# @desc Runs the CNN forward pass in training mode to produce raw class logits of shape (B, 2).
# @out logits: Tensor[B, 2] - Unnormalized class scores [cat_score, dog_score]
# @reads model: forward pass weights
# @group Train Step | Forward
# @color blue
# @example forward_pass(model, Tensor[8,3,32,32]) => Tensor[8, 2]
def forward_pass(model: CatDogCNN, images):
    model.train()
    logits = model(images)
    return logits


# @desc Computes multi-class CrossEntropyLoss between predicted logits and ground-truth cat/dog labels.
# @out loss: Tensor[] (scalar float) - CrossEntropyLoss value for backprop
# @group Train Step | Loss
# @color amber
# @example compute_loss(Tensor[8,2], Tensor[8]) => scalar loss Tensor (> 0)
def compute_loss(logits, labels):
    loss = F.cross_entropy(logits, labels)
    return loss


# @desc Zeroes gradients, runs loss.backward(), updates CNN weights via optimizer.step(), and returns total gradient L2 norm.
# @out grad_norm: float - Total L2 norm of all parameter gradients after backward()
# @writes model: update weights (Adam), optimizer: update momentum
# @reads model: read gradients, optimizer: read momentum
# @group Train Step | Backprop
# @color red
# @example backward_update(model, optimizer, loss) => grad_norm (float >= 0)
# @note Mutates model.parameters() and optimizer momentum buffers in-place.
def backward_update(model, optimizer, loss):
    optimizer.zero_grad()
    loss.backward()
    total_sq = sum(float(p.grad.detach().pow(2).sum()) for p in model.parameters() if p.grad is not None)
    optimizer.step()
    grad_norm = round(total_sq ** 0.5, 4)
    return grad_norm


# @desc Logs step loss and batch accuracy into the global TRAIN_HISTORY store and returns the step summary dict.
# @out step_metrics: dict - {"loss": float, "acc": float} for the current training step
# @writes TRAIN_HISTORY: append loss & acc
# @group Train Step | Logging
# @color teal
# @example record_metrics(loss, logits, labels) => {"loss": 0.42, "acc": 0.875}
def record_metrics(loss, logits, labels):
    preds = logits.detach().argmax(dim=1)
    acc = float((preds == labels).float().mean().item())
    loss_val = round(float(loss.detach().item()), 4)
    TRAIN_HISTORY["steps"] += 1
    TRAIN_HISTORY["losses"].append(loss_val)
    TRAIN_HISTORY["accuracies"].append(round(acc, 4))
    if acc > TRAIN_HISTORY["best_acc"]:
        TRAIN_HISTORY["best_acc"] = round(acc, 4)
    step_metrics = {"loss": loss_val, "acc": round(acc, 4)}
    return step_metrics


# @desc Executes one full PyTorch training iteration: forward_pass -> compute_loss -> backward_update -> record_metrics.
# @out step_metrics: dict - {"loss": float, "acc": float} for the current training step
# @writes model: update weights (Adam), optimizer: update momentum, TRAIN_HISTORY: append loss & acc
# @reads model: forward & backprop, optimizer: read lr/momentum
# @group Training Loop | Backprop
# @color orange
# @example train_step(model, optimizer, images, labels) => {"loss": 0.31, "acc": 0.9375}
# @note Zoom into this subsystem to inspect the forward/loss/backward/logging signal flow.
def train_step(model, optimizer, images, labels):
    logits = forward_pass(model, images)
    loss = compute_loss(logits, labels)
    grad_norm = backward_update(model, optimizer, loss)
    step_metrics = record_metrics(loss, logits, labels)
    return step_metrics


# @desc Runs eval-mode inference (no_grad + softmax) on a single (1, 3, 32, 32) image tensor and returns predicted class + confidence.
# @out prediction: dict - {"label": "cat"|"dog", "confidence": float, "probs": [p_cat, p_dog]}
# @reads model: eval inference weights
# @group Inference | Prediction
# @color green
# @example predict_class(model, cat_tensor) => {"label": "cat", "confidence": 0.98, "probs": [0.98, 0.02]}
# @example predict_class(model, dog_tensor) => {"label": "dog", "confidence": 0.97, "probs": [0.03, 0.97]}
# @note Switches model to eval() and disables autograd for zero-overhead inference.
def predict_class(model, sample_image):
    model.eval()
    with torch.no_grad():
        logits = model(sample_image)
        probs = F.softmax(logits, dim=1)[0]
        cls_idx = int(probs.argmax().item())
        prediction = {
            "label": CLASS_NAMES[cls_idx],
            "confidence": round(float(probs[cls_idx].item()), 4),
            "probs": [round(float(probs[0].item()), 4), round(float(probs[1].item()), 4)],
        }
    return prediction


# @desc Reads the global TRAIN_HISTORY store and returns a compact final training report.
# @out report: dict - {"steps": int, "final_loss": float, "best_acc": float} summary from TRAIN_HISTORY
# @reads TRAIN_HISTORY: read losses & best_acc
# @group Reporting | Summary
# @color teal
# @example summarize_training() => {"steps": 12, "final_loss": 0.05, "best_acc": 1.0}
def summarize_training():
    report = {
        "steps": TRAIN_HISTORY["steps"],
        "final_loss": TRAIN_HISTORY["losses"][-1] if TRAIN_HISTORY["losses"] else None,
        "best_acc": TRAIN_HISTORY["best_acc"],
    }
    return report


# @desc End-to-end PyTorch Cat/Dog CNN pipeline: builds model & optimizer, loads RGB batch, runs training loop (updating global model/optimizer/history), classifies a test sample, and reports metrics.
# @entry
# @example run_catdog_pipeline(epochs=10, batch_size=16) => (prediction, report)
def run_catdog_pipeline(epochs=10, batch_size=16):
    TRAIN_HISTORY["steps"] = 0
    TRAIN_HISTORY["losses"] = []
    TRAIN_HISTORY["accuracies"] = []
    TRAIN_HISTORY["best_acc"] = 0.0

    model, optimizer = build_model_and_opt(0.01, seed=42)
    images, labels = load_catdog_batch(batch_size, seed=7)

    for _ in range(epochs):
        step_metrics = train_step(model, optimizer, images, labels)

    prediction = predict_class(model, images[:1])
    report = summarize_training()
    return prediction, report


if __name__ == "__main__":
    pred, rep = run_catdog_pipeline(epochs=12, batch_size=16)
    print("Prediction:", pred)
    print("Report:", rep)
