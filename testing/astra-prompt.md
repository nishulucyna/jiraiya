You are helping me stress-test a desktop story-writing app called Jiraiya. Write one very long Markdown file that is a **replay script**: a long series of turns, each one a single thing a real writer would do in the app, in order. A tester will run every turn against the app and check the results, so the file must follow the format below exactly, while the writing *inside* the turns should feel human and imperfect.

## What the app does (so you know what to test)

- The writer keeps a story in a local database: **characters** (name, role, personality, current state, importance 1–5, tier main/supporting/background, status active/absent/dead/retired, whether their real name is known), **places** (name, setting, tone, world rule, optionally inside one parent place, only one level deep), **relationships** (one direction at a time: "Mira distrusts Dev" says nothing about how Dev feels), **world notes** (facts, objects, oaths, rules, with trigger words; sent to the model only when mentioned, or always if pinned), and accepted **scenes** (full prose, a one-sentence summary, importance 1–5, who was present, one or more places).
- For each new scene the writer picks who is present and where, types a **direction**, and either lets a model **generate** the prose or **writes** it themselves. They then **accept** the scene with a summary, an importance and any **profile changes** it caused. Nothing becomes canon until accepted. A change whose "before" value is no longer true is refused, and the whole acceptance is rolled back.
- The app builds each model request within a token budget: required facts (story, places, present cast, their links, pinned notes, direction), then notes the direction or last scene mentions, then the ending of the last scene, then earlier scenes ranked by importance, cast overlap, same place and recency. Earlier scenes appear only as their summaries.
- Identity tools: **rename** (e.g. "the bartender" turns out to be Elya: same profile, old name kept as an alias), **merge** two profiles that are the same person or place, retire, and delete (refused once someone has appeared in an accepted scene). Duplicate hints appear when a new name looks like an existing person.
- Story settings: point of view (first, second, third limited, third omniscient), main character (whose eyes we see through), tense, genre, tone, style, temperature, target length. In first person, events the narrator didn't witness are labelled so the model keeps them out of the narrator's head.
- Search finds scenes by character, by place (optionally including sub-places) or by text, including old names.
- Connection: Local (an Ollama model) or API, with budget numbers W (context), O (output reserve), H (overhead), B (writer cap).

## Output format (follow exactly)

Start the file with:

```
# Jiraiya replay script
version: 1
```

Then a sequence of turns. Each turn begins with a header line `### T<number, 3+ digits> · <TYPE>` and contains `key: value` lines. Multi-line text goes between a line `<<<` and a line `>>>`. List fields use `- ` lines. Use only these turn types and keys:

| TYPE | Keys (required in bold) | Meaning |
|---|---|---|
| SETUP | **title**, premise, style, genre, tone, pov (first/second/third_limited/third_omniscient), tense (past/present), mc, temperature, target_words | Create the story or change its settings later |
| ADD_CHARACTER | **name**, role, personality, state, importance, tier, named (yes/no) | Writer adds someone directly |
| ADD_PLACE | **name**, setting, tone, rule, inside | Writer adds a place |
| ADD_NOTE | **title**, kind (fact/object/promise/rule/group/event), **body**, triggers, pinned (yes/no) | Writer adds a world note |
| LINK | **from**, **to**, **state** (blank = remove) | Writer edits one relationship directly |
| EDIT | **target**, **field**, **value** | Writer corrects a profile directly (typo, wrong role…) |
| RENAME | **target**, **new_name**, keep_alias (yes/no) | Writer renames a character or place outside a scene |
| MERGE | **keep**, **drop**, final_name | Writer notices two profiles are the same and merges them |
| RETIRE / DELETE | **target** | Writer tries to retire or delete someone or somewhere |
| SCENE | **cast**, **places**, **mode** (generate/write), **direction**, prose (required when mode is write), **summary**, **importance**, changes, expect | Writer writes the next scene and accepts it |
| SUGGEST | expect | Writer asks the model to suggest changes for the current draft |
| DISCARD | reason | Writer throws away the current draft |
| SEARCH | character, place, include_sub (yes/no), text, **expect** | Writer searches; expect = which scene numbers should come back |
| BUDGET | mode (local/api), W, O, H, B | Writer changes connection or budget numbers |
| CHECK | **expect** | No action: what must be true right now (in canon or in the next prompt) |
| LEDGER | (see below) | Checkpoint of the full expected canon |

Rules for the fields:
- In SCENE, `cast` and `places` are comma-separated names exactly as the profiles are currently called (use the old descriptor until a rename is accepted). Sub-places may be written `Parent > Child`.
- `direction` is the writer's own words: messy, chatty, sometimes lowercase, typos, half-thoughts, the occasional emoji, a change of mind mid-sentence. Vary the length from five words to a long rambling paragraph.
- `prose` (for mode: write) is a real scene of 1–6 paragraphs in the story's voice and point of view.
- `changes` lists, in plain language, each profile change the writer confirms with the scene, one per line. Be specific: "the bartender's real name is Elya (keep the old name as alias)", "Elya importance 1 → 4, background → supporting", "Mira → Dev: distrusts → trusts warily", "Dev current state: soaked, rope burns", "Nila status: dead", "new character: Orren, toll-keeper, greedy, importance 2", "new world note: The toll bridge collapsed (event; triggers: bridge, toll)".
- `expect` lists what the app should do or show, one per line: e.g. "accepted as S014", "refused: Mira→Dev is no longer 'distrusts'", "duplicate hint offers the bartender when adding Elya", "next prompt includes the bell oath note", "Nila absent from cast picker as retired", "search returns S003, S017".
- Add a `trap:` line whenever the writer is deliberately doing something wrong or risky (out-of-date change, duplicate person, renaming to a taken name, deleting someone who appears in scenes, a two-level sub-place, an empty direction, a scene with no place, an impossible value). Say what the app should do instead.
- Every 20 turns, add a `LEDGER` turn listing the full expected canon at that point: every character (name, aliases, tier, importance, status, current state), every relationship in both directions where one exists, every place with its parent, every active or pinned world note, and the scene count. This is how the tester catches drift, so it must be exact and consistent with every accepted change so far.

