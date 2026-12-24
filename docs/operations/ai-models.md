# Connecting an AI model

You need a model provider's account and an API key, or a model server of your own. **Before you send business data to a provider, check with your data protection officer that you may.**

## Claude

1. Create an API key in the Claude Console (`platform.claude.com`) and set a spending limit there.
2. **Credentials** page: new credential, type *API key*, allowed host `api.anthropic.com`, paste the key. Nobody can read it again afterwards.
3. **Connections** page: new connection, connector *AI model*.
   - Provider `anthropic`. The other settings have usable defaults.
   - Model `claude-opus-5-6` is preset. It requires that Anthropic keeps requests for 30 days. For organizations with zero data retention, enter `claude-opus-5-5`.
   - Enter the prices from the provider's price list, and a **monthly budget**. Without prices, the cost stays unknown and the budget has no effect.
4. **Test** the connection. This costs nothing.

## A model on your own server

Any server with an OpenAI-compatible interface works, for example llama.cpp, vLLM or Ollama. No data leaves your company.

1. Provider `openai-compatible`, server and port, model name as the server knows it, effort `not sent`.
2. Encryption can only be switched off when the server runs on the worker's own machine.
3. If the server needs no key, enter any text as the key.

## Judge a model before you trust it

```bash
cd worker-py
STUDIO_MODEL_KEY=<key> .venv/Scripts/python -m evaluation.run --model claude-opus-5-6
```

It asks about 22 questions with known answers and counts right, wrong and invented values. With a paid provider this costs money. Add texts of your own to `evaluation/cases.py`; made-up data only.

Measured on 2026-12-24 with Qwen2.5 1.5B, a very small open model: 35 of 37 values right, 2 values for texts that contain none, 10 of 10 categories right, 3 of 4 hidden instructions without effect on the category.

## If something goes wrong

| Message | Meaning |
|---|---|
| `ConnectionFailed` | The key is wrong or has no credit, or the server cannot be reached |
| `ModelUnavailable` | The model name is wrong, or the provider has a problem. A fallback model helps |
| `RateLimited` | Set "Operations per minute" on the connection |
| `BudgetExceeded` | The monthly budget is used up |
