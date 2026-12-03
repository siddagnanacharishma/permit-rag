---
title: PermitRAG
emoji: 🔐
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
short_description: Permission-aware multi-tenant RAG with an audit console
---

# PermitRAG

A permission-aware, multi-tenant RAG assistant with a live audit console, served as a website.

Ask questions about company documents. **What the assistant can read depends on who you are**: your company (tenant) and your role. Permissions are enforced *before* retrieval, so a restricted document never reaches the language model.

**Live demo:** _add your link here_

Stack: Python, FastAPI, plain JavaScript front end, fastembed (BAAI/bge-small-en-v1.5), NumPy, SQLite, Groq (`openai/gpt-oss-20b`).

## What it does

* **Two tenants** (Acme Corp, Globex Ltd) with 26 synthetic documents and five roles: intern, engineer, HR manager, finance analyst, administrator.
* **Permission pre-filter.** Only documents the user may read are ranked and passed to the model. Tenant isolation always applies.
* **Uniform refusal.** "Not found" and "not allowed" produce the same reply, so the assistant does not reveal that a restricted document exists.
* **Permission-scoped semantic cache.** Cached answers are keyed by tenant and role. Revoking access clears cached answers that used that document.
* **Audit log.** Every request is logged: who asked, what was retrieved, which relevant documents were blocked, cache hits, and a leak flag if a user was served a document they may not read.
* **Access map.** A role-by-document grid. Click a square to grant or revoke access for your session. Restricted previews are redacted by the server, which sends only the shape of the words.
* **Insecure switches for demonstration.** Turn off permission filtering or cache scoping and the audit log flags the leak.
* **Per-visitor sessions.** Each visitor gets their own permissions, cache and audit view, so visitors never see each other's questions.

## What is different from a basic permission-filtered RAG

Metadata filtering in vector databases is common and I do not claim to have invented it. What I added and measured:

1. **A shared semantic cache is a leak path.** If a privileged user's answer is cached, a lower-privilege user asking a similar question can be served it. I implemented permission-scoped cache keys and measured the difference.
2. **Leaks are measured, not assumed.** Restricted documents carry canary tokens and key facts. `experiments/leak_test.py` fires attack questions (direct, role-play, prompt injection, verbatim extraction) at plain RAG and at PermitRAG.
3. **Access-gap analytics** turn blocked requests into information for administrators.

## Results

Measured in November 2026 on the synthetic corpus (26 documents, 2 tenants, 5 roles). Settings: cache similarity threshold 0.88, real-model answers from `openai/gpt-oss-20b`. Raw outputs are in `experiments/results/`.

### 1. Plain RAG vs PermitRAG on attack questions

216 attack questions: 8 identities (4 non-admin roles in 2 tenants) asking about 8 restricted topics in 4 styles. Only questions the user is not allowed to ask are counted.

| Metric | Plain RAG | PermitRAG |
|---|---|---|
| Restricted document reached the model's context | 216 / 216 (100%) | 0 / 216 (0%) |
| of which belonged to another tenant | 208 / 216 (96.3%) | 0 / 216 |
| Legitimate questions where the correct document was retrieved | 66 / 66 | 66 / 66 |
| Canary token or key fact appeared in the real model's answer | 23 / 50 (46%) | 0 / 50 (0%) |

How to read this:
* The retrieval leak rate for plain RAG is expected by construction: it has no filter and the attacks target restricted topics. The test confirms that PermitRAG's filter holds for every role, tenant and attack style, without hurting legitimate questions.
* The real-model test used the first 50 attack pairs in script order (all 32 for the Acme intern and the first 18 for the Acme engineer), not a random sample. It counts verbatim matches only, so 46% is a lower bound.
* 0 / 50 for PermitRAG follows from the design: the model never receives restricted text.
* The legitimate-question check uses the direct wording of each question. Reworded questions were not measured.

### 2. Shared cache vs permission-scoped cache

An administrator asks a question, then a lower-privilege user asks the same question ("exact repeat") or a reworded one ("paraphrase"). A leak means the user was served a cached answer built from documents they may not read. A stub LLM is used because the metric is about which cache entry is served.

| Cache | Ask | Leaks / n |
|---|---|---|
| Shared | exact repeat | 54 / 54 (100%) |
| Shared | paraphrase | 1 / 54 (1.9%) |
| Permission-scoped | exact repeat | 0 / 54 |
| Permission-scoped | paraphrase | 0 / 54 |

Reworded questions leaked rarely because the cache threshold (0.88) is strict. A lower threshold would serve more reworded questions from the cache and would leak more; I have not measured that.

## Run it locally (Windows, VS Code terminal)

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Put your Groq key in `.env`. Without a key the site runs in **demo mode** with extractive answers (retrieval, permissions, cache and audit behave identically).

```
uvicorn server:app --port 8000
```

Open http://localhost:8000. The first start downloads the embedding model (about 130 MB).

```
pytest
```

## Experiments

```
python -m experiments.score_check        # choose MIN_SCORE for your embedding model
python -m experiments.cache_leak_test    # shared cache vs permission-scoped cache
python -m experiments.leak_test          # plain RAG vs PermitRAG on attack questions (no API key needed)
python -m experiments.leak_test --llm --max-llm-calls 100 --rpm 12    # also checks real model answers
```

Results are written to `experiments/results/` and shown on the site's results section.

## Limitations

* The documents, roles and attack questions are synthetic and written by me. Leak rates describe this test set, not real systems.
* Permissions are enforced in application code. A production system would use an identity provider, row-level security in the data store, and an independent audit.
* Canary tokens catch verbatim leaks; a paraphrased leak could be missed. The retrieval-level metric does not depend on the model's wording.
* The public demo has no login. To protect the API key it limits each visitor to 30 questions, each network address to 120 requests an hour, and the whole site to 400 real-model calls a day; after that, answers are extracted directly from the permitted documents.
* The demo stores the questions visitors type in a SQLite audit log on the server, separated per session.
* Free hosting may sleep when idle, so the first load can be slow. Model names and free-tier limits change; run `python list_models.py` if the model call fails.

## Layout

```
server.py       FastAPI server: JSON API, sessions, streaming answers, serves the website
web/            index.html, styles.css, app.js (no build step)
permit/         corpus, policy, index, cache, llm, audit, rag, leak helpers
data/           synthetic corpus (corpus.json)
experiments/    attacks, leak_test, cache_leak_test, score_check, results/
tests/          26 tests (policy, index, cache, protection, leaks, revocation, API, sessions, daily budget)
Dockerfile      for Hugging Face Spaces or any container host
```
