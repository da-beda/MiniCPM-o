# MiniCPM-o 5.5 on the DGX Sparks (SparkOmni, Docker)

This folder deploys **MiniCPM-o 5.5** on one DGX Spark (`spark-3f18`, GB10 / SM121)
as a self-contained, opt-in Docker Compose stack, and exposes it to **yoga** via an
SSH tunnel. Nothing starts at boot and nothing is installed system-wide: stop with
`minicpm-o down`, remove with `minicpm-o remove`.

## What runs

[SparkOmni](../../sparkomni) (`da-beda/sparkomni` fork, pinned at `038c412`)
is a native C++20/CUDA SM121 server for one DGX Spark with the NVFP4
[`Enntity/MiniCPM-o-5_5-NVFP4-Sparkle`](https://huggingface.co/Enntity/MiniCPM-o-5_5-NVFP4-Sparkle)
checkpoint derived from `openbmb/MiniCPM-o-5_5` (Apache-2.0):

| Service | Image | Role | Port |
|---|---|---|---|
| `engine` | `sparkomni-engine:0.3.0` | native `sparkomni-server` (NVFP4 35B-A3B, 256K ctx, full duplex, 8 KV banks) | internal `8018` |
| `token2wav` | `sparkomni-token2wav:0.3.0` | 24 kHz streaming Token2Wav vocoder | internal `8019` |
| `studio` | `sparkomni-engine:0.3.0` | Live Studio web UI + same-origin API gateway | loopback `127.0.0.1:8080` on the Spark |

The engine's container image includes the gateway and web UI, so `studio` runs
`gateway/omni_gateway.py` from the same image. Only `127.0.0.1:8080` on the Spark is
published; `engine` and `token2wav` are reachable only on the Compose network.

Why not the official Python `minicpmo-serve` + BF16 checkpoint? That needs ~72 GB
weights and ~30 tok/s on a Spark, whereas the SparkOmni NVFP4 pack is ~25 GB on
disk, ~40.5 GiB resident and ~120–150 tok/s, which makes real-time full-duplex
(video + 24 kHz speech + barge-in) comfortable on one GB10.

## From yoga

The launcher lives in `~/.local/bin/minicpm-o` (copy of `./minicpm-o` in this folder).
It assumes `~/.ssh/config` has host aliases `spark-3f18` (host) and `spark-4a34`
(second Spark, used only to check for running two-Spark models).

```bash
minicpm-o up       # start containers on spark-3f18 + SSH tunnel 127.0.0.1:18080 -> :8080
minicpm-o open     # open Live Studio in yoga's browser
minicpm-o status   # stack + tunnel health
minicpm-o logs     # follow container logs
minicpm-o down     # stop containers, release GPU/unified memory on the Spark
minicpm-o remove   # delete containers, images, 25 GB model pack, ~/minicpm-o
```

Open **http://127.0.0.1:18080** after `minicpm-o up`. That's a localhost URL on
yoga, hence a browser secure context: the Live Studio page can use the laptop's
webcam and microphone while the Spark does all inference.

The gateway's OpenAI-compatible API is also reachable while the tunnel is up:

```bash
curl -s http://127.0.0.1:18080/v1/chat/completions \
  -H 'content-type: application/json' \
  -d '{"model":"sparkomni","messages":[{"role":"user","content":"Say hi."}]}'
```

## Coexistence with the two-Spark models

`spark-3f18` and `spark-4a34` are paired for DeepSeek-V4.1-Flash, GLM-5.3-Flash,
and NemoChonk Flash; those jobs need **both** Sparks and a memory floor. SparkOmni
holds ~40.5 GiB UVA on `spark-3f18` (plus a few GiB for the vocoder), so:

- the Compose services use `restart: "no"` — they never come back at boot;
- `minicpm-o up` checks both Sparks for running `glm53*`, `dsv41*`, or `nemochonk*`
  containers and refuses to start while one is loaded;
- **run `minicpm-o down` before loading a two-Spark model** (llama-swap will not know
  about SparkOmni and would otherwise fail its memory floor).

`spark-3f18` was chosen over `spark-4a34` because it is the idle worker (no Caddy /
Imagination Studio / sparkDash) and has ~1.5 TB free disk.

## Layout

On `spark-3f18`:

```
~/minicpm-o/
├── docker-compose.yml
├── models/minicpmo-5.5-nvfp4.sparkle/   # 25 GB, SHA-256 verified, mounted read-only
├── sparkomni/                           # da-beda/sparkomni @ 038c412
├── fetch.log, build.log, t2w-build.log
└── setup-spark.sh
```

On yoga:

```
~/.ssh/config                     # spark-4a34 / spark-3f18 aliases (key: ~/.ssh/id_ed25519)
~/.local/bin/minicpm-o            # launcher
~/.local/state/minicpm-o/ssh.sock # tunnel control socket while up
~/Projects/MiniCPM-o/
├── sparkomni/                    # git submodule -> da-beda/sparkomni
└── deploy/sparkomni/             # this folder (compose, launcher, setup, README)
```

## Footprint & cleanup

Installed footprint on `spark-3f18` (nothing outside `~/minicpm-o` and Docker):

- `~/minicpm-o/` — ~24 GB (almost all the verified model pack)
- two tagged Docker images: `sparkomni-engine:0.3.0` and `sparkomni-token2wav:0.3.0`
- no system packages installed, no named volumes, no base images or BuildKit cache
  left behind (build-only images/cache were pruned after building; `setup-spark.sh`
  does the same on future installs)
- while running: three containers + one Docker network (`minicpm-o_minicpm`)
- on `spark-4a34`: only one line added to `~/.ssh/authorized_keys` for yoga

On yoga: the launcher (`~/.local/bin/minicpm-o`), its tunnel socket under
`~/.local/state/minicpm-o/`, and the `spark-*` SSH aliases in `~/.ssh/config`.
No model, Node/Python packages, or services are installed on yoga.

- `minicpm-o down` removes the containers and network and releases GPU/unified
  memory; images and the model pack stay for a fast restart.
- `minicpm-o remove` deletes the containers, network, both runtime images, any
  build-only base images and BuildKit cache, `~/minicpm-o`, `~/.cache/sparkomni`,
  the tunnel state, and the installed launcher on yoga, then verifies the Spark
  has no `minicpm`/`sparkomni` files, containers, networks, or images left.
  It keeps only SSH access and the deploy files in this git repo (reinstall with
  `setup-spark.sh`).

## Reinstall / move to another Spark

From the Spark with this folder copied over:

```bash
./setup-spark.sh
docker compose -f ~/minicpm-o/docker-compose.yml up -d
```

Or manually:

```bash
git clone https://github.com/da-beda/sparkomni.git ~/minicpm-o/sparkomni
cd ~/minicpm-o/sparkomni && git checkout --detach 038c4123271ed7a863645a3915643cc532ddda5f
docker tag "$(./install/build.sh --tag)" sparkomni-engine:0.3.0
./install/fetch.sh ~/minicpm-o/models/minicpmo-5.5-nvfp4.sparkle
docker build -f install/Dockerfile.token2wav -t sparkomni-token2wav:0.3.0 .
```

Our `da-beda/sparkomni` fork carries two small patches on top of upstream v0.3.0:

- `b31e300` — `install/Dockerfile.token2wav` defaults to
  `nvcr.io/nvidia/pytorch:26.07-py3` (verified on GB10) and installs `torchaudio`,
  which NGC 26.07 dropped but `minicpmo-utils` imports.
- `038c412` — `gateway/token2wav_service.py` warms the 25-code streaming vocoder path
  at startup (first-call CUDA kernel setup takes ~8 s; later chunks are ~0.4–0.7 s).

The `install/build.sh --docker` engine image uses CUDA 13.5 in-image and compiles for
`sm_121a`.

## Verified (2026-12-31, `spark-3f18`)

- `minicpm-o up` clean start ≈ 24 s including vocoder warmup; `down` returns the
  Spark to ~5 GiB used / ~116 GiB available.
- `/health`: 256K ctx, 8 KV banks, DSpark + Audio + Vision + TTS loaded,
  `attention_mode=smq2_fp8`, Token2Wav enabled (24 kHz, fp16, 10 steps).
- `install/smoke.py` passed end-to-end: chat, SSE, B=4 concurrency (169 tok/s agg),
  Bank-0 duplex pin guard, `/v1/duplex/step`, and barge-in.
- `/v1/audio/speak` returned a 24 kHz mono PCM16 WAV (first streaming path ~0.7 s
  after startup warmup).

## Security

Because only `127.0.0.1:8080` is published on the Spark and access is through SSH,
no API key is configured. Do **not** expose the gateway unauthenticated: it fronts
`/v1/duplex/voice` and `/v1/chat/completions`. If LAN exposure is needed later,
bind a LAN/TLS address and set `SPARKOMNI_API_KEY` / `--api-key` on the engine.

## Upstream

- [Enntity/sparkomni](https://github.com/Enntity/sparkomni) — Apache-2.0
- [Enntity/MiniCPM-o-5_5-NVFP4-Sparkle](https://huggingface.co/Enntity/MiniCPM-o-5_5-NVFP4-Sparkle) — Apache-2.0
- [openbmb/MiniCPM-o-5_5](https://huggingface.co/openbmb/MiniCPM-o-5_5) — Apache-2.0
