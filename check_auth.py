"""Check the configured local model request without displaying any credentials."""
import asyncio
import os

import httpx

from gemma import AUTH_HEADER, generate, model_client


async def check():
    async with model_client() as client:
        if client.base_url.host not in {"localhost", "127.0.0.1", "::1"}:
            print("Skipped live check for non-loopback server.")
            return

        async def inspect(request):
            value = request.headers.get(AUTH_HEADER, "")
            key = os.environ["API_KEY"]
            print("Header:", AUTH_HEADER)
            print("Header present:", bool(value))
            print("Matches loaded API_KEY:", value == key)
            if key.strip() != key or key.lower().startswith("bearer "):
                print("Check for extra whitespace or a Bearer prefix in API_KEY.")

        client.event_hooks["request"].append(inspect)
        try:
            await generate(client, "Reply with OK.")
            print("Request succeeded.")
        except httpx.HTTPStatusError as error:
            print("HTTP status:", error.response.status_code)
            challenge = error.response.headers.get("www-authenticate", "").lower()
            for scheme in ("bearer", "basic", "apikey"):
                if challenge.startswith(scheme):
                    print("Server requests:", scheme)
        except httpx.HTTPError as error:
            print(type(error).__name__)
        except ValueError:
            print("Unexpected response format.")


if __name__ == "__main__":
    asyncio.run(check())
