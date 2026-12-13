# Lab 7 (Alternative): GPU Serving with vLLM on LocalStack Pro

## 0. Introduction & GCP → AWS (LocalStack Pro) Resource Mapping

This guide explains how to deploy **Lab 7: GPU Serving with vLLM** locally using **LocalStack Pro** (to emulate AWS services) on a personal machine (8GB VRAM).

### GCP → AWS (LocalStack Pro) Mapping

| Lab 7 (GCP) | LocalStack Pro (AWS) | Role in the System |
| :--- | :--- | :--- |
| **Compute Engine GPU VM** (`g2-standard-8`, L4 24GB) | **Amazon EC2** (LocalStack Pro Docker-backed VM) | Runs the vLLM OpenAI-compatible server inside an EC2 instance |
| **Google Cloud Storage (GCS)** (`gs://...-vllm-weights`) | **Amazon S3** (`s3://vllm-weights`) | Stores `Qwen/Qwen3.5-4B` model weights to avoid re-downloading from Hugging Face on every startup |
| **Cloud Run Job** (`download-weights`) | **Script / AWS CLI** | Downloads model weights from Hugging Face and uploads them to the LocalStack S3 bucket |
| **Cloud Run Service** (Serverless GPU + GCS FUSE) | **Docker Container + S3 Sync** | Syncs weights from S3 into `/models` and serves `/v1/chat/completions` on port `8000` |
| **IAM Service Account** (`roles/storage.objectAdmin`) | **IAM Role & Policy** | Grants read/write access to the `vllm-weights` S3 bucket |

---

### 0.1. Optimizing for an 8GB VRAM GPU with `Qwen/Qwen3.5-4B` (4-bit Quantization)

Because a local GPU typically has **8GB VRAM** (instead of the 24GB NVIDIA L4 on GCP), we cannot run `Qwen/Qwen3.5-9B` (FP8 requires ~9GB just for weights). Instead, we use **`Qwen/Qwen3.5-4B`** with **4-bit quantization**:

- **Estimated VRAM usage:**
  - `Qwen/Qwen3.5-4B` in BF16: ~8 GB (leaves no room for the KV cache).
  - `Qwen/Qwen3.5-4B` in **4-bit (`bitsandbytes`)**: only **2.5 – 3.5 GB VRAM** for weights, leaving ~4.5 GB for the KV cache and OS overhead.
- **Key vLLM flags for 8GB GPUs:**
  - `--quantization bitsandbytes` & `--load-format bitsandbytes`: Enables 4-bit quantization on-the-fly when loading from Hugging Face.
  - `--max-model-len 4096`: Caps context length at 4096 tokens to prevent KV cache OOM.
  - `--gpu-memory-utilization 0.85`: Limits vLLM to 85% of VRAM (prevents OOM from Windows/OS display processes).
  - `--enforce-eager`: Disables CUDA graph capture to save ~0.5–1 GB VRAM and speed up startup.
  - `--reasoning-parser qwen3`: Preserves Qwen3.5's `<think>...</think>` reasoning parser.

---

### 0.2. Prerequisites

