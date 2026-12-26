# baton-voice

**Hands-free voice control for the language models on your own PC.** You say which model you want. It loads by itself, answers out loud, and makes room for the next one. Its answer can go along to the next model, like the baton in a relay race.

The assistant you talk to is called Jarvis. He is a small model on purpose, and he is always there. He doesn't have to know everything: he listens, passes your question on, and brings the answer back.

**What you need:** Ubuntu (I use 26.04, other Linux versions are not tested), an NVIDIA card with about 16 GB, and a headset.

This is a personal project, built for one PC and one user. It is not a finished product.

## Why

Small and medium models are good at different things, but a normal graphics card only holds one or two of them at a time. By hand that means: stop one model, start the next one, copy the question, wait, copy the answer back. Here you just say it:

> "Ask Qwen how to plan this."
>
> "Ask Gemma if the last answer is right."

Qwen loads and answers. Then Qwen makes room, Gemma loads, and she gets your question together with Qwen's answer. No terminal and no copying, so you can walk around while they work.

## What he can do

- **Hands-free talk.** The wake word, speech to text and the voice all run on the CPU. No sound is saved or sent, unless I record test sentences myself.
- **Models load and unload by themselves.** Jarvis is a 4B model that uses 3.4 GB of GPU memory and stays loaded. Four bigger models take turns next to him. Before one loads, he checks if it fits. After 10 minutes without a question it unloads again.
- **"Ask Qwen what it thinks about this reward."** The answer comes back by itself, word for word, with the model's name.
- **"Start rl-lab with 20,000 episodes." "How far is it?" "Save it and stop." "Resume run 5."** Every number about a run comes from a file, never from a model. (`rl-lab` is only my example, it can be any training project of yours.)
- **A whole job by voice:** ask the planner, save the plan in the notes, let the coder write a script, run it in the box.
- **"Ask Claude ..."** sends one question to Claude. This only happens when I say so, and an exact copy of what was sent stays on my PC. This part is optional. It needs Claude Code and a Claude subscription.

## The main idea: the model understands, the code decides

```
 my account                                jarvis account (no root, can't open my home folder)
+-----------------------------+   text    +---------------------------------------------+
| the "jarvis" command        | --------> | jarvisd: rules, approvals, checks, log      |
| microphone -> Whisper       |  over a   |   |- llama-swap -> Jarvis 4B (always loaded) |
| Kokoro -> headphones        | <-------- |   |              -> one bigger model         |
+-----------------------------+   Unix    |   |- runs in a closed box (bubblewrap)       |
                                  socket  |   |- claude -p, without any tools            |
                                          +---------------------------------------------+
```

A small model is good at understanding messy speech, but it also makes things up. So it only fills in a form. Normal Python code checks the form, does the work, and writes every sentence about a run. If the code can't find the answer in a file, Jarvis says "I don't know".

## Safety

I want to train security agents with it later, so this part matters most to me.

| Layer | What it does |
|---|---|
| Own Linux account | Jarvis is a separate user without root. He can't open my home folder or my other drives, and he can write only in his own folder and in the temporary folders that every Linux user has. The microphone and the voice run in my account, and he can't change anything there. The two sides only talk over a Unix socket. |
| Closed box | Every run starts in `bubblewrap`: no network at all, a read-only system, and only its own folder. Before each run, a small test tries to get out. If that test gets out, the run doesn't start. |
| Firewall | The rule is only for the jarvis account. He reaches his own programs, name lookups (DNS) and Claude. No internet, no router, no other device at home. |
| A clear yes | Deleting needs "yes delete", killing a run needs "yes stop". Code checks the words, not the model. Deleted files go to a trash folder first. A script written by a model needs a yes before its first run. |
| Secrets | Before a question goes to Claude, code looks for passwords, keys and tokens. If it finds one, nothing is sent. |

