"""Offline MLX smoke test. Run with ~/models/.venv/bin/python."""
import asyncio
import os
from pathlib import Path
import sys
from unittest.mock import patch

class Connection:
    async def is_disconnected(self):
        return False

root = Path.home() / "models"
sys.path.insert(0, str(root))
with patch("dotenv.load_dotenv", return_value=False):
    import api


async def main():
    with patch.dict(os.environ, API_KEY="dummy", MODEL_BACKEND="mlx",
                    MLX_MODEL_ID="", CACHE_DIR=str(root/"cache"), MODEL_BATCH_SIZE="2"):
        async with api.lifespan(api.app):
            try:
                api.require_key(None)
            except api.HTTPException as exc:
                assert exc.status_code == 401
            else:
                raise AssertionError("Missing key accepted")
            api.require_key("dummy")
            health = await api.health()
            assert health["backend"] == "mlx" and health["quantization"] == "mlx-4bit"
            prefix = "Sample listing. " * 20 + "Reply with only the requested word.\n"
            async def ask(word, cached):
                data = dict(prompt=prefix+word, max_tokens=8, enable_thinking=False)
                if cached:
                    data.update(prefix_scope="a"*32, prefix_chars=len(prefix))
                r = await api.generate(api.GenerateRequest(**data), Connection())
                return r["response"]
            baseline = await ask("blue", False)
            for _ in range(2):
                a,b = await asyncio.gather(ask("blue", True), ask("the word green", True))
                assert a and b and a == baseline, (a,b,baseline)
            r = await api.clear_prefix(api.ClearPrefix(scope="a"*32))
            assert r == {"ok":True}
            print("MLX health, authentication, single generation, batched prefix reuse and cleanup passed.")


if __name__ == "__main__":
    asyncio.run(main())