1. [Docker Desktop](https://docs.docker.com/desktop/) (with WSL2 backend on Windows) and **NVIDIA Container Toolkit** installed.
2. **LocalStack CLI**, **AWS CLI (`aws`)**, and a **LocalStack Pro Auth Token** (`LOCALSTACK_AUTH_TOKEN`).
3. Python + `huggingface_hub` (or `uv` / `pip`) for downloading model weights in Part 2.

---

## 1. Start LocalStack Pro

Start LocalStack Pro in the background with Docker-backed EC2 enabled:

```bash
export LOCALSTACK_AUTH_TOKEN="your-auth-token"
export EC2_VM_MANAGER=docker
localstack start -d
```

Check service status on port `4566`:

```bash
localstack status services
```

Configure AWS environment variables (if using `lstk aws`, the `http://localhost:4566` endpoint is configured automatically):

```bash
export AWS_ACCESS_KEY_ID="test"
export AWS_SECRET_ACCESS_KEY="test"
export AWS_DEFAULT_REGION="us-east-1"
```

---

## 2. Part 1: Run vLLM on a LocalStack EC2 Instance (Simulating Compute Engine VM)

This mirrors the original lab's Compute Engine VM workflow: create a key pair, configure a security group, launch an EC2 instance, SSH into it, and run vLLM.

> **Note on GPU passthrough:** LocalStack's Docker-backed EC2 (`EC2_VM_MANAGER=docker`) spawns a real container for the EC2 instance, but it does not automatically pass `--gpus all` to that container. If your EC2 container does not have GPU access, vLLM will fall back to CPU (or fail if CUDA is required). To run vLLM with GPU inside the EC2 instance, ensure Docker-in-Docker or NVIDIA runtime is configured as default in your Docker daemon, or test the EC2 provisioning workflow and SSH connection as shown below.

### 2.1. Create Key Pair and Security Group

Create an SSH key pair:

```bash
lstk aws ec2 create-key-pair \
    --key-name vllm-key \
    --query 'KeyMaterial' \
    --output text > vllm-key.pem
chmod 400 vllm-key.pem
```

Create a security group and allow SSH (port `22`) and vLLM API (port `8000`):

```bash
SG_ID=$(lstk aws ec2 create-security-group \
    --group-name vllm-sg \
    --description "Security group for vLLM EC2 instance" \
    --query 'GroupId' \
    --output text)

lstk aws ec2 authorize-security-group-ingress \
    --group-id "$SG_ID" \
    --protocol tcp \
    --port 22 \
    --cidr 0.0.0.0/0

lstk aws ec2 authorize-security-group-ingress \
    --group-id "$SG_ID" \
    --protocol tcp \
    --port 8000 \
    --cidr 0.0.0.0/0
```

### 2.2. Launch the EC2 Instance

Launch an Ubuntu-based EC2 instance on LocalStack:

```bash
INSTANCE_ID=$(lstk aws ec2 run-instances \
    --image-id ami-024f768332f0 \
    --instance-type g4dn.xlarge \
    --key-name vllm-key \
    --security-group-ids "$SG_ID" \
    --query 'Instances[0].InstanceId' \
    --output text)

echo "Launched EC2 Instance: $INSTANCE_ID"
```

Wait for the instance to be running and retrieve its IP/port details:

```bash
lstk aws ec2 describe-instances \
    --instance-ids "$INSTANCE_ID" \
    --query 'Reservations[0].Instances[0].{State:State.Name,PublicIp:PublicIpAddress,PrivateIp:PrivateIpAddress}'
```

### 2.3. SSH into the EC2 Instance and Start vLLM

Connect to the EC2 instance via SSH (check the mapped SSH port from `docker ps` if LocalStack maps port 22 to a host port):

```bash
ssh -i vllm-key.pem -L 8000:localhost:8000 ubuntu@<EC2_PUBLIC_IP>
```

Inside the EC2 instance, start the vLLM server with `Qwen/Qwen3.5-4B` (FP8 quantization):

```bash
docker run --rm --gpus all \
    --name vllm-qwen-local \
    -v ~/.cache/huggingface:/root/.cache/huggingface \
    -p 8000:8000 \
    vllm/vllm-openai:nightly \
    --model Qwen/Qwen3.5-4B \
    --limit-mm-per-prompt '{"image":0,"video":0}' \
    --reasoning-parser qwen3 \
    --max-model-len 2048 \
    --max-num-seqs 4 \
    --gpu-memory-utilization 0.85 \
    --quantization fp8 \
    --enforce-eager
```

*(If running this command directly from Windows Git Bash instead of inside the Linux EC2 container, prefix it with `MSYS_NO_PATHCONV=1`.)*

> **Note:** The first run will download `vllm/vllm-openai:nightly` and the `Qwen/Qwen3.5-4B` weights (~8 GB on disk) into `~/.cache/huggingface`. Wait until the logs show `INFO:     Application startup complete.`.

### 2.4. Test the API

In another terminal on your local machine, send a request to `http://localhost:8000` (forwarded through the SSH tunnel):

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "Qwen/Qwen3.5-4B",
    "messages": [{"role": "user", "content": "What is vLLM and why is it useful?"}],
    "max_tokens": 2048,
    "temperature": 0.7
  }'
```

When finished with Part 1, stop the container inside the EC2 instance and terminate the EC2 instance:

```bash
lstk aws ec2 terminate-instances --instance-ids "$INSTANCE_ID"
```

---

## 3. Part 2: Store Weights on S3 (LocalStack) & Serve via Container

Instead of GCS + GCS FUSE + Cloud Run, we use **Amazon S3 on LocalStack Pro** as centralized weight storage.

### 3.1. Create S3 Bucket and IAM Policy

Create the `vllm-weights` bucket on LocalStack:

```bash
lstk aws s3 mb s3://vllm-weights
```

Create an IAM Policy allowing read/write access to `vllm-weights`:

```bash
lstk aws iam create-policy \
    --policy-name vllm-s3-access \
    --policy-document '{
      "Version": "2012-10-17",
      "Statement": [
        {
          "Effect": "Allow",
          "Action": ["s3:GetObject", "s3:PutObject", "s3:ListBucket"],
          "Resource": [
            "arn:aws:s3:::vllm-weights",
            "arn:aws:s3:::vllm-weights/*"
          ]
        }
      ]
    }'
