#!/usr/bin/env bash
# One-time setup of the MiniCPM-o / SparkOmni Docker stack on a DGX Spark.
#
# Run on the Spark (as nvidia, with docker + nvidia runtime + git + tmux + curl).
# Installs everything under ~/minicpm-o:
#   sparkomni/                          pinned da-beda/sparkomni checkout
#   models/minicpmo-5.5-nvfp4.sparkle/  SHA-256-verified NVFP4 checkpoint (~25 GB)
#   docker-compose.yml, idle_watchdog.py, memavail.sh  copied from this folder
# Images built: sparkomni-engine:0.3.0, sparkomni-token2wav:0.3.0
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
dest="${MINICPM_O_DIR:-$HOME/minicpm-o}"
sparkomni_repo="${SPARKOMNI_REPO:-https://github.com/da-beda/sparkomni.git}"
sparkomni_commit="${SPARKOMNI_COMMIT:-038c4123271ed7a863645a3915643cc532ddda5f}"

mkdir -p "$dest/models"

pytorch_preexisting=0
docker image inspect nvcr.io/nvidia/pytorch:26.07-py3 >/dev/null 2>&1 && pytorch_preexisting=1
python_preexisting=0
docker image inspect python@sha256:4840d514c583a4d3d8cad3940e68dee6f0f6f3635c12fcd0a3d74c21a5b93a54 >/dev/null 2>&1 && python_preexisting=1

if [[ ! -d "$dest/sparkomni/.git" ]]; then
  git clone "$sparkomni_repo" "$dest/sparkomni"
fi
git -C "$dest/sparkomni" fetch -q origin main || git -C "$dest/sparkomni" fetch -q origin "$sparkomni_commit" || true
git -C "$dest/sparkomni" -c advice.detachedHead=false checkout -q --detach "$sparkomni_commit"

echo "[setup] building sparkomni-engine image (CUDA 13.5 SM121, ~25 s native / several min in Docker)..."
engine_tag=$("$dest/sparkomni/install/build.sh" --tag)
"$dest/sparkomni/install/build.sh" --docker
docker tag "$engine_tag" sparkomni-engine:0.3.0
docker image rm "$engine_tag" >/dev/null 2>&1 || true

echo "[setup] fetching and verifying NVFP4 checkpoint (~25 GB)..."
"$dest/sparkomni/install/fetch.sh" "$dest/models/minicpmo-5.5-nvfp4.sparkle"

echo "[setup] building token2wav vocoder image..."
docker build -f "$dest/sparkomni/install/Dockerfile.token2wav" \
  -t sparkomni-token2wav:0.3.0 "$dest/sparkomni"

for f in docker-compose.yml idle_watchdog.py memavail.sh; do
  if [[ "$(readlink -f "$here/$f")" != "$(readlink -f "$dest/$f" 2>/dev/null || true)" ]]; then
    cp "$here/$f" "$dest/$f"
  fi
done

# Keep the Spark clean: drop build-only images/cache, keep the two runtime images.
# Only remove base images this run pulled (do not touch pre-existing ones).
if [[ "$pytorch_preexisting" == 0 ]]; then
  docker image rm nvcr.io/nvidia/pytorch:26.07-py3 >/dev/null 2>&1 || true
fi
if [[ "$python_preexisting" == 0 ]]; then
  docker image rm python@sha256:4840d514c583a4d3d8cad3940e68dee6f0f6f3635c12fcd0a3d74c21a5b93a54 >/dev/null 2>&1 || true
fi
docker builder prune -af >/dev/null 2>&1 || true

echo
echo "[setup] done: $dest"
echo "[setup] build-only images and BuildKit cache cleaned"
docker images --format '{{.Repository}}:{{.Tag}} {{.Size}}' | grep -E 'sparkomni' || true
echo "From yoga: minicpm-o up"
