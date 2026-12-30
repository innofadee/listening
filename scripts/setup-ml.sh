#!/usr/bin/env bash
set -euo pipefail

# Bootstrap the Python ML virtualenv for Listening on a new machine.
# Run inside `nix develop`:  nix develop -c bash scripts/setup-ml.sh
#
# Optional env vars:
#   VENV_DIR=/path/to/venv   (default: ./.venv)
#   TORCH_BACKEND=rocm|cuda|cpu  (default: auto-detect)

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${VENV_DIR:-$ROOT_DIR/.venv}"

echo "🎧 Setting up Listening ML virtualenv at: $VENV_DIR"
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -e "$ROOT_DIR[all]" mido

if [ -d "$ROOT_DIR/_work/muscriptor" ]; then
  echo "Installing local patched MuScriptor..."
  "$VENV_DIR/bin/pip" install -e "$ROOT_DIR/_work/muscriptor"
fi

echo "✓ Done! Heavy ML packages installed in $VENV_DIR"
echo "  (For MuScriptor-large, log in once via: huggingface-cli login)"
