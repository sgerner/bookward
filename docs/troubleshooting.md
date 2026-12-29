# Troubleshooting

[Bookward](../README.md) · [All guides](README.md)

## The login page won’t open

From the directory containing `compose.yaml`, run `docker compose ps`. Both services should be healthy. Check `docker compose logs --tail=50` if one stops. Check the address too. With the sample settings, open [127.0.0.1:3000](http://127.0.0.1:3000/login) on the computer running Docker. Using `localhost` instead can cause an origin mismatch when you submit the form.

If port 3000 is busy, set `HOST_PORT=3001` and change **both** `ORIGIN` and `AFTERWORD_PUBLIC_URL` to `http://127.0.0.1:3001` in `.env`. Run `docker compose up -d` and use the new URL.

## The web app shows a 503 page

The UI intentionally shows a retryable 503 page when the engine is unavailable. Start the engine first and confirm that `ENGINE_URL` points to the same host and port as uvicorn.

## The first run looks too quiet

The default local embedder is intentionally small and predictable. FastEmbed, Ollama, and remote providers may download a model or take longer during their first indexing pass. Check **Settings** and the engine terminal for progress.

## CSV, TSV, or Goodreads import is incomplete

Use a full CSV or TSV export. Bookward recognizes Goodreads, The StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, LibraryThing, Hardcover and Fable. Check the preview for titles, authors and ratings before you confirm. The public Goodreads feed only brings in recent updates.

- **Missing co-authors?** Reimport the original export. Older imports and Goodreads feeds may only include the primary author. A shared ISBN or verified work ID can help Bookward recognize different credits for the same book.
- **Missing dates?** Include the date you finished each book. Bookward won’t count an entire imported library as books finished today.

## Librarr works in Docker but not locally (or vice versa)

The URL must be reachable from the engine process, not just from your browser. Use `http://librarr:5050` between containers and `http://127.0.0.1:5050` when both services run on the host.

## The models.dev selector fails behind an outbound proxy

The optional `models.dev` catalog picker in **Settings** (`GET /api/llm/models`) fetches `https://models.dev/api.json` directly with `trust_env=False` and `follow_redirects=False`, matching Bookward's public source and catalog clients so ambient `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, and `SSL_CERT_*` environment variables are ignored. In deployments that can reach the public internet only through an outbound HTTP proxy, loading the `models.dev` catalog returns `502`; enter the LLM reranker API URL and model ID directly in **Settings** instead.
