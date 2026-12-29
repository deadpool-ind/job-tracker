# Scout

Run both commands in separate terminals. These use the existing virtual environments and local configuration.

**1. Start Qwen** and wait for “Application startup complete”.

```sh
cd ~/models
MODEL_BATCH_SIZE=2 .venv/bin/uvicorn api:app --host 127.0.0.1 --port 8000 --workers 1
```

**2. Start Scout** from the project directory.

```sh
RANKING_WORKERS=2 .venv/bin/python ui.py
```

Scout sends two ranking requests concurrently by default. Qwen batches them on one model. Keep `--workers 1` and adjust both settings together as memory allows.

Open [Scout](http://127.0.0.1:8765). Set `MODEL_URL=http://127.0.0.1:8000/generate` and the matching `API_KEY` in Scout’s `.env`. Only `jobs.json` persists between sessions.

Use **Stop task** to cancel a request or **Ctrl+C** in each terminal to stop the servers.

Run tests with `.venv/bin/python -m unittest discover -s test`. See the [setup and usage guide](docs/guide.md) for dependencies and configuration.
