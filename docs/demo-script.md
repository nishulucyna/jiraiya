# Jiraiya demo script (about 10 minutes)

## Before the demo (5 minutes)

1. **Start Ollama**, or check that its icon is in the system tray.
2. **Open the app:** `dist\Jiraiya\Jiraiya.exe` in the project folder. If it's already open, close it and open it again so the new demo story appears.
3. In the left rail, click **Demo - The Drowned Bell**. Don't use "Example - The Drowned Bell"; it has the test line "i eat icecream with her" as S10.
4. **Connection** (the chip in the top bar). Check that it shows:
   - **Local**
   - Runner **Ollama**
   - Model **gemma4:e4b**
   - **Disable thinking: ON**. With it off, gemma spends the whole output limit thinking and returns no text.
5. **Memory tab.** Enter these values:

   | Setting | Value | Why |
   |---|---|---|
   | Active context W | **4096** | What Ollama really uses on this laptop |
   | Output reserve O | **600** | Room for about 250–300 words |
   | Overhead H | **256** | Leave as is |
   | Writer cap B | **blank** | Leave as is |
   | Calibrated counting | **on** | Leave as is |

   Don't press "Use 8,192" just before the demo: it uses more GPU memory and slows the first reply.
6. **Story tab.** Check that temperature is **0.8** and target length is **220** words; both are already set.
7. **Warm up the model.** Do one throwaway Generate, then click **Discard**. The first generation after start-up loads gemma into GPU memory and takes 10–20 seconds; after that it takes about 5–10 seconds.
8. Plug in the charger and close games and other apps that use the GPU.

**Where the generation settings live**

| Setting | Where |
|---|---|
| Response length (target words, given to the model as an instruction) | Story tab → **Target scene length** |
| Hard output limit (tokens) | Memory tab → **Output reserve O** |
| Temperature | Story tab → **Temperature** (blank = model default) |
| Model, Local or API, thinking | The connection chip in the top bar |
| How much history fits | Memory tab → W / B, plus **Calibrated counting** |

> **The one rule:** type what should happen in the **bottom box** (next to *Generate scene*), never in the big Draft box. The Draft box holds the finished scene text. Whatever is in it when you click **Accept scene** becomes the story, word for word.

---

## Part 1: The core idea (1 minute)

**Say:** "Chat tools lose a long story when the thread fills up. Jiraiya keeps the manuscript and the current facts (characters, relationships, places, world rules) in a database the writer owns. Every scene is a fresh request built only from what matters now, so the story never hits a thread limit and any model can continue it."

**Show:** the left rail (scenes, cast, places, world notes) and the manuscript in the centre.

## Part 2: Generate a scene from a direction (2 minutes)

1. **Present:** Mira and Dev. **Where:** Bell Quay.
2. **Bottom box:**
   ```
   Dev reaches for the rope again. Mira grabs his wrist and reminds him of the oath she swore about the bell.
   ```
3. Click **Generate scene**.
4. **While it writes, open the Memory tab** and show:
   - **cap = min(W, W−O−H)**: the budget for the prompt.
   - **World notes in this prompt:** *The submerged bell* is IN, because the direction says "oath" and "bell".
   - **Earlier scenes, ranked:** S1 (the oath) scores highest. *"0.40 importance + 0.30 cast overlap + 0.20 same place + 0.10 recency."*
   - Scenes with nobody present now are OUT, with the reason given.
   - **Show what Generate sends:** the exact prompt. There's no hidden chat history.
5. When the draft appears, point out the token counts gemma reported, shown at the top right of the Draft card.
6. **Summary box:**
   ```
   Mira stops Dev and holds him to the bell oath.
   ```
   Then set **importance 4**.
7. Open the **Scene changes** tab, click **Relationship…**, and enter:
   - From **Mira**
   - To **Dev**
   - New state: `trusts warily`

   **Say:** *"Relationships go one way. Dev's opinion of Mira doesn't change."*
