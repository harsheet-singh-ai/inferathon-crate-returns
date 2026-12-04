# Crate Returns Desk

- **Workflow** Distributor staff reconcile returned crates before refunding a retailer's ₹100-per-crate deposit.
- **Input** Chat text, email and CSV receipt exports in English and Hindi sample cases.
- **Action** Resolve the retailer, propose a credit, and let an operator approve the simulated ledger update.
- **Proof** Five reproducible cases show successful matches, clarification and holds. A repeated approval leaves the balance unchanged.

## Run the demo

Run with Python 3.10 or newer.

```sh
python3 demo.py
```

The built-in examples use synthetic retailers and balances. Each run starts with a temporary database.

| Input | Expected decision |
| --- | --- |
| Chat with an exact retailer reference and three crates | Propose a ₹300 credit for approval |
| Email with a typo in the retailer reference | Match the synthetic alias and propose a ₹200 credit for approval |
| Hindi receipt CSV with conflicting counts | Ask which count to use |
| Chat naming a retailer with two branches | Ask for the exact store code |
| Hindi receipt CSV claiming more crates than the balance | Hold the return and preserve the balance |

To simulate an operator approving each proposed credit, then retrying the first approval:

```sh
python3 demo.py --approve return-1 --approve return-2 --approve return-1
```

The first two decisions leave balances unchanged until approval. Approval rechecks the current balance and posts the simulated credit once. The retry displays the original credit with `replayed: true`.

To confirm the Hindi receipt's three crates, approve the resulting credit, and retry the approval:

```sh
SIE_BASE_URL=http://127.0.0.1:18764 python3 demo.py --lookup sie \
  --resolve-count return-3 3 --approve return-3 --approve return-3
```

The ledger keeps the original message count of four and the receipt count of three on the same event. Confirming three proposes ₹300 and leaves the balance at 12. Approval moves it to 9. The same confirmation is safe to replay. A different confirmation for the same event is rejected.

The default retailer lookup uses local string matching. Input parsers handle the sample text formats. OCR, live messaging and payment services are outside the current prototype.

## Replies and privacy checks

The demo prints English replies for chat and email fixtures and Hindi replies for the Hindi CSV fixtures. Ledger status selects the template. The text uses only the ledger amount or crate count.

Before printing each reply, the demo asks the local SIE server to check it with `knowledgator/gliner-pii-edge-v1.0`. The check looks for email addresses, phone numbers and payment identifiers. A pattern check also catches common contact and account formats. A blocked reply or unavailable model produces a guard status and a null message in the JSON. The ledger decision remains visible.

Start the local server below even when using offline retailer lookup. Set `SIE_GUARD_URL` if the guard server uses a different localhost port. Its first request may return HTTP 503 while the model loads. Model coverage here is limited to the tested examples.

## Superlinked retrieval

Start a local Superlinked Inference Engine with uv installed. The first request can return HTTP 503 while the model downloads. Retry after it finishes.

```sh
SIE_TELEMETRY_DISABLED=1 uvx --python 3.12 --from 'sie-server[local]' sie-server serve --host 127.0.0.1 --port 18764
# In a separate terminal:
SIE_BASE_URL=http://127.0.0.1:18764 python3 demo.py --lookup sie
```

For Superlinked Serverless retrieval, provide an authorized `SIE_API_KEY` in your environment and run `python3 demo.py --lookup sie`. Replies still use the local guard. The retrieval adapter ranks candidate stores, permits spelling variation for names, and requires an exact match for codes made of letters followed by digits. Set `SIE_MODEL` to override the embedding model. The local default embedder is MiniLM. The Hindi examples use known aliases.
