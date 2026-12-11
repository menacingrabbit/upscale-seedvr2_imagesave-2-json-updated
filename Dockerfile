# clean base image containing only comfyui, comfy-cli and comfyui-manager
FROM runpod/worker-comfyui:5.5.1-base

# install custom nodes into comfyui (first node with --mode remote to fetch updated cache)
RUN comfy node install --exit-on-fail seedvr2_videoupscaler@2.5.22 --mode remote
RUN comfy node install --exit-on-fail was-ns@3.0.1

# Pin diffusers. The node declares "diffusers>=0.33.1" with no upper bound, so a
# rebuild resolves the latest, which imports `resolve_revision` from
# huggingface_hub (added there in 1.26) -- while ComfyUI pins an older hub. The
# result is:
#   ImportError: cannot import name 'resolve_revision' from 'huggingface_hub'
#   -> Cannot import /comfyui/custom_nodes/seedvr2_videoupscaler
#   -> "Cannot execute because node SeedVR2VideoUpscaler does not exist."
# 0.33.1 is the node's own declared minimum and needs only hub>=0.27.0, so it
# matches what ComfyUI already ships.
RUN pip install --no-cache-dir "diffusers==0.33.1"

# download models into comfyui
RUN comfy model download --url https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/ema_vae_fp16.safetensors --relative-path models/SEEDVR2 --filename ema_vae_fp16.safetensors
RUN comfy model download --url https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/seedvr2_ema_7b_fp16.safetensors --relative-path models/SEEDVR2 --filename seedvr2_ema_7b_fp16.safetensors

# copy all input data (like images or videos) into comfyui (uncomment and adjust if needed)
# COPY input/ /comfyui/input/

# S3/R2 result upload.
# Keep the stock worker-comfyui handler, then replace the entry that
# /start.sh runs ("python -u /handler.py") with our patched wrapper.
# The wrapper fixes two rp_upload defects: missing path-style addressing
# (required by Cloudflare R2) and a bucket name that defaults to the
# current month.
RUN cp /handler.py /stock_handler.py
COPY handler.py /handler.py

