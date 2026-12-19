# Akatsuki | Phase 2 product and architecture decisions

Use BUILD.md as the execution prompt for one Claude Code session. This file explains what to build and why. The project retains the submitted title “Smart Dynamic Optimization of Context Window for Storytelling” and the AI/ML & Intelligent Systems theme.

## The writer's problem

A member of Akatsuki experienced a long storytelling conversation in ChatGPT reaching its limit and being unable to continue in that thread. Starting over meant reconstructing which events mattered, who trusted whom and what had changed. The product should let the writer continue the same story even when a conversation ends or a different model takes over.

The observed interruption is firsthand evidence of friction. A rolling window is one possible explanation for losing older details. A thread limit and a model's input limit can be separate constraints. The system need not know how another product manages history.

## Product decision

Make the manuscript and its current facts belong to the writer. SQLite keeps the complete story. For each continuation, the app builds a fresh model request from the writer's direction, current facts, a short ending passage and relevant earlier events. This makes switching models possible without migrating a chat thread.

The writer opens a story, selects who is present and where, and types the next direction. The editor shows which history will go to the model. Generate produces editable prose. The writer can discard it, revise it, or accept it with a short event summary and any changes to characters, relationships or setting. Only acceptance advances the story.

## What stays universal

| Shared across models | Specific to each connection |
|---|---|
| Manuscript, scenes, cast, relationships and environments | Runner URL, API protocol, authentication and model ID |
| Scene ranking and update rules | Active context limit and output reserve |
| Prompt sections and which facts have priority | Tokenizer, chat template and wrapper overhead |
| Writer approval and the entire edit history of accepted profile changes | Request format, response parsing and error handling |

The same selection algorithm can work with a small local model and a flagship API model. Model parameter count does not determine the input budget. A local runner may be configured with a shorter active window than the model supports. A hosted model may use a different tokenizer or impose a separate input ceiling. A provider adapter handles those differences. Each new protocol needs an adapter, while compatible endpoints can reuse one.

For example, with a 4,096-unit window, 512 reserved for output and 256 for overhead, 3,328 remain for input. With a 32,768-unit window, 1,024 reserved for output and 512 for overhead, 31,232 remain. These are illustrative configurations. The same memory engine can select different amounts of history without changing the saved story. An optional writer cap can deliberately keep hosted requests smaller.

## Connection experience

- **Local** opens by default. Detect an existing service if available, show the actual installed models or accept a manual model ID. Support Ollama native and a local OpenAI-compatible server first. A weights file alone may need a runner. No automatic model download.
- **API** shows an HTTPS destination, model ID and masked key field. Keep the key in memory for the current connection only. Display the destination clearly. Send story content only on an explicit generation action or a separately requested suggestion. Never silently switch to a hosted service.
- **Switching** preserves accepted scenes, current profiles, writer direction and unaccepted draft. Clear the hosted key on leaving API mode. Recalculate prompt size before the next request. A failed request leaves the writer free to edit, change connection or copy the prompt.

## How the paper becomes software

| Original design | Implementation decision |
|---|---|
| Character profile | Store role, personality and importance. Selected cast always get their current profiles. |
| C1 ↔ C2 | Represent each direction separately. Mira may trust Dev before Dev trusts Mira. |
| Environmental profile | Include selected setting, tone and world rule in every continuation. |
| Scene profile | Store complete prose, participants, place, importance, short event and changes. |
| Hierarchical context | Include current facts first, retain the ending for prose continuity and rank earlier events for remaining space. |
| Dynamic updates | Commit approved profile changes alongside the accepted scene in one database transaction. |
| SQL rules applicable across models | Keep SQL and ranking independent of model APIs. Adapt only the inference connection and counting method. |

## What makes the memory useful

An oath taken in chapter one can still control a decision much later. An ordinary recent exchange can matter for the rhythm of the next sentence. Give each its own place in the prompt. The ending excerpt carries the immediate writing forward. The ranked event list can bring the oath back.

For historical scenes, use 40% author-assigned importance, 30% overlap with the active cast, 20% match with the current place and 10% recency. Selecting a different cast or location changes the ordering. These weights express a design preference for lasting consequences. They do not capture every question-specific detail. A ribbon may become central even though the author originally marked it mundane. Keep the selected history visible so the writer can add a missing detail to the direction.

The next request must reflect current truth. If Mira once distrusted Dev and now trusts him, preserve the earlier scene, show the new relationship in the current profile and leave Dev's opinion unchanged unless separately updated. A generated suggestion stays provisional until accepted.

## Three-hour scope

Use one implementation session. Spend the first 35 minutes on the editor shell and both generation paths, the next 65 on storage and prompt construction, 40 on the writer workflow and the remaining 40 on runtime compatibility, error handling and launch instructions. Follow the earlier event cutoff when applicable. Drop optional automated suggestions before cutting manual updates, local generation, hosted generation or the memory engine.