**How can he reach only Claude?** Anthropic [publishes the address ranges](https://platform.claude.com/docs/en/api/ip-addresses) of its servers. The firewall lets the jarvis account connect to those ranges, only over HTTPS (port 443), and blocks everything else. If he needs a download, I open the firewall by hand for a set time, for example 30 minutes, and then it closes by itself. My own account isn't affected.

## What I measured

On an RTX 5060 Ti (16 GB), a Ryzen 5 3600XT, 32 GB of RAM and Ubuntu 26.04, in December 2026:

| | |
|---|---|
| From my last word to his first word | about 1.6 seconds for a normal order. 0.8 of that is the pause he waits to be sure I'm done |
| Speech to text on 60 of my own sentences | 0.62 instead of 1.46 seconds, with the same mistakes, after cutting Whisper's window from 30 to 12 seconds |
| GPU memory of the small model | 3,406 MiB |
| Last full test run | 22 of 23 tests passed |
| Ways tried to get out of the box | about 50, all blocked |

## The helpers

A helper is a job: one of the models plus a prompt. "Ask the planner how to start", or "Let me talk to the tutor".

| Helper | What it is for |
|---|---|
| Planner | Turns a goal into a plan: what you need first, the big steps in order, and the biggest risk. |
| Coder | Writes Python and bash scripts. Jarvis saves them in the project and runs them in the closed box. |
| RL tutor | Teaches machine learning and reinforcement learning, one idea at a time. |
| Socratic tutor | Asks you questions until you find the answer yourself. |
| Verifier | Decides if a security finding is real. Give it another model than the one that found it. |
| Evaluator | Scores one attempt of your agent: the thinking and the doing. |
| PDF tutor | Teaches you from a PDF. It waits until Jarvis can open PDFs. |

**Write your own prompts.** The ones I use are not in this repository. In `jarvis-agents.toml`, every helper has one simple line as a start. Replace it with what you want exactly: what the helper is for, how it should answer, and what it must never do. For a new helper, copy a block and give it a name.

## Why "Hey Jarvis"?

Because that wake word already exists as a ready-made model in openWakeWord. Another name would need its own trained model.

## On a bigger machine

I only tried this on one PC with a 16 GB card. But the models are just a list in `llama-swap.yaml`, so on a machine with 100 GB of GPU memory, the same sentence could swap one very large model for another. That is not tested. For a server in another room, the voice part would also need a connection to it, because today both sides run on the same machine.

## Known limits

- A pause in the middle of a sentence can cut it in two. That is the one test that fails.
- The small model can still be wrong about general knowledge.
- I haven't measured how much time the hands-free switching saves.
- Speech to text mixes up some names. `heard_as` in `config.yaml` corrects the usual ones, and I add new ones there.
- The check for secrets is good, not perfect: it caught 33 of 34 made-up secrets.
- DNS stays open in the firewall, because he has to find Claude's address. Code in the box can't use it.
- If Anthropic changes its addresses, the firewall rule needs an update. Until then, he can't reach Claude.
- Old jobs and the trash folder are not cleaned up automatically.
- It expects headphones. With speakers, he sometimes hears himself.
- Not tested yet: logging out of Ubuntu while a run is going.

## Set it up

There is no one-click installer. [docs/SETUP.md](docs/SETUP.md) lists what my setup has, in order. Nobody has tried it on a second PC yet.

## Where things are

| File | What it does |
|---|---|
| `jarvisd.py` | the server: start, stop, the socket |
| `brain.py` | one turn of the talk: what was asked, what may happen, what needs a yes |
| `orders.py` | decides if a sentence is an order for a run. No model is asked |
| `facts.py` | answers questions about runs, files, models and the time from files |
| `runs.py`, `wrapper.py`, `box_check.py` | start, save, freeze and resume runs, the closed box, and its test |
| `workers.py`, `jarvis-agents.toml` | the other models, and the helpers with their prompts |
| `claude.py`, `claude-system.txt` | asking Claude, and the check for secrets |
| `models.py`, `llama-swap.yaml` | loading models, measuring them, checking their checksums |
| `client/` | my side: wake word, speech to text, voice, the `jarvis` command |
| `firewall.sh` | the firewall for the jarvis account, with its own test |
| `jarvis_run.py` | copy it next to a training script: progress, checkpoints, freeze |
| `tests/` | also my real sentences from the voice tests, with the words that speech to text got wrong |

## How it was built

I decided what it must do, set the rules, and tested every phase by voice on my own PC. Claude (Claude Code and chat) wrote the code and helped with the design and the reviews. In the comments, "the owner" is me.

## Built on

[llama.cpp](https://github.com/ggml-org/llama.cpp), [llama-swap](https://github.com/mostlygeek/llama-swap), [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx), [openWakeWord](https://github.com/dscripka/openWakeWord), [Silero VAD](https://github.com/snakers4/silero-vad), [bubblewrap](https://github.com/containers/bubblewrap) and [uv](https://github.com/astral-sh/uv).

## License

MIT, see [LICENSE](LICENSE). The models and voices are not in this repository. They have their own licenses.
