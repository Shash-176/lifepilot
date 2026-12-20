# Local models on the laptop

LifePilot's background work (sorting what you say into tasks, payments and ideas; later, memory)
can run on a small model on your own laptop through [Ollama](https://ollama.com). It's free, private
and works offline. Live calls still use Gemini, because a local voice loop on a laptop is too slow
to feel like a conversation.

## Which model

The model has to fit in the graphics card's memory, or it spills into RAM and slows everything down.

| Graphics memory | Model | Pull command |
| --- | --- | --- |
| 4 GB (e.g. RTX 3050 Laptop) | Qwen 3.5 4B (default) | `ollama pull qwen3.5:4b` |
| 4 GB, if that is slow | Gemma 4 E4B or Llama 3.2 3B | `ollama pull gemma4:e4b` · `ollama pull llama3.2:3b` |
| 8 GB or more | a 7B–8B model | e.g. `ollama pull qwen3:8b` |
| none | Llama 3.2 3B on the CPU, or keep the rules | `ollama pull llama3.2:3b` |

LifePilot turns the model's "thinking" off for routing and keeps it loaded for 30 minutes after
each use, then frees the graphics memory.

## Try it before switching

1. Install Ollama for Windows and pull the model (table above). Store models on the drive with
   the most free space: set the `OLLAMA_MODELS` environment variable to a folder there.
2. Compare it with the rules on your own past messages:

   ```powershell
   .venv\Scripts\python -m lifepilot compare-router 30
   ```

   This writes `data\router-compare.md`, with both answers and the model's time for each message.
   Nothing is changed and nothing leaves the laptop.
3. If the model is better and fast enough (a few seconds), set `LIFEPILOT_ROUTER=ollama` in `.env`
   (and `OLLAMA_MODEL` if you chose another), then run `scripts\windows\restart-server.ps1`.
   If Ollama is ever down, LifePilot falls back to the rules by itself.
