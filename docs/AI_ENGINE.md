# Hybrid AI + math recommendation engine (investigation, 2026-12-12)

Status (V6): **approved at $2/month, built across the app, waiting for the owner's `ANTHROPIC_API_KEY`.** The owner
turns it on in More → AI. The AI now assists ten tasks (see RUNBOOK → AI layer); the math stays deterministic.
Budget enforcement: per-task token limits, a worst-case reservation under a row lock before every call, real cost
settled from token counts, a cached creator brief and an answer cache. The sections below are the original
investigation.

## How it works

```
research (vidIQ, TikTok)  ->  math: brand gate, originality classifier, three engines   (jsi.fit, jsi.classify)
                          ->  AI: reads PROOF + MATERIAL + INFLUENCERS + FEEDBACK,
                                  writes up to 5 original concepts                     (jsi.ai, one call a day)
                          ->  math: validates every concept, scores it on the same
                                  ten dimensions, SEO-checks it, drops what fails      (jsi.ai.validate)
                          ->  radar: library ideas + validated AI concepts, same
                                  diversity rules, one AI "trial" slot                 (jsi.radar)
                          ->  owner feedback (6 verdicts) -> both halves learn         (jsi.feedback)
```

**What the AI does:** interprets the research, recognises the humor and cultural references, and writes concepts
for the ideal viewer: exact scenes, lines, hooks and an angle on a named clip.

**What the math does:** decides what gets shown. An AI concept is dropped if any of these is true:

- it cites no real small-creator original video, or cites an id that does not exist;
- none of its proof videos is in its own category;
- its reaction target is not a fresh clip from the research (an original small creator is never roast material);
- the owner marked it "already done";
- it scores below the owner's minimum.

Its hashtags and keywords go through the same SEO checks as library ideas.

**Guardrails:**
- Off by default.
- Dollar caps: $2 a month (the approved maximum) and $0.30 a day by default. The settings refuse anything above $2 a month or $0.50 a day.
- Every call is logged with its token counts and cost, never its content.
- Prompt caching is on, and output is structured JSON, so it parses reliably.
- Refusals and cut-off answers are handled. The library ideas always stand on their own.

## Comparison on the same 80 cached videos

Input: the payload `jsi.ai.ideas_payload()` builds from the 2026-12-12 cache. It holds 18 proof videos (15 dating
& rizz, 2 reactions, 1 GTA), 1 fresh clip to react to, the Kai Cenat profile facts, and no feedback yet. It is
about 11,900 characters, roughly 3,500 tokens.

**Caveat:** no API key exists, so the AI output below was written by Claude during development from that exact
prompt and payload. It was not produced by the production model, Haiku 5.5, which is smaller. Before switching the
AI layer on, run Haiku once on the same payload and compare. The file is
`backend/tests/fixtures/ai_concepts_prototype_2026-12-12.json`.

| | Concept library (today) | AI concepts, validated |
|---|---|---|
| 1 | Rate and roast: this Pop the Balloon street interview (293.5K views), graded like a teacher (84.2) | Pop the Balloon coach: grading his answer, then giving mine (84.2) |
| 2 | Skit: me texting vs. me on the actual date (83.0) | My 2026 talking-stage performance review (80.3) |
| 3 | My dating icks, ranked (81.2) | Rizz translator: what I meant vs. how she read it (80.1) |
| 4 | Reacting to my own worst GTA RP moment (77.0) | My GTA RP character tries rizz on strangers (I react) (77.0) |

All four AI concepts passed validation and none was rejected. The rejection paths are covered by tests with bad
ids, the wrong category, an original creator used as a target, a culture clip used as proof, and an "already done"
concept.

**What the AI adds, judged qualitatively:**
- **Specificity:** it writes the exact lines, for example "you look like Zendaya's cousin" (meant as a compliment,
  read as "so... not Zendaya"), together with the payoff.
- **Synthesis across categories:** "GTA RP character tries rizz" joins two brand pillars, which a per-category
  library cannot do.
