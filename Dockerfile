# clean base image containing only comfyui, comfy-cli and comfyui-manager
FROM runpod/worker-comfyui:5.5.1-base

# install custom nodes into comfyui (first node with --mode remote to fetch updated cache)
RUN comfy node install --exit-on-fail seedvr2_videoupscaler@2.5.22 --mode remote
RUN comfy node install --exit-on-fail was-ns@3.0.1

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