```

### 3.2. Download Weights from Hugging Face and Upload to S3 (Replaces Cloud Run Job)

Download `Qwen/Qwen3.5-4B` to a temporary `./models_cache` directory and sync it to S3:

```bash
pip install huggingface_hub
python3 -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Qwen/Qwen3.5-4B', local_dir='./models_cache', local_dir_use_symlinks=False)"

lstk aws s3 sync ./models_cache s3://vllm-weights/qwen3.5-4b/
```

Verify the uploaded files in S3:

```bash
lstk aws s3 ls s3://vllm-weights/qwen3.5-4b/
```

### 3.3. Run vLLM Container from S3 Weights (Replaces Cloud Run Service)

Sync the weights from S3 to `./serving_models` (simulating the GCS FUSE mount step on container startup) and run vLLM pointing to `/models`:

```bash
mkdir -p ./serving_models
lstk aws s3 sync s3://vllm-weights/qwen3.5-4b/ ./serving_models

MSYS_NO_PATHCONV=1 docker run --rm --gpus all \
    --name vllm-qwen-service \
    -v "$(pwd)/serving_models:/models" \
    -p 8000:8000 \
    vllm/vllm-openai:nightly \
    --model /models \
    --limit-mm-per-prompt '{"image":0,"video":0}' \
    --reasoning-parser qwen3 \
    --max-model-len 2048 \
    --max-num-seqs 4 \
    --gpu-memory-utilization 0.85 \
    --quantization fp8 \
    --enforce-eager
```

**Why each updated flag is used (verified on 8GB VRAM, Windows):**

- `MSYS_NO_PATHCONV=1`: Disables Git Bash / MSYS2 automatic path conversion on Windows so `-v "$(pwd)/serving_models:/models"` mounts cleanly to `/models` instead of creating a mangled folder like `serving_models;D`. *(On PowerShell, omit this prefix and use `${PWD}` instead of `$(pwd)`.)*
- `--quantization fp8`: Replaces `--quantization bitsandbytes --load-format bitsandbytes` (which are no longer supported in newer `vllm/vllm-openai:nightly` builds). On Ada/Blackwell GPUs (e.g., RTX 40xx/50xx), FP8 cuts weight VRAM usage roughly in half with native hardware support.
- `--limit-mm-per-prompt '{"image":0,"video":0}'`: Disables vision/video inputs for `Qwen3.5-4B` (a multimodal model) so vLLM does not allocate and profile a large vision encoder cache (~16k tokens), which otherwise pushes 8GB GPUs over the limit.
- `--max-model-len 2048`: Caps context length at 2048 tokens to leave enough VRAM headroom for the KV cache.
- `--max-num-seqs 4`: Limits concurrent sequences (default is much higher), lowering peak activation and KV cache memory usage.
- `--gpu-memory-utilization 0.85`: Reserves 85% of VRAM for vLLM and leaves ~15% for Windows WDDM / display overhead so memory does not spill into slow Shared GPU Memory.
- `--enforce-eager`: Disables CUDA graph capture to save ~0.5–1 GB VRAM and speed up startup.

### 3.4. Test the Endpoint

Note that the model name is now `/models` (matching Part 2 of the original lab):

```bash
curl http://localhost:8000/v1/models
```

Send a test prompt:

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "/models",
    "messages": [{"role": "user", "content": "What is MLOps? Answer in two sentences."}],
    "max_tokens": 200
  }'
```

---

## 4. Cleanup

```bash
# Terminate the EC2 instance and clean up Part 1 resources
lstk aws ec2 terminate-instances --instance-ids "$INSTANCE_ID"
lstk aws ec2 delete-security-group --group-name vllm-sg
lstk aws ec2 delete-key-pair --key-name vllm-key

# Stop the vLLM container
docker stop vllm-qwen-service

# Delete the S3 bucket on LocalStack
lstk aws s3 rb s3://vllm-weights --force

# Remove local weight directories if no longer needed
rm -rf ./models_cache ./serving_models vllm-key.pem

# Stop LocalStack Pro
localstack stop
```

