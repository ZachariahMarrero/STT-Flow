# LLM Setup Guide — STT-Flow

The client can send transcriptions through an LLM for cleanup, formatting,
translation, or other post-processing. LLM support is optional and disabled
by default (`"llm_enabled": false`).

You can point the client at any OpenAI-compatible API endpoint. An Anthropic
client is also included (experimental, untested) in case you want to use one
of their models.

## Server options

The client connects to any OpenAI-compatible API endpoint. You choose the
engine. Docker is the recommended way to run any of these — keeps
dependencies isolated and makes it easy to switch between them.

**Ollama** — the most managed experience. Handles model downloads, GPU
offloading, and provides an OpenAI-compatible endpoint out of the box.
Good for getting started quickly.

```bash
docker run -d --name ollama -p 11434:11434 ollama/ollama
docker exec ollama ollama pull llama3.2
```

See [ollama.ai](https://ollama.ai) for details.

**llama.cpp** — lightweight, runs well on CPU or GPU. The server exposes
an OpenAI-compatible endpoint. Good for resource-constrained setups.

See [github.com/ggerganov/llama.cpp](https://github.com/ggerganov/llama.cpp)
for setup instructions.

**vLLM** — high-throughput serving, best for GPU-equipped machines or when
you need to serve models to multiple clients. Also exposes an
OpenAI-compatible endpoint.

See [github.com/vllm-project/vllm](https://github.com/vllm-project/vllm)
for setup instructions.

## Configuring the client

Set the LLM base URL to point at your running engine:

```bash
./run.sh --set llm_enabled true
./run.sh --set llm_base_url http://127.0.0.1:11434/v1
./run.sh --set llm_model llama3.2
```

If using the compiled binary directly instead of `./run.sh`:

```bash
./stt-flow --set llm_enabled true
./stt-flow --set llm_base_url http://127.0.0.1:11434/v1
./stt-flow --set llm_model llama3.2
```

LLM can also be toggled on/off at runtime with the hotkey (default F10).
