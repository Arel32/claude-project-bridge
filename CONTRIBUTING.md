# Contributing

Thanks for wanting to make the bridge better! Issues, ideas and pull requests are all welcome. Spanish or English, whichever you prefer.

## Ground rules

- Keep it small. The whole server is one file with one dependency (`mcp`), and that simplicity is a feature: people should be able to read it before trusting it with their folders.
- Safety first. Nothing should ever delete user files, read outside configured folders, or log contents.
- Never paste a real `config.json`, secret or connector URL in an issue or PR.

## Development

```bash
pip install -r requirements.txt
python -m unittest -v
```

Add a test in `tests/test_bridge.py` for any behaviour you change. The `Bridge` class holds all the logic and can be tested without running the MCP server.

## Ideas we'd love help with

- Better search (BM25, optional embeddings) without adding heavy dependencies
- A macOS LaunchAgent script
- Optional OAuth instead of the secret URL
- Notifying a project when a question arrives for it