---

## 5. Troubleshooting

### 5.1. `ssh: connect to host 172.17.x.x port 22: Connection timed out` (Windows / Docker Desktop)

- **Cause:** On Windows (e.g. Git Bash / MINGW64) with Docker Desktop, the EC2 container's `PublicIp` (such as `172.17.0.3`) is an internal Docker bridge IP inside the WSL2 VM, which Windows cannot route to directly. Also, LocalStack EC2 containers do not publish port `22` to `localhost` by default.
- **Fix:** Use `docker exec` to open a shell directly inside the EC2 container:
  ```bash
  docker ps
  docker exec -it <ec2_container_id> bash
  ```

### 5.2. `nvidia-smi: command not found` inside the LocalStack EC2 container

- **Cause:** LocalStack's `EC2_VM_MANAGER=docker` does not automatically pass `--gpus all` when spawning the EC2 container, so the container has no GPU access.
- **Fix:**
  - **Recommended:** Run the vLLM container directly with `--gpus all` as shown in **Section 3.3**.
  - **Alternative:** Configure `"default-runtime": "nvidia"` in Docker Desktop (**Settings → Docker Engine**), then restart Docker Desktop and LocalStack.

### 5.3. `ModuleNotFoundError: No module named 'huggingface_hub'`

- **Cause:** `pip` and `python3` point to different Python environments (common on Windows when multiple Python installations or virtualenvs exist), so `pip install huggingface_hub` installed the package into a different environment than the one `python3` uses.
- **Fix:** Install using the same interpreter you run:
  ```bash
  python3 -m pip install huggingface_hub
  ```
  Or run directly with `uv`:
  ```bash
  uv run --with huggingface_hub python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Qwen/Qwen3.5-4B', local_dir='./models_cache')"
  ```

### 5.4. Git Bash creates a folder named `serving_models;D`

- **Cause:** Git Bash (MSYS2) on Windows automatically rewrites POSIX-looking arguments such as `-v "$(pwd)/serving_models:/models"`, corrupting the volume mount path and creating a local directory named `serving_models;D`. As a result, `/models` inside the container is empty or invalid.
- **Fix:** Delete the stray `serving_models;D` folder and prefix `docker run` with `MSYS_NO_PATHCONV=1` (as shown in **Section 3.3**). On PowerShell, use `${PWD}` instead of `$(pwd)` without the prefix.

### 5.5. `Value error, Unknown quantization method: bitsandbytes`

- **Cause:** Recent `vllm/vllm-openai:nightly` builds no longer accept `bitsandbytes` in `--quantization`.
- **Fix:** Remove `--quantization bitsandbytes --load-format bitsandbytes` and use a supported method from the error message instead:
  - **Recommended (RTX 40xx / 50xx):** Use `--quantization fp8` (as shown in **Section 3.3**).
  - **Alternative:** Download a pre-quantized **AWQ** or **GPTQ** 4-bit model from Hugging Face (smaller download ~2.5–3.5 GB) and omit `--quantization bitsandbytes`.

### 5.6. `ValueError: No available memory for the cache blocks` (`Available KV cache memory: -0.58 GiB`)

- **Cause:** Loading full BF16 weights of `Qwen/Qwen3.5-4B` leaves no VRAM left for the KV cache within `gpu_memory_utilization` on an 8GB GPU.
- **Fix:** Add `--quantization fp8`, lower `--max-model-len` to `2048`, add `--max-num-seqs 4`, and keep `--enforce-eager` (see **Section 3.3**). Close other GPU-heavy desktop apps if VRAM is still tight.

### 5.7. Container hangs at `Encoder cache will be initialized with a budget of 16384 tokens` (GPU at 100%, ~7.9 / 8 GB VRAM)

- **Cause:** `Qwen3.5-4B` is a multimodal (text + vision) model. During startup, vLLM initializes and profiles the vision encoder cache on top of the model weights. On an 8GB GPU under Windows WDDM, this saturates VRAM (e.g. `7867MiB / 8151MiB`) and forces thrashing into Shared GPU Memory, making startup appear frozen.
- **Fix:** Stop the container (`Ctrl+C` or `docker stop vllm-qwen-service`) and pass `--limit-mm-per-prompt '{"image":0,"video":0}'` together with `--quantization fp8` and `--gpu-memory-utilization 0.85` (as shown in **Section 3.3**).
