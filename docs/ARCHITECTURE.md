# Architecture

The detailed product contract is in docs/PRD.md.

## Boundary

The calling product owns discovery, scraping, browser automation, persistence, ranking, account selection, profile facts and delivery.

Humanizer Framework owns the communication decision and outgoing wording.

## Runtime flow — verified against `src/humanizer_framework/framework.py`

```mermaid
flowchart TB
    CALLER["Calling product<br/>CommunicationRequest:<br/>channel, domain, profile, context, history"]
    PREPARE["CommunicationFramework.prepare"]
    PLAN["planner.plan<br/>deterministic conversation action"]
    CONSTRAINTS["default_constraints<br/>limits and required actions"]
    PROMPT["build_prompt + PolicyRegistry<br/>trusted policy + bounded untrusted data"]
    PACKAGE["PromptPackage<br/>can be used without a model"]
    GENERATE["CommunicationFramework.generate"]
    PROVIDER["Provider.generate<br/>retry and ordered fallbacks"]
    NORMALIZE["normalize_output"]
    VALIDATE["validate_output<br/>hard and soft issues"]
    ISSUES{"Validation issues?"}
    REWRITE["At most one focused repair attempt<br/>score hard issues before soft"]
    FINAL{"Hard issues remaining?"}
    RESULT["CommunicationResult<br/>str subclass with diagnostics"]
    FAIL["GenerationValidationError<br/>or ProviderExecutionError"]

    CALLER -->|prepare only| PREPARE
    CALLER -->|generate| GENERATE
    GENERATE --> PREPARE
    PREPARE --> PLAN
    PLAN --> CONSTRAINTS
    CONSTRAINTS --> PROMPT
    PROMPT --> PACKAGE
    PACKAGE -->|only during generate| PROVIDER
    PROVIDER -->|provider succeeds| NORMALIZE
    PROVIDER -->|all retries fail| FAIL
    NORMALIZE --> VALIDATE
    VALIDATE --> ISSUES
    ISSUES -->|yes| REWRITE
    ISSUES -->|no| FINAL
    REWRITE --> FINAL
    FINAL -->|no| RESULT
    FINAL -->|yes| FAIL
```

`prepare()` ends at `PromptPackage` and **never contacts a model**.
`generate()` calls `prepare()`, then calls the configured provider and
runs normalization plus validators. When there are issues it attempts **one**
focused rewrite; an optional repair failure can retain an initially valid
answer. Remaining hard issues raise `GenerationValidationError`.
Provider failure after retries raises `ProviderExecutionError`.
`CommunicationResult` is a **string subclass**, not a plain `str`:
`.text`, `.issues`, `.plan` and `.rewritten` are available to callers.

### Default provider fallback (not a parallel fan-out)

```mermaid
flowchart LR
    REQUEST["Framework provider call"]
    DS["DeepSeek Flash / HTTP"]
    ZAI["GLM / Z.AI HTTP"]
    OPENAI["OpenAI API / HTTP"]
    KIMI["Kimi K3.1 Pro / HTTP"]
    SUCCESS["First complete text"]
    ERROR["All providers unavailable<br/>ProviderExecutionError"]

    REQUEST --> DS
    DS -->|success| SUCCESS
    DS -->|failure| ZAI
    ZAI -->|success| SUCCESS
    ZAI -->|failure| OPENAI
    OPENAI -->|success| SUCCESS
    OPENAI -->|failure| KIMI
    KIMI -->|success| SUCCESS
    KIMI -->|failure| ERROR
```

The default chain in `providers/default_chain.py` uses separate HTTP
endpoints and credentials, with default per-leg timeouts of 15, 25, 20
and 45 seconds. These are socket timeouts, not a global deadline.
The framework still owns normalization and validation; a provider can
be overridden through `CommunicationFramework(provider=...)`.
Legacy CLI adapters remain optional and are not required by the default
chain.

## Axes

### Domain

Describes the broad business conversation such as tutoring or job_search.

### Channel

Describes surface conventions such as profi, repetit, hh or telegram.

The legacy key repetitor remains a compatibility alias.

### Message type

Describes the product-known interaction shape such as outreach, application or chat_reply.

### Conversation plan

Describes what the current turn should do. This is derived before generation.

### Profile

Identifies the product-owned identity or role configuration. The framework treats it as metadata and receives its actual facts through context.