- **Seasonality:** it turned the "Dating Wrapped" proof into a performance-review sketch, a December idea that does
  not copy the proof video.
- **Character and series thinking:** recurring personas such as "HR you" and "coach".

**What it does not change:** the scores. The math scores evidence, not wit, so concepts built on the same proof
score alike. That is deliberate: the AI cannot inflate its own ideas.

**Hybrid rule:**
- AI concepts compete on merit.
- Two ideas reacting to the same clip count as one.
- While the AI layer is new, one validated AI concept may take a free slot past the per-category limit (marked
  "AI concept (trial)").
- The feedback buttons record which source each verdict was about (`/api/feedback` → `summary.by_source`). After
  2–3 weeks, the "I would record this" rate per source shows which engine to trust more. That decision comes from
  the owner's actual verdicts, not from a judgment made up front.

## Cost estimates (Claude Haiku 5.5: $0.10 per million input tokens, $0.50 per million output)

Assumptions:
- Classification batches 20 videos per call, at about 260 input tokens per video and about 110 output tokens per
  video (labels plus reasons).
- Concepts use one call a day: about 12K input tokens once all 10 categories have research, and about 6K output
  tokens including thinking.
- Video analysis uses about 8 frames at roughly 1,600 tokens each.

These are estimates (`jsi.ai.estimate()`). The app logs the real cost of every call.

| Task | Haiku 5.5 | Sonnet 5.5 (for comparison) |
|---|---|---|
| Classify 100 research videos a month | $0.01 | $0.21 |
| Classify 500 research videos a month | $0.05 | $1.04 |
| Classify 1,000 research videos a month | $0.10 | $2.08 |
| Five daily recommendations (one call a day) | $0.004 a day, **$0.13 a month** | $0.08 a day, $2.52 a month |
| Analyse one inspiration video (frames + description) | $0.002 | $0.04 |
| One personalised caption | $0.0002 | $0.004 |
| Analyse one of your own videos before posting (16 frames) | $0.0035 | $0.07 |

A realistic month on Haiku costs **well under $1**:
- 500 videos classified;
- daily ideas;
- 30 inspiration analyses;
- 60 captions;
- 30 pre-post checks.

Sonnet would cost about $5–6 for the same month. The default cap is $2. The current Railway budget is $10–15 a
month for hosting, and the AI cost is extra unless the owner approves otherwise.

**Billing note:** the Anthropic API is billed separately from a Claude subscription and uses prepaid credits.
Opening it is a purchase, so nothing is bought without the owner's approval.

## Can one inexpensive model do everything?

Mostly yes. **Claude Haiku 5.5 alone** covers classification, concept generation, captions (the Humanizer already
calls it), inspiration analysis from frames, and pre-post review of the owner's own video from frames.

| Need | One model? | Notes |
|---|---|---|
| Classify research videos, humor, cultural context | Yes | Text only; batched; cheapest model is enough |
| Generate daily concepts | Yes | Haiku first; switch `ideas_model` to Sonnet only if the owner's feedback says the concepts are weak |
| Captions (Humanizer) | Yes | Already wired to the same key and model |
| Inspiration video analysis | Partly | Frames and captions: yes. **Spoken words: no**, because the Claude API takes images, not audio |
| Pre-post analysis of your own video | Partly | Frames, pacing and on-screen text: yes. Speech needs a transcript |

**The one gap is audio.** A transcript has to come from somewhere else:
1. vidIQ's video watch: 10 credits a video, already paid for in the plan.
2. TikTok auto-captions, where available.
3. A small speech-to-text model run on Railway.

Option 3 is a new CPU-heavy resource, so it needs the owner's approval before it is added. No second paid AI
service is needed for anything else.

Before turning on video analysis, check that Haiku 5.5 accepts images through the Models API (`capabilities`) once
a key exists. If it does not, frame analysis falls back to vidIQ's descriptions, which the app already stores.
