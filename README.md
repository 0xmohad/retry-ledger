# RetryLedger

RetryLedger is an experimental standalone GenLayer Intelligent Contract for recording attempts and reviewing reported software failures. It combines a bounded semantic assessment with deterministic attempt counting and lifecycle rules.

For example, if a response is lost after submission and the outcome is unknown, the contract can classify the report as `CHECK_STATUS` instead of recording it as a candidate for another attempt. An owner can then record the result of a status check before proceeding.

The contract does not execute external operations or verify their results. Attempts, errors, reconciliation notes, and success reports are supplied by the operation owner. `READY` and `RETRY_CANDIDATE` are not guarantees that retrying a real operation is safe.

## How it works

1. A caller creates an operation with a key, a description, and a maximum of 1 to 5 recorded attempts. The caller becomes its owner and its initial status is `READY`.
2. The owner calls `start_attempt`, which increments the attempt count and records `IN_FLIGHT`. This is a ledger entry, not an external execution.
3. The owner can report success or report a failure. A failure moves the record to `AWAITING_ASSESSMENT`.
4. The owner calls `assess_failure`. The leader and validators independently classify the same operation description and error report. The possible categories are `RETRY_CANDIDATE`, `FIX_INPUT`, `CHECK_STATUS`, and `UNCLEAR`.
5. If the assessment is `RETRY_CANDIDATE`, the status becomes `READY` if attempts remain, or `EXHAUSTED` if the limit has been reached. The other categories become the operation status and do not allow another `start_attempt` directly.
6. For `CHECK_STATUS`, the owner may record `NOT_EXECUTED` or `EXECUTED` with a note. `NOT_EXECUTED` returns the record to `READY` if attempts remain, otherwise `EXHAUSTED`. `EXECUTED` records `SUCCEEDED`. These are owner statements, not independent verification.
7. The owner can close any nonterminal operation with a note. `FIX_INPUT` and `UNCLEAR` cannot be reassessed or edited in place in this version; the owner can close the record and create another operation.

`SUCCEEDED` and `CLOSED` are terminal. Closing an in-flight record does not cancel any external work. A unique key prevents the same owner from registering that exact key twice in this contract, including after closure. It does not prevent the same real-world operation from being registered using a different key.

## Consensus

`assess_failure` uses `gl.vm.run_nondet_unsafe`. The leader returns a category and an exact quote from the supplied error. Each validator checks the leader's structure and quote, then independently runs the assessment and compares the category with its own. Different valid quote spans are allowed when the categories agree. State is written after the nondeterministic block returns.

The contract rejects malformed model responses and quotes that are not substrings of the error. A valid quote does not prove the category is correct or that the report is truthful. Validators may disagree, and consensus does not eliminate model error or prompt-injection risk. The prompt asks for `CHECK_STATUS` when execution may already have occurred and for `RETRY_CANDIDATE` only when the report clearly states that no effect occurred, but those instructions are not a deterministic proof of safety.

## Interface

| Method | Purpose |
| --- | --- |
| `create_operation(key, description, max_attempts)` | Create an operation; the caller becomes owner. |
| `start_attempt(operation_id)` | Owner records a new attempt while the status is `READY`. |
| `report_failure(operation_id, error)` | Owner reports a failure for an in-flight attempt. |
| `assess_failure(operation_id)` | Owner requests a consensus assessment of the pending failure. |
| `reconcile(operation_id, result, note)` | Owner records `NOT_EXECUTED` or `EXECUTED` for a `CHECK_STATUS` result. |
| `report_success(operation_id, note)` | Owner reports success for an in-flight attempt. |
| `close_operation(operation_id, note)` | Owner closes a nonterminal operation. |
| `get_operation(operation_id)` | Return the operation and attempt history as JSON. |
| `get_operation_by_key(owner, key)` | Return the operation ID for an owner and key. |
| `get_count()` | Return the number of operations created. |