### Voice

Controls wording habits only. It must not weaken business rules or invent facts.

## Trust boundary

Only framework-authored policy messages may receive provider system priority.

Caller conversation roles are normalized to user or assistant.

Known context, marketplace text, vacancy text and voice examples are untrusted data even when they are embedded in a framework-authored prompt section.

Business rules are trusted caller configuration.

The framework must not receive unrelated platform credentials or secrets.

## Prepare mode

CommunicationFramework.prepare(request)

1. Run deterministic planner
2. Resolve constraints
3. Compose domain, channel, message-type, language and action policies
4. Add bounded context and selected voice examples
5. Normalize provider roles
6. Return PromptPackage

No model is required.

## Generate mode

CommunicationFramework.generate(request)

1. Run prepare flow
2. Call provider
3. Apply deterministic language normalization
4. Validate result
5. If issues exist, make at most one focused rewrite attempt
6. Keep the candidate only when its issue score improves
7. Reject remaining hard failures with `GenerationValidationError`
8. Return a CommunicationResult (a string subclass) with compatible diagnostics

## Planner design

Version 0.1 is intentionally deterministic.

Known message types such as outreach, application and follow-up have explicit plans.

Existing chat uses small language-aware heuristics to distinguish scheduling, objection, question, agreement and ordinary disclosure.

The planner API is isolated so an optional model-backed ambiguity planner can later be added without changing writer or validator contracts.

## Policy registry

PolicyRegistry is composable and caller-extensible.

A product can register a new domain, channel, message-type policy or language policy without copying the framework.

## Provider boundary

The provider protocol contains one operation that receives provider-ready messages and generation parameters and returns text.

This keeps the communication core independent of SDK churn.

LiteLLM remains optional for direct SDK calls. The default chain uses direct HTTP; explicitly selected legacy agent-backed adapters may use isolated OpenCode processes.

CLI generation is a single isolated turn in an empty temporary directory. It must not continue an ambient user session or inherit access to the caller's repository. Persistent agent sessions are a different lifecycle abstraction and do not implement the text-provider contract.

Provider-specific generic options cannot replace framework-owned model call fields.

## Context budget

The prompt builder deliberately does not send the entire repository configuration or long humanization guide to the LLM.

Only current policy fragments, planner decision, bounded structured context, bounded recent conversation and a few selected voice examples are included.

Individual oversized history messages are clipped before total history accumulation.

## Voice selection

Voice examples are style data, not facts.

Version 0.1 uses deterministic lexical relevance to the latest user message and fills unused slots in stable order.

Future retrieval can use embeddings without changing the VoiceProfile contract.

## Validation severity

Hard issues are suitable for strict rejection.

Examples

- empty output
- character-budget overflow
- forbidden punctuation when configured
- unplanned question
- unplanned CTA
- missing required first-outreach name

Soft issues are quality signals such as template similarity or staged wording.

They trigger one rewrite attempt but do not necessarily block output unless the product chooses stricter behavior.

## Evaluation roadmap

Unit tests cover deterministic behavior.

Anonymized real-conversation fixtures should use property-based expectations rather than exact-string goldens.

Examples

- tutoring disclosure must not introduce a trial CTA
- recruiter question must be answered before adding a next step
- first outreach should use a known client name once when supplied
- ongoing chat should not repeat the first-message value proposition
- no question should be asked for information already present in state

DeepEval can score multi-turn relevance and knowledge retention.

Promptfoo can compare prompt and model variants in CI.

Langfuse can later collect production traces into datasets and experiments.

## Optional local admin boundary

The optional admin module serves a local browser UI and a small HTTP API:
- GET /api/options, /api/status and /api/activity;
- POST /api/preview, backed by prepare() and a mock provider;
- POST /api/generate, backed by generate() and the configured provider chain.

This is an operator interface, not a public multi-tenant service contract. It binds to loopback by default, requires a token for remote clients, and does not persist prompt or output content. Its UI and API are deliberately thin wrappers; planning, policy composition, provider fallback and validation remain in the framework.

## Planned product service boundary

Python consumers should continue to use the library directly.
A non-Python product that needs a stable integration contract should use a separately deployed internal service around CommunicationRequest and CommunicationResult. The local admin endpoints are not a replacement for that product API and must not contain a second communication policy implementation.
