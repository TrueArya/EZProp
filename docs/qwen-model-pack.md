# Optional Qwen model pack

The local pack contains official **Qwen2.5-1.5B-Instruct GGUF**, quantized by Qwen as Q4_K_M, plus the Apache 2.0 license, attribution and an Ollama Modelfile. It is about 1.12 GB and is kept separate from the Windows app and Git branch. The branch uses Basic ranking by default.

- Publisher and file: https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/blob/main/qwen2.5-1.5b-instruct-q4_k_m.gguf
- Verified SHA-256: `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`
- License: https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/blob/main/LICENSE

To test locally, extract the pack and follow its README. Use the existing local Ollama runtime, run `ollama create ezprop-qwen -f Modelfile` in the pack folder, and set `OLLAMA_MODEL=ezprop-qwen` in EZProp's local environment config if using its opt-in Ollama ranker. The weights aren't installed on startup. No model or existing local config is modified by this branch.

The old 3B edition has different research-only terms; do not use its weights in the public bundle.
