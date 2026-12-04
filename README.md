# Crate Returns Desk

A distributor charges ₹100 per crate and issues a credit when a retailer returns it. The desk processes chat messages, email and CSV receipt exports, matches retailer references, and keeps a record of decisions in SQLite.

## Run the demo

Run with Python 3.10 or newer.

```sh
python3 demo.py
```

The built-in examples use synthetic retailers and balances. Each run starts with a temporary database.

| Input | Expected decision |
| --- | --- |
| Chat with an exact retailer reference and three crates | Issue a simulated ₹300 credit |
| Retry of the same event | Return the original result without changing the balance again |
| Email with a typo in the retailer reference | Match the synthetic alias and issue a simulated ₹200 credit |
| Hindi receipt CSV with conflicting counts | Ask which count to use |
| Chat naming a retailer with two branches | Ask for the exact store code |
| Hindi receipt CSV claiming more crates than the balance | Hold the return and preserve the balance |

The default route uses local string matching. Input parsers handle the sample text formats. OCR, live messaging and payment services are outside the current prototype.

## Superlinked retrieval

Start a local Superlinked Inference Engine with uv installed. The first request can return HTTP 503 while the model downloads. Retry after it finishes.

```sh
SIE_TELEMETRY_DISABLED=1 uvx --python 3.12 --from 'sie-server[local]' sie-server serve --host 127.0.0.1 --port 18764
# In a separate terminal:
SIE_BASE_URL=http://127.0.0.1:18764 python3 demo.py --lookup sie
```

For Superlinked Serverless, provide an authorized `SIE_API_KEY` in your environment and run `python3 demo.py --lookup sie`. The adapter calls the embeddings endpoint, ranks candidate records, checks spelling overlap and preserves exact-name ambiguity. Set `SIE_MODEL` to override the provider's default model. The demo requires a configured endpoint in SIE mode and reports connection and response failures.