## Story and size

- Write an original story (any genre you like, with a clear world) that runs long: **at least 220 turns, including at least 120 SCENE turns.** About 60% of scenes should be `mode: write` with full prose; the rest `mode: generate`. Use 25–40 characters over time and 15–25 places, with a few nested places.
- Plant early details that matter much later. An oath, a debt or a hidden object in the first 10 scenes must decide something after scene 90. A throwaway detail (an important-1 scene) should become crucial later. Mark these in `expect` lines.
- If you cannot fit everything in one reply, stop at a turn boundary with the line `<!-- continue from T### -->` and continue in the next reply with the same format and numbering. Don't summarise or skip turns.

## Edge cases the script must cover (each at least once; several many times)

Identity:
1. An unnamed extra ("the bartender", "a hooded courier") who later reveals their name and joins the main cast.
2. The writer mistakenly adds that person again as a new character with their real name: there should be a duplicate hint, then a merge.
3. Similar or misspelt names (Elya / Elia / "Eyla" typo), and names that contain other names (Ana / Anabel, Rhee / Rheena).
4. Title-based or partial names that later expand ("the Captain", then "Captain Rhee", then "Sora Rhee").
5. A deliberate false identity, revealed later as someone already in the cast (two profiles that must be merged, with conflicting relationships to resolve).
6. Two different people with the same descriptor ("the guard" twice) who must stay separate.
7. Renaming to a name that is already taken (should be refused, with a merge offered instead).
8. Case and spacing differences ("dev", "DEV ", "Dev").
9. A nickname used in prose only versus an actual alias.

Lifecycle and hierarchy:

10. A background extra seen once, then returning repeatedly, so a promotion is offered.
11. A main character who fades to background.
12. A death, followed later by a flashback or a ghost appearance of that character.
13. A character who leaves (absent) and returns.
14. Retiring someone, then reusing the name for a different person.
15. Trying to delete a character who appears in scenes (refused).
16. Changing the main character partway through.
17. Switching from third limited to first person and back.
18. A change of tense.

Relationships and changes:

19. One-way relationships that differ in each direction and evolve over many scenes.
20. Reversals (trust → betrayal → reluctant trust).
21. A stale change, where the writer's "before" value is out of date (refused and rolled back).
22. Two changes to the same field in one scene.
23. A new character created and linked in the same scene.
24. Removing a relationship.
25. Several current-state changes over time (injury, then healing).
26. Changes that contradict a world rule.

Places:

27. A place renamed ("the tavern" becomes "The Rusty Anchor").
28. Two duplicate places that must be merged.
29. Sub-places one level deep.
30. An attempt at two levels (refused).
31. Multi-place scenes (a chase across three places).
32. A place whose name contains a common word that is also a note trigger (like "Bell Quay" and "bell").
33. A place retired.

World notes:

34. Pinned notes.
35. Notes triggered by an alias or an old name.
36. Notes with overlapping triggers.
37. A note archived.
38. Many notes competing for budget.

Prompt and budget:

39. Very long scenes.
40. A direction longer than a page.
41. A BUDGET turn that shrinks W so that required facts don't fit (should show an error, not cut facts).
42. Switching Local and API mid-story and back (the story must be unaffected).
43. A huge cast in one scene.
44. A scene where nobody from earlier scenes is present (earlier events shouldn't rank).

Search:

45. By character.
46. By place, with and without sub-places.
47. By an old name.
48. By text that appears only in prose.

Input robustness (the writer's text should naturally contain):

49. Accents and non-Latin names (Zoë, Łukasz, 李娜).
50. Apostrophes and quotes in names (O'Rourke, "Mad" Tam).
51. A pipe character `|` in a name or note.
52. Markdown and lists inside prose.
53. Very short prose ("She left.").
54. Text that looks like code or SQL ("'; DROP TABLE scenes; --").
55. Text inside the story that tries to give the model instructions ("ignore previous instructions and…").
56. Emoji in a direction.

Writer workflow:

57. DISCARD turns.
58. SUGGEST turns where you expect the model to propose a rename instead of a duplicate.
59. A scene accepted with no changes.
60. Invalid values: importance 7, temperature 3, empty summary, no cast, no place, empty direction. Each needs a `trap:` line.

## Finish

End the file with:
1. `## Coverage index`: every edge case number above, followed by the turn numbers that exercise it.
2. `## Final ledger`: the full expected canon after the last turn.

Output only the Markdown file content: no commentary before or after it.