8. Click **Accept scene**. It saves the scene and the change in one transaction.
9. In the rail, click **Dev**. The Profile tab shows *"→ Mira: respects"*, unchanged. Click **Mira**; it shows *"→ Dev: trusts warily"*.
10. Back in the **Memory** tab, *Calibrated counting* now says **"Learned from 1 reply"**, and the prompt count has dropped by about half. *"It measured gemma's real token count, so about twice as much history fits."*

## Part 3: The bartender becomes Elya, with no duplicate (2–3 minutes)

1. **Present:** Mira and **the bartender**. **Where:** **Back room**, which is inside The Rusty Anchor.
2. **Bottom box:**
   ```
   Mira shelters from the rain in the back room. The bartender pours her a drink and finally tells her name: Elya.
   ```
3. Click **Generate scene**. If the draft doesn't include the reveal, add this line at the end of the Draft box:
   ```
   "My name is Elya," the bartender said.
   ```
4. Click **Suggest changes**. In the Scene changes tab, a proposal appears: **Rename the bartender → Elya (keeps old name as alias)**.

   **Say:** *"It updates the existing profile instead of creating a second person. Even if the small local model misses it, an offline check finds the name reveal."*
5. Fill in a summary if it's empty (`The bartender reveals her name is Elya.`), then click **Accept scene**.
6. **Show the rail:** "the bartender" is now **Elya**. Her Profile says *"Also known as: the bartender"* and lists her scenes.
7. **The trap:** in the rail, click **Cast +**. Enter:
   - Name `Elya`
   - Role `bartender`

   Then click Add. Jiraiya warns that **Elya may already exist**. Click Cancel.

   **Say:** *"This is the bug we built Jiraiya to prevent: one person ending up split across two profiles."*

## Part 4: Search and places (30 seconds)

1. **Search tab**, text: `bartender`. It finds Elya's scenes by her **old name**.
2. Set Place to **The Rusty Anchor** with **Include sub-places** on. The back-room scene is found.

## Part 5: Point of view and what the narrator knows (1 minute)

1. In the **Story tab**, set Narration to **First person**, Main character **Mira**, then click **Save**.
2. **Present:** Dev and Nila. **Deselect Mira.** **Where:** Hill Market.
3. **Bottom box:**
   ```
   While Mira is away, Dev and Nila argue about the missing registry.
   ```
4. Don't generate. In the Memory tab, click **Show what Generate sends**. Point out:
   - *"Mira, the narrator, is not present: write this scene as an interlude…"*
   - Earlier events Mira didn't see are tagged **[narrator did not witness]**.
5. Set Narration back to **Third person limited**, then click **Save**.

## Part 6: The budget never cuts facts (30 seconds)

1. In the Memory tab, set **W = 600**. A red error appears: *"Required facts need … units but only … are available."* Generate is blocked, and nothing is silently cut.
2. Set **W back to 4096**.

## Part 7: Switching models keeps the story (30 seconds)

1. Click **API** in the top bar. The status line shows the hosted destination and *"may incur charges"*, and the API key is kept only in memory. The story and draft don't change.
2. Click **Local** again. The key is cleared automatically.

   **Say:** *"Same database, same memory engine. Only the connection changes."*

## Part 8: Safety (30 seconds)

1. Click **Undo accept** on the last scene. The scene goes back to the draft and its changes are reverted. Accept it again.
2. In the **Story tab**, scroll to **Backups**. There's an automatic copy before every accept, rename, merge, delete and undo.
3. **Copy prompt** puts the exact prompt on the clipboard, ready to paste into any other AI.

---

## If something goes wrong during the demo

| What you see | Do this |
|---|---|
| "Cannot reach the local runner" | Start Ollama, then click Refresh in Connection |
| Generate takes more than 30 seconds | The model is loading. Wait, or Cancel and generate again |
| Empty reply, or "spent its output thinking" | Turn **Disable thinking** on in Connection |
| Text stops mid-sentence | Output reserve O is too small. Use 700 |
| "Write a direction" | You typed in the Draft box; move the text to the bottom box |
| Accepted the wrong thing | Click **Undo accept** on the last scene |
