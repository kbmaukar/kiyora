#!/bin/sh
# Install Kiyora for the current user without sudo.
#
# Usage:
#   curl --proto '=https' --tlsv1.2 -LsSf \
#     https://raw.githubusercontent.com/variable-hq/kiyora/main/install.sh | sh
#
# Optional:
#   sh install.sh --start        install, then launch the UI
#   KIYORA_REF=v1.0.0 sh install.sh
#   KIYORA_INSTALL_DIR=... KIYORA_BIN_DIR=... sh install.sh

set -eu

repo_url="${KIYORA_REPO_URL:-https://github.com/variable-hq/kiyora.git}"
ref="${KIYORA_REF:-main}"
python_version="${KIYORA_PYTHON:-3.12}"
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
install_dir="${KIYORA_INSTALL_DIR:-$data_home/kiyora}"
bin_dir="${KIYORA_BIN_DIR:-$HOME/.local/bin}"
start_after=0

usage() {
  cat <<'EOF'
Usage: install.sh [--start]

Installs Kiyora into the current user's XDG data directory and links the
kiyora command into ~/.local/bin (or KIYORA_BIN_DIR).

  --start   launch `kiyora start` after installation
  -h, --help  show this help
EOF
}

for arg in "$@"; do
  case "$arg" in
    --start) start_after=1 ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'error: unknown option: %s\n' "$arg" >&2; exit 2 ;;
  esac
done

case "$(uname -s)" in
  Linux|Darwin) ;;
  *)
    printf 'error: install.sh supports Linux and macOS; on Windows use WSL.\n' >&2
    exit 1
    ;;
esac

source_url="git+${repo_url}@${ref}"

if command -v uv >/dev/null 2>&1; then
  mkdir -p "$install_dir"
  if [ ! -x "$install_dir/venv/bin/python" ]; then
    uv venv --python "$python_version" "$install_dir/venv"
  fi
  uv pip install --python "$install_dir/venv/bin/python" --upgrade "$source_url"
else
  python_bin=""
  for candidate in "python${python_version}" python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'; then
        python_bin="$candidate"
        break
      fi
    fi
  done
  if [ -z "$python_bin" ]; then
    printf 'error: Python %s or newer is required (or install uv).\n' "$python_version" >&2
    exit 1
  fi
  mkdir -p "$install_dir"
  if [ ! -x "$install_dir/venv/bin/python" ]; then
    "$python_bin" -m venv "$install_dir/venv"
  fi
  "$install_dir/venv/bin/python" -m pip install --upgrade "$source_url"
fi

mkdir -p "$bin_dir"
ln -sfn "$install_dir/venv/bin/kiyora" "$bin_dir/kiyora"
"$bin_dir/kiyora" --help >/dev/null

printf 'Kiyora installed at %s\n' "$install_dir"
case ":${PATH}:" in
  *":${bin_dir}:"*) ;;
  *)
    printf 'Add %s to PATH, or use the full path below:\n' "$bin_dir"
    printf '  export PATH="%s:$PATH"\n' "$bin_dir"
    ;;
esac

if [ "$start_after" -eq 1 ]; then
  exec "$bin_dir/kiyora" start
fi
printf 'Start Kiyora with:\n  kiyora start\n'