The contract allows up to 1,000 operations per deployment. Keys are 1 to 64 characters, descriptions are 12 to 800, errors are 12 to 1,200, and notes are 12 to 800 characters after trimming. Operation IDs are strings.

## Studio evidence

- Contract address: [`0x16aCC02d58Ea307886A2Dfe434Ed623317964afF`](https://explorer-studio.genlayer.com/address/0x16aCC02d58Ea307886A2Dfe434Ed623317964afF)
- [Deployment](https://explorer-studio.genlayer.com/tx/0x618c84448e8de2dd68780baba53d7182ba323df2d69f224647e7e86555ddbcd5)
- [Create operation 0](https://explorer-studio.genlayer.com/tx/0x0a0dfb60c3266fb0120eb0e0746496ef528b7d3d54db010a13eeceb28edf0149)
- [Start attempt 1](https://explorer-studio.genlayer.com/tx/0xba018a3d4b1716d3289a2dd7358ffcb0664fc1e51eac13eb219bd9d7e56744d0)
- [Report failure](https://explorer-studio.genlayer.com/tx/0x64d02da900950795ceea519485f850c899eab7a11b54ac179fe40a2fd1b15250)
- [Assess failure](https://explorer-studio.genlayer.com/tx/0x8acf199be66a8b7b1b228842d6ea0a10bb6adaf341c3d5655fbcc5c9feadee45), returned `CHECK_STATUS`
- [Record status check](https://explorer-studio.genlayer.com/tx/0xc61a9fd90b54671fbad0cbcae85a5c8ddf011ce90a0869c609ba7cbfaca40885), returned `READY`
- [Start attempt 2](https://explorer-studio.genlayer.com/tx/0x892569f3a9210f1a4437450d8d375f3ba8d243547dec88ce94c2a29b844db5b2)
- [Report success](https://explorer-studio.genlayer.com/tx/0x8666c126a74e01ac4fa3432afeac97ce97cf2746ea43cfd8ff1aa2edca9f2179), returned `SUCCEEDED`

All listed transactions finalized with accepted consensus and successful execution. A subsequent Studio read, reported by the operator, showed `SUCCEEDED`, two attempts, and the original `CHECK_STATUS` assessment. The scenario and owner reports were synthetic. No real order or external service was tested. The deployed source appears in the deployment receipt; exact byte equality between that source and the repository has not been independently verified.

## Local tests

The following checks passed with Python 3.13.18, `genvm-linter` 0.11.0, `genlayer-test` 0.29.2, and a cached SDK v0.2.16 bundle:

```sh
python -m pip install genvm-linter==0.11.0 genlayer-test==0.29.2 pytest
python -m py_compile contracts/retry_ledger.py tests/test_direct.py
genvm-lint lint contracts/retry_ledger.py
genvm-lint typecheck contracts/retry_ledger.py
python -m pytest -q tests/test_direct.py
```

The suite has 29 Direct Mode cases covering lifecycle transitions, attempt limits, owner permissions, invalid output, and validator disagreement. Model answers are mocked. These tests do not reproduce a distributed network or establish live model behavior. A fresh environment may need a working SDK download or compatible cache.

## Limitations

- The contract records user statements and cannot verify external execution, idempotency, failure causes, or success. It cannot stop actions performed outside the contract.
- `RETRY_CANDIDATE` is advisory and `READY` only means the ledger permits recording another attempt. Neither is a safety guarantee. Verify real operation state before retrying.
- Changing the operation key can create another record and a new attempt limit. Keys do not provide external idempotency or global deduplication.
- No timers, automatic retries, backoff, external status checks, payments, or dispute resolution are implemented.
- Stored text may be public and durable. Do not submit credentials, personal information, or confidential logs. Model processing may use external services depending on the network.
- This is an experimental, unaudited contract, not production infrastructure. Model errors, misleading inputs, validator disagreement, and prompt injection remain possible.
