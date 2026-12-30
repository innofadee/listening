#!/usr/bin/env bash
set -euo pipefail

# Bootstrap the Python ML (Machine Learning) environment for Listening on a new computer.
# Installs large ML libraries outside the git repo & Nix store (default: ~/.local/share/listening/).
#
# Usage:
#   nix develop path:. -c bash scripts/setup-ml.sh
#
# Optional env vars:
#   LISTENING_DATA_DIR=/path/to/data   (default: $HOME/.local/share/listening)
#   VENV_DIR=/path/to/venv             (default: $LISTENING_DATA_DIR/venv)
#   MUSCRIPTOR_DIR=/path/to/muscriptor (default: $LISTENING_DATA_DIR/muscriptor)

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="${LISTENING_DATA_DIR:-$HOME/.local/share/listening}"
VENV_DIR="${VENV_DIR:-$DATA_DIR/venv}"
MUSCRIPTOR_DIR="${MUSCRIPTOR_DIR:-$DATA_DIR/muscriptor}"
PATCH_FILE="$ROOT_DIR/scripts/patches/muscriptor-cpu-load.patch"

mkdir -p "$DATA_DIR"

echo "🎧 Setting up Listening ML virtualenv at: $VENV_DIR"
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip
if [ -w "$ROOT_DIR" ]; then
  "$VENV_DIR/bin/pip" install -e "$ROOT_DIR[all]" mido
else
  SRC_DIR="$DATA_DIR/src"
  echo "Source dir is read-only (Nix store); staging writable copy at: $SRC_DIR"
  rm -rf "$SRC_DIR"
  mkdir -p "$SRC_DIR"
  cp -r "$ROOT_DIR/listening" "$ROOT_DIR/tools" "$ROOT_DIR/pyproject.toml" "$ROOT_DIR/README.md" "$SRC_DIR/"
  chmod -R u+w "$SRC_DIR"
  "$VENV_DIR/bin/pip" install "$SRC_DIR[all]" mido
fi

if [ ! -d "$MUSCRIPTOR_DIR" ]; then
  echo "Cloning MuScriptor into: $MUSCRIPTOR_DIR"
  git clone https://github.com/muscriptor/muscriptor.git "$MUSCRIPTOR_DIR"
fi

if [ -f "$PATCH_FILE" ]; then
  if git -C "$MUSCRIPTOR_DIR" apply --check "$PATCH_FILE" 2>/dev/null; then
    echo "Applying 8GB VRAM bfloat16 CPU-first loading patch..."
    git -C "$MUSCRIPTOR_DIR" apply "$PATCH_FILE"
  else
    echo "Patch already applied (or upstream changed) — skipping."
  fi
fi

"$VENV_DIR/bin/pip" install -e "$MUSCRIPTOR_DIR"

# Auto-detect AMD ROCm GPU when no NVIDIA GPU is present so PyTorch doesn't fall back to CPU.
if [ -n "${TORCH_INDEX_URL:-}" ]; then
  echo "Installing PyTorch from TORCH_INDEX_URL=$TORCH_INDEX_URL ..."
  "$VENV_DIR/bin/pip" install --force-reinstall torch torchaudio --index-url "$TORCH_INDEX_URL"
elif ! command -v nvidia-smi >/dev/null 2>&1 && [ -e /dev/kfd ] && grep -qs "DRIVER=amdgpu" /sys/class/drm/card*/device/uevent; then
  if "$VENV_DIR/bin/python" -c "import torch; raise SystemExit(0 if getattr(torch.version, 'hip', None) else 1)" 2>/dev/null; then
    echo "✓ PyTorch ROCm build already installed."
  else
    ROCM_INDEX="${LISTENING_ROCM_INDEX:-https://download.pytorch.org/whl/rocm7.2}"
    echo "Detected AMD GPU (/dev/kfd + amdgpu); installing PyTorch ROCm wheel from: $ROCM_INDEX"
    "$VENV_DIR/bin/pip" uninstall -y torch torchaudio torchvision >/dev/null 2>&1 || true
    "$VENV_DIR/bin/pip" install torch torchaudio --index-url "$ROCM_INDEX"
  fi
fi

echo ""
echo "✓ Done! Heavy ML packages installed in: $VENV_DIR"
echo "  Patched MuScriptor repo:             $MUSCRIPTOR_DIR"
echo ""

# Optional interactive HuggingFace login (never hardcode tokens in code/git!)
HF_BIN="$VENV_DIR/bin/hf"
if [ -x "$HF_BIN" ]; then
  if "$HF_BIN" auth whoami >/dev/null 2>&1; then
    echo "✓ HuggingFace already logged in."
  elif [ -n "${HF_TOKEN:-}" ]; then
    echo "Logging into HuggingFace using HF_TOKEN environment variable..."
    "$HF_BIN" auth login --token "$HF_TOKEN"
  elif [ -t 0 ]; then
    echo "One-time HuggingFace authorization for MuScriptor-large:"
    echo "  1. Accept CC BY-NC 4.0 license: https://huggingface.co/MuScriptor/muscriptor-large"
    echo "  2. Create a Read token:         https://huggingface.co/settings/tokens"
    read -r -p "Run HuggingFace login now? [y/N] " ans
    if [[ "$ans" =~ ^[Yy]$ ]]; then
      "$HF_BIN" auth login
    else
      echo "Skipped. You can run later:  $HF_BIN auth login"
    fi
  else
    echo "Next (one-time HuggingFace login):  $HF_BIN auth login"
  fi
fi
